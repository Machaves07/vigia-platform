/**
 * Puerto de SCR-13 `process` (TASK-625; V3.3 y V3.10): el minuto a minuto de una zona y los
 * indicadores por turno, día y mes de TASK-630. El servidor calcula, agrega y autoriza; la consola
 * solo pide, valida el alcance de la respuesta y la muestra. No guarda nada propio: las dos
 * lecturas son `no-store` y su política es de frescura 0 y a demanda.
 *
 * El catálogo vigente de la zona (`catalog.read`, opcional) solo aporta lo que la serie no trae:
 * si la zona es unipersonal y el ancho de su ventana (para pedir rangos alineados, BR-LAZ-06), el
 * nombre de cada estándar y el umbral de marcha declarado. Sin esa clave, la pantalla funciona igual
 * y explica las respuestas 400 del servidor.
 */
import type { components } from '@/client/schema';
import { defineScreenPort, isPortError } from './base';
import { currentTransport } from './base/http';

export type MinuteSeries = components['schemas']['MinuteSeriesOut'];
export type MinutePoint = components['schemas']['MinutePointOut'];
export type Indicators = components['schemas']['IndicatorsOut'];
export type IndicatorGroup = components['schemas']['IndicatorGroupOut'];
export type Totals = components['schemas']['TotalsOut'];
export type IndicatorLevel = components['schemas']['IndicatorLevel'];
export type GroupBy = components['schemas']['GroupBy'];
export type ProcessPlant = components['schemas']['PlantView'];
type CatalogVersion = components['schemas']['CatalogVersionOut'];

export const processPort = defineScreenPort('SCR-13', {
  minutes: {
    kind: 'read',
    status: 'fixed',
    operationId: 'zone_minutes_zones__zone_id__minutes_get',
    permission: 'metrics.read',
  },
  indicators: {
    kind: 'read',
    status: 'fixed',
    operationId: 'shift_indicators_indicators_shifts_get',
    permission: 'metrics.read',
  },
  catalog: {
    kind: 'read',
    status: 'fixed',
    operationId: 'current_catalog_zones__zone_id__catalog_get',
    permission: 'catalog.read',
  },
});

export function processClock() {
  return currentTransport().clock;
}

/**
 * Las respuestas que la pantalla explica en lenguaje llano (límites y privacidad de TASK-630). El
 * resto va al estado común de la pantalla.
 */
export type ProcessProblem =
  | 'window_not_aligned'
  | 'single_occupancy_shift'
  | 'calendar_days_too_long'
  | 'shifts_not_configured'
  | 'period_too_long'
  | 'invalid_request';

const DETAIL_PROBLEMS: Readonly<Record<string, ProcessProblem>> = {
  fleet_minutes_window_not_aligned: 'window_not_aligned',
  fleet_indicators_single_occupancy_shift: 'single_occupancy_shift',
  fleet_indicators_calendar_days_too_long: 'calendar_days_too_long',
  fleet_indicators_shifts_not_configured: 'shifts_not_configured',
};

export function processProblem(error: Error | null): ProcessProblem | null {
  if (error === null || !isPortError(error) || error.failure.kind !== 'http') return null;
  const { code, detail_code } = error.failure.error;
  const known = detail_code == null ? undefined : DETAIL_PROBLEMS[detail_code];
  if (known !== undefined) return known;
  if (code === 'period_too_long') return 'period_too_long';
  if (code === 'invalid_request') return 'invalid_request';
  return null;
}

export function processFailure(error: Error): 'error' | 'unavailable' | 'not_available_in_scope' {
  if (!isPortError(error)) return 'error';
  const failure = error.failure;
  if (failure.kind === 'offline' || failure.kind === 'unavailable') return 'unavailable';
  if (failure.kind === 'http' && failure.behaviour.kind === 'not_available_in_scope')
    return 'not_available_in_scope';
  return 'error';
}

/** Lo que la pantalla toma del catálogo vigente de una zona. */
export interface ZoneFacts {
  readonly zoneId: string;
  readonly singleOccupancy: boolean;
  /** Ancho de la ventana de la zona unipersonal (15 a 480 min). */
  readonly windowMinutes: number;
  /** Código de una señal o variable → su descripción en el catálogo. */
  readonly descriptions: ReadonlyMap<string, string>;
  /** `standard_id` → título del estándar. */
  readonly standards: ReadonlyMap<string, string>;
  /** Códigos de las señales con rol `guard` (van primero: P1 y el resguardo). */
  readonly guardCodes: ReadonlySet<string>;
  /** Código de la señal con rol `energy`: la que dice si la máquina está en marcha. */
  readonly energyCode: string | null;
  /** Umbral de marcha declarado en la señal de energía (`analog_threshold`, v1.7.0), si lo hay. */
  readonly runningThreshold: {
    readonly value: number;
    readonly unit: string;
    /** La variable analógica que lee la misma fuente que la señal: a la que se le aplica. */
    readonly variable: string | null;
  } | null;
}

function record(value: unknown): Readonly<Record<string, unknown>> | null {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Readonly<Record<string, unknown>>)
    : null;
}

function shortText(value: unknown): string | null {
  return typeof value === 'string' && value.trim() !== '' && value.length <= 200 ? value : null;
}

/** La variable analógica del contexto de proceso que lee `source` (mismo lector y mismo canal). */
function variableOf(catalog: Readonly<Record<string, unknown>> | null, source: unknown) {
  const wanted = record(source);
  const variables = record(catalog?.process_context)?.variables;
  if (wanted === null || !Array.isArray(variables)) return null;
  for (const raw of variables) {
    const variable = record(raw);
    const own = record(variable?.source);
    if (
      variable?.kind === 'analog' &&
      own !== null &&
      own.reader === wanted.reader &&
      own.channel === wanted.channel
    )
      return shortText(variable.code);
  }
  return null;
}

/**
 * Lectura acotada del catálogo: solo títulos, roles y el umbral, para mostrar. Todo lo que no
 * tiene la forma esperada se ignora (la pantalla cae a sus textos genéricos), nunca se inventa.
 */
export function zoneFacts(version: CatalogVersion, zoneId: string): ZoneFacts {
  if (version.zone_id !== zoneId) throw new Error('Catálogo de otra zona.');
  const catalog = record(version.catalog);
  const standards = new Map<string, string>();
  for (const raw of Array.isArray(catalog?.standards) ? catalog.standards : []) {
    const standard = record(raw);
    const id = shortText(standard?.standard_id);
    const title = shortText(standard?.title_es);
    if (id !== null && title !== null) standards.set(id, title);
  }
  const descriptions = new Map<string, string>();
  const variables = record(catalog?.process_context)?.variables;
  for (const raw of [catalog?.signals, variables].flatMap((list) =>
    Array.isArray(list) ? (list as unknown[]) : [],
  )) {
    const code = shortText(record(raw)?.code);
    const description = shortText(record(raw)?.description_es);
    if (code !== null && description !== null) descriptions.set(code, description);
  }
  const guardCodes = new Set<string>();
  let energyCode: string | null = null;
  let runningThreshold: ZoneFacts['runningThreshold'] = null;
  for (const raw of Array.isArray(catalog?.signals) ? catalog.signals : []) {
    const signal = record(raw);
    const code = shortText(signal?.code);
    if (code !== null && signal?.role === 'guard') guardCodes.add(code);
    if (signal?.role === 'energy') energyCode = code;
    const threshold = record(signal?.analog_threshold);
    const above = threshold?.asserted_above;
    const unit = shortText(threshold?.unit);
    if (
      signal?.role === 'energy' &&
      typeof above === 'number' &&
      Number.isFinite(above) &&
      unit !== null
    )
      runningThreshold = { value: above, unit, variable: variableOf(catalog, signal.source) };
  }
  return {
    zoneId,
    singleOccupancy: version.single_occupancy,
    windowMinutes: version.aggregation_window_minutes,
    descriptions,
    standards,
    guardCodes,
    energyCode,
    runningThreshold,
  };
}

/** Lee el catálogo vigente de cada zona; una zona que no responde queda sin datos (no falla). */
export async function readZoneFacts(
  zoneIds: readonly string[],
  signal: AbortSignal,
): Promise<ReadonlyMap<string, ZoneFacts>> {
  const settled = await Promise.allSettled(
    zoneIds.map(async (zoneId) =>
      zoneFacts(await processPort.catalog.read({ path: { zone_id: zoneId } }, signal), zoneId),
    ),
  );
  const facts = new Map<string, ZoneFacts>();
  for (const result of settled)
    if (result.status === 'fulfilled') facts.set(result.value.zoneId, result.value);
  return facts;
}
