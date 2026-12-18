/**
 * El día en que vence un plazo, como lo lee una persona. `due_at` es el fin exclusivo que da el
 * servidor, la medianoche siguiente al último día hábil: decir esa fecha es decir un día de más. Es la
 * única cuenta de la consola, y la misma del servidor (`loop.calendar.last_day`).
 */
import { formatInTimeZone } from 'date-fns-tz';

/** El último instante dentro del plazo; un instante ilegible se devuelve igual, para que se diga. */
export function lastMoment(dueAt: string): string {
  const due = Date.parse(dueAt);
  return Number.isFinite(due) ? new Date(due - 1).toISOString() : dueAt;
}

/** El último día del plazo, `aaaa-mm-dd` en la zona horaria de la planta; `null` si es ilegible. */
export const dueDayOf = (dueAt: string, timeZone: string): string | null =>
  Number.isFinite(Date.parse(dueAt))
    ? formatInTimeZone(lastMoment(dueAt), timeZone, 'yyyy-MM-dd')
    : null;
