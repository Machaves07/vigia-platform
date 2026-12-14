/**
 * Las observaciones de un día de una zona, como se recorren (A-141): las que faltan por revisar, o las
 * confirmadas que no tienen acción. Cada una se abre y se registra por separado.
 */
import { formatInTimeZone } from 'date-fns-tz';

import type { QueueKind } from '@/pages/shared/observationOrigin';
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

/** La cola a la que pertenece; ninguna si no espera una respuesta ni una acción. */
export function kindOf(observation: MeasuredObservation | undefined): QueueKind | null {
  if (observation?.state === 'pending') return 'pending';
  return observation?.state === 'confirmed' && observation.lifecycle_state === 'open'
    ? 'no_action'
    : null;
}

/** Las de la cola `kind` de ese día, en orden de hora. */
export function queueOf(entry: ZoneDay, kind: QueueKind | null): readonly Item[] {
  return kind === null
    ? []
    : itemsOf(entry).filter(({ observation }) => kindOf(observation) === kind);
}

/** Las que faltan por revisar, sin contar `except`. */
export function pendingOf(entry: ZoneDay, except: string | null = null): readonly Item[] {
  return queueOf(entry, 'pending').filter(({ id }) => id !== except);
}

/** La siguiente a `id` en una lista en orden y, si no queda ninguna detrás, la primera. */
export function nextIn(ids: readonly string[], id: string, all: readonly string[]): string | null {
  const after = new Set(all.slice(all.indexOf(id) + 1));
  return (
    ids.find((each) => each !== id && after.has(each)) ?? ids.find((each) => each !== id) ?? null
  );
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

/** Cuánto antes pudo pasar lo mismo (A-141). */
const REACH_MS = 20 * 60_000;

/**
 * La última ya respondida de la misma zona en los 20 minutos anteriores: su respuesta se ofrece, y
 * solo se aplica si la persona la pide.
 */
export function answeredBefore(entry: ZoneDay, id: string): Item | null {
  const items = itemsOf(entry);
  const here = items.find((item) => item.id === id);
  if (here === undefined) return null;
  const at = Date.parse(here.observation.started_at);
  return (
    items.findLast(({ id: other, observation }) => {
      const gap = at - Date.parse(observation.started_at);
      return other !== id && observation.state !== 'pending' && gap >= 0 && gap <= REACH_MS;
    }) ?? null
  );
}
