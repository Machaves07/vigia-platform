/**
 * De dónde se abre una observación (A-141): a qué sitio se vuelve y qué cola se está recorriendo.
 * Viaja en el estado de la navegación, nunca en la dirección. Sin origen, se abrió desde el día de su
 * zona y la cola es la de ese día.
 *
 * Quien la abra desde otra pantalla enlaza `observationPath(stop)` con `state={{ origin }}`.
 */
/** Las que faltan por revisar, o las confirmadas sin acción. */
export type QueueKind = 'pending' | 'no_action';

const ORIGINS = {
  pending: { to: '/pending', title_text: 'coordinator.menu.pending' },
  history: { to: '/history', title_text: 'coordinator.menu.history' },
} as const;

/** Una observación y dónde está. */
export interface Stop {
  readonly id: string;
  readonly zoneId: string;
  /** El día de la planta, `aaaa-mm-dd`. */
  readonly day: string;
}

export interface Origin {
  readonly from: keyof typeof ORIGINS;
  /** Las que se están recorriendo, en su orden; sin ella, las del día de la zona. */
  readonly queue?: { readonly kind: QueueKind; readonly stops: readonly Stop[] };
}

export const originPlace = ({ from }: Origin) => ORIGINS[from];

/** La dirección de la observación, sin decir de dónde se viene. */
export function observationPath({ id, zoneId, day }: Stop): string {
  return `/metrics?${new URLSearchParams({ z: zoneId, d: day, ver: id }).toString()}`;
}

const isRecord = (value: unknown): value is Readonly<Record<string, unknown>> =>
  typeof value === 'object' && value !== null;

const isStop = (value: unknown): value is Stop =>
  isRecord(value) &&
  typeof value.id === 'string' &&
  typeof value.zoneId === 'string' &&
  typeof value.day === 'string';

/** El origen que trae la navegación, o `null`: lo que no se entiende no cuenta. */
export function readOrigin(state: unknown): Origin | null {
  if (!isRecord(state) || !isRecord(state.origin)) return null;
  const { from, queue } = state.origin;
  if (from !== 'pending' && from !== 'history') return null;
  if (
    !isRecord(queue) ||
    (queue.kind !== 'pending' && queue.kind !== 'no_action') ||
    !Array.isArray(queue.stops)
  )
    return { from };
  return { from, queue: { kind: queue.kind, stops: queue.stops.filter(isStop) } };
}
