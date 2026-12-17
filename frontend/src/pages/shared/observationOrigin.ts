/**
 * De dónde se abre una observación (A-141): a qué sitio se vuelve y qué cola se está recorriendo.
 * Viaja en el estado de la navegación, nunca en la dirección. Sin origen, se abrió desde el día de su
 * zona y la cola es la de ese día.
 *
 * Quien la abra desde otra pantalla enlaza `observationPath(stop)` con `state={{ origin }}`.
 */
/** Las que faltan por revisar, las confirmadas sin acción o las dudosas. */
export type QueueKind = 'pending' | 'no_action' | 'doubtful';

const ORIGINS = {
  pending: { to: '/pending', title_text: 'coordinator.menu.pending' },
  history: { to: '/history', title_text: 'coordinator.menu.history' },
  notices: { to: '/notifications', title_text: 'coordinator.notices' },
  search: { to: '/findings', title_text: 'scr09.one_screen.place.search' },
  loops: { to: '/findings/loops', title_text: 'scr09.one_screen.place.loops' },
  closed: { to: '/findings/closed', title_text: 'scr09.one_screen.place.closed' },
  solutions: { to: '/zones', title_text: 'scr09.one_screen.place.solutions' },
} as const;

/** Las listas que enseñan la fila de la que se vuelve; las de búsqueda solo guardan su consulta. */
const REMEMBERS_ROW: ReadonlySet<string> = new Set(['pending', 'history']);

/** Una observación y dónde está. */
export interface Stop {
  readonly id: string;
  readonly zoneId: string;
  /** El día de la planta, `aaaa-mm-dd`. */
  readonly day: string;
  /** Es una dudosa (7E): no está en el día medido, se abre con su detalle por sí solo. */
  readonly doubtful?: true;
}

/** El aviso desde el que se abrió, y cómo estaba la lista: al volver se ve el mismo. */
export interface NoticePlace {
  readonly id: string;
  /** Cuántas páginas del servidor había cargadas. */
  readonly pages: number;
}

export interface Origin {
  readonly from: keyof typeof ORIGINS;
  /** Las que se están recorriendo, en su orden; sin ella, las del día de la zona. */
  readonly queue?: { readonly kind: QueueKind; readonly stops: readonly Stop[] };
  readonly notice?: NoticePlace;
  /** Cómo estaba la lista (su consulta), para volver a la misma fila; en «Soluciones en curso», la zona. */
  readonly view?: string;
}

/** El sitio al que se vuelve, por la clave de su nombre. */
export const originName = ({ from }: Origin): string => ORIGINS[from].title_text;

/**
 * Adónde se vuelve desde la observación `id`, tal como estaba: en «Pendientes» e «Historial», la lista
 * en la fila de esa observación; en «Avisos», el aviso por el que se entró.
 */
export function returnTo(
  { from, notice, view }: Origin,
  id: string,
): { readonly to: string; readonly state: { readonly notice: NoticePlace } | null } {
  const { to } = ORIGINS[from];
  if (from === 'notices') return { to, state: notice === undefined ? null : { notice } };
  if (from === 'solutions')
    return {
      to: view === undefined ? to : `${to}/${encodeURIComponent(view)}/solutions`,
      state: null,
    };
  const params = new URLSearchParams(view ?? '');
  if (REMEMBERS_ROW.has(from)) params.set('obs', id);
  const search = params.toString();
  return { to: search === '' ? to : `${to}?${search}`, state: null };
}

/** La dirección de la observación, sin decir de dónde se viene. */
export function observationPath({ id, zoneId, day, doubtful }: Stop): string {
  const alone = doubtful === true ? { dudosa: '1' } : {};
  return `/metrics?${new URLSearchParams({ z: zoneId, d: day, ver: id, ...alone }).toString()}`;
}

const isRecord = (value: unknown): value is Readonly<Record<string, unknown>> =>
  typeof value === 'object' && value !== null;

const isFrom = (value: unknown): value is Origin['from'] =>
  typeof value === 'string' && Object.hasOwn(ORIGINS, value);

const isStop = (value: unknown): value is Stop =>
  isRecord(value) &&
  typeof value.id === 'string' &&
  typeof value.zoneId === 'string' &&
  typeof value.day === 'string';

/** El aviso al que se vuelve, si la navegación lo trae. */
export function readNotice(state: unknown): NoticePlace | null {
  if (!isRecord(state) || !isRecord(state.notice)) return null;
  const { id, pages } = state.notice;
  return typeof id === 'string' &&
    typeof pages === 'number' &&
    Number.isInteger(pages) &&
    pages >= 1
    ? { id, pages }
    : null;
}

/** El origen que trae la navegación, o `null`: lo que no se entiende no cuenta. */
export function readOrigin(state: unknown): Origin | null {
  if (!isRecord(state) || !isRecord(state.origin)) return null;
  const { from, queue } = state.origin;
  if (!isFrom(from)) return null;
  const notice = readNotice(state.origin);
  if (notice !== null) return { from, notice };
  const view = typeof state.origin.view === 'string' ? { view: state.origin.view } : {};
  if (
    !isRecord(queue) ||
    (queue.kind !== 'pending' && queue.kind !== 'no_action' && queue.kind !== 'doubtful') ||
    !Array.isArray(queue.stops)
  )
    return { from, ...view };
  return { from, ...view, queue: { kind: queue.kind, stops: queue.stops.filter(isStop) } };
}

/** La observación de la que se vino a una página suya, para volver a ella; `null` si no es así. */
export function readObservation(state: unknown): Stop | null {
  return isRecord(state) && isStop(state.observation) ? state.observation : null;
}

/** ¿Pide la navegación abrirla ya para corregir la respuesta? */
export const asksToAdjust = (state: unknown): boolean => isRecord(state) && state.adjust === true;
