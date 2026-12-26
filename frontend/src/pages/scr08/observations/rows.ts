/**
 * Las filas de «Pendientes» e «Historial» del coordinador SST (A-141): de la bandeja y del histórico,
 * tal como las da el servidor, al día y la hora de su planta. Aquí solo se ordena, se agrupa y se
 * nombra: ni se cuenta de más ni se calcula ningún plazo.
 */
import { formatInTimeZone } from 'date-fns-tz';

import { dueDayOf } from '@/components/DueDay/lastMoment';

import { fill, longDay } from '@/pages/scr13/metrics/format';
import { figureOf, type Figure, type ObservedInZone } from '@/pages/shared/inZone';
import { validTimeZone } from '@/pages/shared/timeZone';
import type { Plant } from '@/ports/scr08Findings';

/** Lo que tienen en común una fila de la bandeja y una del histórico. */
interface Observed extends ObservedInZone {
  readonly finding_state_id: string;
  readonly subject_kind: string;
  readonly plant_id: string;
  readonly zone_id: string;
  readonly occurred_at: string;
  readonly time_aggregated: boolean;
  readonly aggregation_window_minutes: number | null;
  /** Lo visto con la máquina en marcha (A-139): dato secundario, nunca la exposición. */
  readonly exposure_ms: number | null;
}

export interface Placed<T extends Observed> {
  readonly item: T;
  readonly timeZone: string;
  /** El día de la planta, `aaaa-mm-dd`. */
  readonly day: string;
  /** La hora; en zona unipersonal, su ventana (BR-LAZ-06). */
  readonly time: string;
}

const MINUTE = 60_000;

/** Cada una en su día y su hora. Dos de la misma zona en el mismo minuto llevan los segundos. */
export function placed<T extends Observed>(
  items: readonly T[],
  plants: readonly Plant[],
): readonly Placed<T>[] {
  const rows = items.flatMap((item) => {
    const at = Date.parse(item.occurred_at);
    if (!Number.isFinite(at)) return [];
    const declared = plants.find((plant) => plant.plant_id === item.plant_id)?.timezone;
    return [{ item, at, timeZone: validTimeZone(declared) ? declared : 'UTC' }];
  });
  const minuteOf = ({ item, at }: (typeof rows)[number]) =>
    // eslint-disable-next-line no-restricted-syntax -- A-154: agrupa por minuto del reloj, no muestra una duración
    `${item.zone_id}:${String(Math.floor(at / MINUTE))}`;
  const inMinute = new Map<string, number>();
  for (const row of rows) inMinute.set(minuteOf(row), (inMinute.get(minuteOf(row)) ?? 0) + 1);
  return rows.map((row) => {
    const { item, at, timeZone } = row;
    const clock = (moment: number, form = 'HH:mm') => formatInTimeZone(moment, timeZone, form);
    const time = item.time_aggregated
      ? `${clock(at)}–${clock(at + (item.aggregation_window_minutes ?? 0) * MINUTE)}`
      : clock(at, (inMinute.get(minuteOf(row)) ?? 0) > 1 ? 'HH:mm:ss' : 'HH:mm');
    return { item, timeZone, day: clock(at, 'yyyy-MM-dd'), time };
  });
}

/** Seguidas del mismo día, juntas: el orden es el que traen. */
export function byDay<R extends { readonly day: string }>(
  rows: readonly R[],
): readonly { readonly day: string; readonly rows: readonly R[] }[] {
  const days = new Map<string, R[]>();
  for (const row of rows) days.set(row.day, [...(days.get(row.day) ?? []), row]);
  return [...days].map(([day, own]) => ({ day, rows: own }));
}

/** «Sábado 12 de diciembre». */
export function dayTitle(day: string): string {
  const name = longDay(day);
  return name.charAt(0).toLocaleUpperCase('es-CO') + name.slice(1);
}

/** Cuánto hace que ocurrió, en días de la planta: «De hoy», «Espera desde ayer»… */
export function waiting(day: string, today: string): string {
  const days = Math.round((Date.parse(today) - Date.parse(day)) / 86_400_000);
  if (days <= 0) return fill('scr08_lists.wait.today');
  if (days === 1) return fill('scr08_lists.wait.yesterday');
  return fill('scr08_lists.wait.days', { count: days });
}

/**
 * El último día de un plazo de acción, dicho entero. `due_at` es el fin exclusivo: la medianoche
 * siguiente al último día hábil (`DueDay`).
 */
export function lastDay(dueAt: string, timeZone: string): string | null {
  const day = dueDayOf(dueAt, timeZone);
  return day === null ? null : longDay(day);
}

/**
 * La cifra de una fila: su tiempo en zona (A-154, R-EXP-8). Una zona unipersonal da su hora por
 * ventana (`time_aggregated`) y ninguna cifra por observación (R-EXP-9, D4).
 */
export function figureOfRow(item: Observed): Figure {
  return figureOf(item, item.time_aggregated);
}

/** Lo visto en marcha de una fila, si se puede decir: en una zona unipersonal, nunca. */
export function seenOfRow(item: Observed): number | null {
  return item.time_aggregated ? null : item.exposure_ms;
}

/** La más larga por su tiempo en zona, para la proporción de las barras. */
export function longestOf(rows: readonly { readonly item: Observed }[]): number {
  return Math.max(1, ...rows.map(({ item }) => figureOfRow(item).ms ?? 0));
}
