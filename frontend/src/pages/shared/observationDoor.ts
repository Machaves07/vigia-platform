/**
 * Una observación, una sola pantalla (A-141, R-1): quien responde observaciones las ve siempre en sus
 * cuatro pasos, entre por donde entre. La pantalla anterior queda para los demás roles y para lo que
 * no tiene episodio medido, que no está en el día de ninguna zona.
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

/** Dónde está en sus pasos; `null` si no tiene episodio medido o no se sabe su día. */
export function stopOf(finding: Placeable, timeZone: string): Stop | null {
  const day = finding.subject_kind === 'finding' ? localDay(finding.occurred_at, timeZone) : null;
  return day === null ? null : { id: finding.finding_state_id, zoneId: finding.zone_id, day };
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
