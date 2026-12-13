/**
 * Cálculos de presentación del minuto a minuto (TASK-625), puros y sin estado.
 *
 * - Los minutos que no llegaron son **huecos**: su casilla lleva `point = null` y ninguna gráfica
 *   la dibuja como cero (BR-CTR-52). Solo cuentan como hueco las casillas que ya empezaron.
 * - En una zona unipersonal (BR-LAZ-06) la serie llega en ventanas de su ancho, con la cuadrícula
 *   de `occurred_at_bucket` (ventanas contadas desde 1970-01-01T00:00Z): el rango pedido se alinea
 *   a esa cuadrícula y nunca pasa de 24 h.
 */
import { fromZonedTime, formatInTimeZone } from 'date-fns-tz';
import type { MinutePoint, MinuteSeries } from '@/ports/scr13Process';

const MINUTE_MS = 60_000;
const DAY_MS = 24 * 60 * MINUTE_MS;

export interface Range {
  readonly fromMs: number;
  readonly toMs: number;
}

/** El día local `aaaa-mm-dd` de la planta como intervalo `[00:00, 24:00)` en UTC. */
export function localDay(day: string, timeZone: string): Range {
  const fromMs = fromZonedTime(`${day}T00:00:00`, timeZone).getTime();
  const [year, month, date] = day.split('-').map(Number) as [number, number, number];
  const next = new Date(Date.UTC(year, month - 1, date + 1)).toISOString().slice(0, 10);
  return { fromMs, toMs: fromZonedTime(`${next}T00:00:00`, timeZone).getTime() };
}

/**
 * El rango que se pide para un día: el día local tal cual, o en una zona unipersonal el que empieza
 * en la ventana que contiene las 00:00 locales y acaba en la ventana que contiene las 24:00 locales,
 * recortado a las ventanas enteras que caben en 24 h (el tope del servidor).
 */
export function requestRange(day: Range, windowMinutes: number | null): Range {
  if (windowMinutes === null) return day;
  const width = windowMinutes * MINUTE_MS;
  // Sin un ancho válido se pide el día tal cual: el servidor lo rechaza con su 400 explicado.
  if (!(Number.isFinite(width) && width > 0)) return day;
  const fromMs = Math.floor(day.fromMs / width) * width;
  const ceil = Math.ceil(day.toMs / width) * width;
  const most = fromMs + Math.floor(DAY_MS / width) * width;
  return { fromMs, toMs: Math.min(ceil, most) };
}

export interface Slot {
  readonly startMs: number;
  /** `null` = hueco (sin dato) o casilla que aún no empezó (`future`). */
  readonly point: MinutePoint | null;
  readonly future: boolean;
}

/** Margen con que el servidor cierra una ventana unipersonal antes de servirla (TASK-630). */
export const CLOSED_GRACE_MS = 60 * MINUTE_MS;

/**
 * Una casilla por minuto (o por ventana) del rango, con el punto recibido o `null`. Una casilla
 * aún no empezada (o, en zona unipersonal, una ventana sin cerrar con su margen) no es hueco.
 */
export function slots(series: MinuteSeries, range: Range, nowMs: number): readonly Slot[] {
  const width = series.aggregation_minutes * MINUTE_MS;
  // Un ancho no positivo dejaría el bucle sin fin: fallo cerrado, la vista no se pinta.
  if (!(Number.isFinite(width) && width > 0)) throw new Error('Ancho de ventana no válido.');
  const byStart = new Map<number, MinutePoint>();
  for (const point of series.points) byStart.set(Date.parse(point.minute), point);
  const result: Slot[] = [];
  for (let start = range.fromMs; start < range.toMs; start += width) {
    const future = series.single_occupancy
      ? start + width > nowMs - CLOSED_GRACE_MS
      : start >= nowMs;
    const point = byStart.get(start) ?? null;
    result.push({ startMs: start, point, future: point === null && future });
  }
  return result;
}

export interface Gap {
  readonly fromMs: number;
  readonly toMs: number;
  readonly minutes: number;
}

/** Los tramos seguidos sin dato (casillas ya empezadas sin punto). */
export function gaps(list: readonly Slot[], widthMinutes: number): readonly Gap[] {
  const result: Gap[] = [];
  let open: number | null = null;
  let count = 0;
  const close = (endMs: number) => {
    if (open !== null) result.push({ fromMs: open, toMs: endMs, minutes: count * widthMinutes });
    open = null;
    count = 0;
  };
  for (const slot of list) {
    if (slot.point === null && !slot.future) {
      open ??= slot.startMs;
      count += 1;
    } else close(slot.startMs);
  }
  const last = list.at(-1);
  if (last !== undefined) close(last.startMs + widthMinutes * MINUTE_MS);
  return result;
}

export type StripState = 'asserted' | 'deasserted' | 'changing' | 'no_data' | 'future';

/**
 * El estado de una señal 0/1 en una casilla: 1, 0, cambió o sin dato. Cambió si `changes > 0`, que
 * solo cuenta pasos entre lecturas válidas seguidas, o si estuvo activa un rato y terminó en 0. Que
 * falten segundos no dice que se haya movido: los quita una lectura perdida (`invalid_ms`) o un
 * minuto que llegó a medias porque el nodo cortó y volvió, y eso no lo dice ningún campo.
 */
export function signalState(slot: Slot, code: string, widthMinutes: number): StripState {
  if (slot.future) return 'future';
  const { point } = slot;
  const signal = point?.signals.find((entry) => entry.signal_code === code);
  if (point === null || signal === undefined) return 'no_data';
  if (signal.changes > 0) return 'changing';
  // En una ventana de varios minutos pueden faltar algunos: solo cuenta lo que llegó.
  const width = Math.min(widthMinutes, point.minutes_received) * MINUTE_MS;
  if (signal.invalid_ms >= width) return 'no_data';
  if (signal.asserted_ms === 0) return 'deasserted';
  if (signal.value_at_close === 'asserted') return 'asserted';
  const short = width - signal.asserted_ms - signal.invalid_ms;
  // Una ventana unipersonal no dice cómo terminó: lo que falte puede ser de los minutos que llegaron
  // a medias, uno por cada corte, y cada corte se llevó además algún minuto entero.
  const halves =
    signal.value_at_close === null ? (widthMinutes - point.minutes_received + 1) * MINUTE_MS : 0;
  return short > halves ? 'changing' : 'asserted';
}

export interface Segment {
  readonly state: StripState;
  readonly fromMs: number;
  readonly toMs: number;
  readonly slots: number;
}

/** Tramos seguidos con el mismo estado (la franja de una señal). */
export function segments(
  list: readonly Slot[],
  widthMinutes: number,
  stateOf: (slot: Slot) => StripState,
): readonly Segment[] {
  const width = widthMinutes * MINUTE_MS;
  const result: Segment[] = [];
  for (const slot of list) {
    const state = stateOf(slot);
    const last = result.at(-1);
    if (last?.state === state && last.toMs === slot.startMs)
      result[result.length - 1] = { ...last, toMs: slot.startMs + width, slots: last.slots + 1 };
    else result.push({ state, fromMs: slot.startMs, toMs: slot.startMs + width, slots: 1 });
  }
  return result;
}

/** Los códigos de señal de la serie: las de rol `guard` primero (P1), luego en orden alfabético. */
export function signalCodes(
  points: readonly { readonly signals: readonly { readonly signal_code: string }[] }[],
  guards: ReadonlySet<string> = new Set(),
): readonly string[] {
  const codes = [...new Set(points.flatMap((point) => point.signals.map((s) => s.signal_code)))];
  return codes.sort((a, b) => {
    const rank = Number(!guards.has(a)) - Number(!guards.has(b));
    return rank !== 0 ? rank : a.localeCompare(b, 'es-CO');
  });
}

export function clock(ms: number, timeZone: string): string {
  return formatInTimeZone(ms, timeZone, 'HH:mm');
}
