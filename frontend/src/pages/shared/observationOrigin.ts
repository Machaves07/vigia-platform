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
  notices: { to: '/notifications', title_text: 'coordinator.notices' },
} as const;

/** Una observación y dónde está. */
export interface Stop {
  readonly id: string;
  readonly zoneId: string;
  /** El día de la planta, `aaaa-mm-dd`. */
  readonly day: string;
}

/** El aviso desde el que se abrió, y cómo estaba la lista: al volver se ve el mismo. */
export interface NoticePlace {
  readonly id: string;
  readonly asks: boolean;
  /** Cuántas páginas del servidor había cargadas. */
  readonly pages: number;
}

export interface Origin {
  readonly from: keyof typeof ORIGINS;
  /** Las que se están recorriendo, en su orden; sin ella, las del día de la zona. */
  readonly queue?: { readonly kind: QueueKind; readonly stops: readonly Stop[] };
  readonly notice?: NoticePlace;
}

/** El sitio al que se vuelve, su nombre y lo que necesita para quedar como estaba. */
export const originPlace = ({ from, notice }: Origin) => ({
  ...ORIGINS[from],
  state: notice === undefined ? null : { notice },
});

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

/** El aviso al que se vuelve, si la navegación lo trae. */
export function readNotice(state: unknown): NoticePlace | null {
  if (!isRecord(state) || !isRecord(state.notice)) return null;
  const { id, asks, pages } = state.notice;
  return typeof id === 'string' &&
    typeof asks === 'boolean' &&
    typeof pages === 'number' &&
    Number.isInteger(pages) &&
    pages >= 1
    ? { id, asks, pages }
    : null;
}

/** El origen que trae la navegación, o `null`: lo que no se entiende no cuenta. */
export function readOrigin(state: unknown): Origin | null {
  if (!isRecord(state) || !isRecord(state.origin)) return null;
  const { from, queue } = state.origin;
  if (from !== 'pending' && from !== 'history' && from !== 'notices') return null;
  const notice = readNotice(state.origin);
  if (notice !== null) return { from, notice };
  if (
    !isRecord(queue) ||
    (queue.kind !== 'pending' && queue.kind !== 'no_action') ||
    !Array.isArray(queue.stops)
  )
    return { from };
  return { from, queue: { kind: queue.kind, stops: queue.stops.filter(isStop) } };
}
