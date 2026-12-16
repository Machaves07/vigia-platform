/**
 * Una observación, una sola pantalla (A-141, R-1): quien responde observaciones las ve siempre en sus
 * cuatro pasos, entre por donde entre. La pantalla anterior queda para los demás roles. Una dudosa no
 * tiene episodio medido ni está en el día de ninguna zona: va a los mismos pasos, y se dice (7E).
 */
import { formatInTimeZone } from 'date-fns-tz';

import { observationPath, readOrigin, type Origin, type Stop } from './observationOrigin';
import { validTimeZone } from './timeZone';

/** ¿La sesión abre las observaciones en sus pasos? Responde, y puede leer el día medido. */
export function opensSteps(permissions: { has(key: string): boolean }): boolean {
  return ['findings.classify', 'findings.read', 'metrics.read'].every((key) =>
    permissions.has(key),
  );
}

/** El día de la planta en que ocurrió; `null` si la fecha o la zona horaria no se entienden. */
export function localDay(instant: string, timeZone: string): string | null {
  return Number.isFinite(Date.parse(instant)) && validTimeZone(timeZone)
    ? formatInTimeZone(instant, timeZone, 'yyyy-MM-dd')
    : null;
}

interface Placeable {
  readonly finding_state_id: string;
  readonly subject_kind: string;
  readonly zone_id: string;
  readonly occurred_at: string;
}

/** Dónde está en sus pasos; `null` si no se sabe su día o esta versión no conoce su clase. */
export function stopOf(finding: Placeable, timeZone: string): Stop | null {
  const { subject_kind: kind } = finding;
  const day =
    kind === 'finding' || kind === 'detection' ? localDay(finding.occurred_at, timeZone) : null;
  if (day === null) return null;
  const stop = { id: finding.finding_state_id, zoneId: finding.zone_id, day };
  return kind === 'detection' ? { ...stop, doubtful: true } : stop;
}

/** Una puerta: adónde va y de dónde se dice que se viene. */
export interface Door {
  readonly to: string;
  readonly state: {
    readonly origin?: Origin;
    /** Ya para cambiar la respuesta. */
    readonly adjust?: true;
    /** Se pide la pantalla anterior a propósito: en el día no está. */
    readonly whole?: true;
  };
}

export function doorTo(stop: Stop, origin: Origin | null, adjust = false): Door {
  return {
    to: observationPath(stop),
    state: { ...(origin === null ? {} : { origin }), ...(adjust ? { adjust: true } : {}) },
  };
}

const flag = (state: unknown, key: string): boolean =>
  typeof state === 'object' &&
  state !== null &&
  key in state &&
  (state as Readonly<Record<string, unknown>>)[key] === true;

/** ¿Se pidió la pantalla anterior porque en el día no está? */
export const asksForWhole = (state: unknown): boolean => flag(state, 'whole');

/** Lo que una dirección anterior deja dicho al pasar a los pasos: de dónde se vino y si se corrige. */
export function carried(state: unknown): { origin: Origin | null; adjust: boolean } {
  return { origin: readOrigin(state), adjust: flag(state, 'adjust') || flag(state, 'reclassify') };
}
