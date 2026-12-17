/**
 * `ports.validation` (LC-APP-16, PAT-APP-SEG-05, BR-APP-42 y 64, NFR-APP-20).
 *
 * - Al enviar: `validateBody` (y `validateQuery`, en `queries.ts`) con los esquemas espejo que `npm run generate`
 *   deriva de `backend/openapi/app.yaml` (`openapi/bodies/`), compilados por el Ajv del contrato
 *   en código autónomo (`src/client/validators.js`): mismas longitudes, formatos, patrones y
 *   obligatoriedad que Pydantic, y ningún campo fuera del tipo (`additionalProperties: false`).
 *   Cada problema llega como `{field, key}`, con la clave del catálogo de textos, nunca con el
 *   mensaje de Ajv. Nunca es la barrera: el servidor valida todo y su mensaje prevalece.
 * - Esos esquemas compilados pesan cientos de KB y la pantalla de entrada no los usa: llegan después,
 *   en su porción (`loadBodies`), con el primer gesto de la persona. Un envío no los espera: si
 *   todavía no están, solo se comprueba lo que JSON cambiaría sin avisar y decide el servidor.
 * - Texto libre: `checkFreeText` (`freeText.ts`), espejo de la política base de U-02.
 * - Al recibir: `validateContractFinding` y `validateContractHeartbeat` (`contract.ts`).
 */
import type { ErrorObject } from 'ajv';

import type { BodyOperationId, bodies } from '@/client/validators.js';
import { errorField, type CompiledValidator } from '@/contracts';

export { checkFreeText, type FreeTextLimits, type FreeTextVerdict } from './freeText';
export {
  validateContractFinding,
  validateContractHeartbeat,
  type ContractViolation,
} from './contract';
export type { BodyOperationId } from '@/client/validators.js';

/** Un problema estructural: el campo (ruta del contrato) y la clave de su texto. */
export interface ValidationIssue {
  readonly field: string | null;
  readonly key: string;
}

export type ValidationResult =
  { readonly ok: true } | { readonly ok: false; readonly issues: readonly ValidationIssue[] };

const KEYS: Readonly<Record<string, string>> = {
  required: 'validation.required',
  additionalProperties: 'validation.unknown_field',
  minLength: 'validation.too_short',
  maxLength: 'validation.too_long',
  minItems: 'validation.too_few_items',
  maxItems: 'validation.too_many_items',
  uniqueItems: 'validation.duplicate_items',
  minimum: 'validation.out_of_range',
  maximum: 'validation.out_of_range',
  exclusiveMinimum: 'validation.out_of_range',
  exclusiveMaximum: 'validation.out_of_range',
  pattern: 'validation.pattern',
  enum: 'validation.not_allowed',
  const: 'validation.not_allowed',
  type: 'validation.type',
};

const FORMAT_KEYS: Readonly<Record<string, string>> = {
  'date-time': 'validation.format_date_time',
  uuid: 'validation.format_uuid',
  email: 'validation.format_email',
};

function keyOf(error: ErrorObject): string {
  if (error.keyword === 'format') {
    const { format } = error.params as { format?: unknown };
    return (typeof format === 'string' ? FORMAT_KEYS[format] : undefined) ?? 'validation.invalid';
  }
  return KEYS[error.keyword] ?? 'validation.invalid';
}

/** Un problema por campo: el primero que Ajv informa (el más concreto). */
function issues(validator: CompiledValidator): ValidationIssue[] {
  const byField = new Map<string | null, ValidationIssue>();
  for (const error of validator.errors ?? []) {
    const field = errorField(error);
    if (!byField.has(field)) byField.set(field, { field, key: keyOf(error) });
  }
  if (byField.size === 0) return [{ field: null, key: 'validation.invalid' }];
  return [...byField.values()];
}

/** El resultado de un validador compilado. */
export function run(validator: CompiledValidator, data: unknown): ValidationResult {
  return validator(data) ? { ok: true } : { ok: false, issues: issues(validator) };
}

let compiled: typeof bodies | null = null;
let arriving: Promise<void> | null = null;

/** ¿Se están trayendo? Que no lleguen no es una versión antigua (`chunkLoadGuard`). */
export const bodiesArriving = (): boolean => arriving !== null;

/**
 * Trae los esquemas compilados, en una sola descarga a la vez. Nunca falla: si no llegan, decide el
 * servidor y el siguiente envío los vuelve a pedir. Chromium y Firefox los descargan entonces otra
 * vez (comprobado); Safari puede recordar el fallo hasta recargar la página.
 */
export function loadBodies(): Promise<void> {
  if (compiled !== null) return Promise.resolve();
  arriving ??= import('./bodies')
    .then(
      (loaded) => {
        compiled = loaded.bodies;
      },
      () => undefined,
    )
    .finally(() => {
      arriving = null;
    });
  return arriving;
}

/** Los adelanta al primer toque o tecla: la página ya se usa, y todavía no se ha enviado nada. */
export function loadBodiesOnFirstGesture(target: Window = window): () => void {
  const gestures = ['pointerdown', 'keydown'] as const;
  const stop = () => {
    for (const gesture of gestures) target.removeEventListener(gesture, first, true);
  };
  const first = () => {
    stop();
    void loadBodies();
  };
  for (const gesture of gestures)
    target.addEventListener(gesture, first, { capture: true, passive: true });
  return stop;
}

/**
 * Lo que JSON cambiaría sin avisar: un número que no lo es (un campo vacío), un infinito, una fecha
 * ilegible o un hueco de una lista salen como `null`, y para el servidor `null` puede ser «déjalo como
 * está»: respondería que sí sin haber cambiado nada. Es lo único que él no puede comprobar.
 */
function lostInJson(value: unknown, field: string | null = null): ValidationIssue[] {
  if (typeof value === 'number' || value instanceof Date)
    return Number.isFinite(Number(value)) ? [] : [{ field, key: 'validation.type' }];
  if (typeof value !== 'object' || value === null) return [];
  const path = (key: string) => (field === null ? key : `${field}.${key}`);
  if (!Array.isArray(value))
    return Object.entries(value).flatMap(([key, item]) => lostInJson(item, path(key)));
  return Array.from<unknown>(value).flatMap((item, index) =>
    item === undefined
      ? [{ field: path(String(index)), key: 'validation.type' }]
      : lostInJson(item, path(String(index))),
  );
}

/**
 * Valida lo que un puerto va a enviar a `operationId`. Con los esquemas, entero; sin ellos, o en una
 * operación sin cuerpo, solo lo que se perdería por el camino: lo demás lo valida el servidor.
 */
export function validateWrite(operationId: string, body: unknown): ValidationResult {
  if (compiled !== null && Object.hasOwn(compiled, operationId))
    return run(compiled[operationId as BodyOperationId], body);
  const found = lostInJson(body);
  return found.length === 0 ? { ok: true } : { ok: false, issues: found };
}

/** Valida el cuerpo JSON que un puerto va a enviar a `operationId`. */
export function validateBody(operationId: BodyOperationId, body: unknown): ValidationResult {
  return validateWrite(operationId, body);
}
