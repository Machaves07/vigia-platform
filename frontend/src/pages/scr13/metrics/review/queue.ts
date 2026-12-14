/** El recorrido de las observaciones de un día (A-139): en qué orden se pasa y cuáles faltan. */
import { formatInTimeZone } from 'date-fns-tz';

import type { MeasuredObservation, MinuteState } from '@/ports/scr13Measured';
import { clockAt } from '../format';
import type { ZoneDay } from '../phrases';

export interface Item {
  readonly id: string;
  readonly index: number;
  readonly observation: MeasuredObservation;
}

/** Las que una persona revisa, en orden de hora: sin las de riesgo controlado, que no se revisan. */
export function itemsOf({ day }: ZoneDay): readonly Item[] {
  return day.observations.flatMap((observation, index) =>
    observation.finding_state_id === null || observation.state === 'controlled'
      ? []
      : [{ id: observation.finding_state_id, index, observation }],
  );
}

/** Las que faltan por revisar, sin contar `except`. */
export function pendingOf(entry: ZoneDay, except: string | null = null): readonly Item[] {
  return itemsOf(entry).filter(
    ({ id, observation }) => observation.state === 'pending' && id !== except,
  );
}

/** La siguiente por revisar después de `id` y, si no queda ninguna detrás, la primera del día. */
export function nextPending(entry: ZoneDay, id: string): string | null {
  const left = pendingOf(entry, id);
  const here = entry.day.observations.findIndex((each) => each.finding_state_id === id);
  return (left.find(({ index }) => index > here) ?? left[0])?.id ?? null;
}

/**
 * La hora de una observación: con segundos si otra empieza en su mismo minuto. En una zona
 * unipersonal, su ventana: el servidor no da el minuto (BR-LAZ-06).
 */
export function timeOf({ zone, day }: ZoneDay, observation: MeasuredObservation): string {
  const from = clockAt(day.start, observation.at, zone.timezone);
  if (zone.single_occupancy)
    return `${from}–${clockAt(day.start, observation.at + zone.aggregation_minutes, zone.timezone)}`;
  const twins = day.observations.filter(
    (each) => each.at === observation.at && each.state !== 'controlled',
  );
  return twins.length > 1
    ? formatInTimeZone(observation.started_at, zone.timezone, 'HH:mm:ss')
    : from;
}

const STATES: Readonly<Record<string, MinuteState>> = {
  confirmed: 'confirmed',
  false_positive: 'false_alarm',
  authorized_operation: 'authorized',
  controlled_risk: 'controlled',
};

/** El estado con que se ve una clasificación; sin ninguna, por revisar. */
export function stateOfOutcome(outcome: string | null): MinuteState {
  return outcome === null ? 'pending' : (STATES[outcome] ?? 'pending');
}
