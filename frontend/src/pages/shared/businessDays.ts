/**
 * El último día de un plazo en días hábiles, para enseñarlo **antes** de comprometerlo. Es el espejo
 * de `add_business_days` (U-04, `loop.calendar.business_days`) con el calendario que declara la
 * planta: el día `days` hábil estrictamente posterior a `from`. Manda la fecha que devuelve el
 * servidor, que congela el plazo al registrar.
 */
export interface BusinessCalendar {
  /** Días ISO que se trabajan: 1 es lunes y 7, domingo. */
  readonly working_weekdays: readonly number[];
  /** `aaaa-mm-dd`. */
  readonly non_working_dates: readonly string[];
}

/**
 * ¿Cuenta todos los días? Con los siete y ninguna fecha excluida, un día hábil es un día, y la
 * consola dice «días» (R-2). Sin calendario no se sabe: dice «días hábiles», como siempre.
 */
export function countsEveryDay(calendar: BusinessCalendar | null | undefined): boolean {
  return (
    calendar != null &&
    new Set(calendar.working_weekdays.filter((day) => day >= 1 && day <= 7)).size === 7 &&
    calendar.non_working_dates.length === 0
  );
}

const DAY = 86_400_000;
/** El tope del servidor: diez años de días hábiles. */
const MOST = 3_660;

/** `aaaa-mm-dd`, o `null` si el calendario o el plazo no sirven para calcularlo. */
export function lastBusinessDay(
  from: string,
  days: number,
  calendar: BusinessCalendar,
): string | null {
  const working = new Set(calendar.working_weekdays.filter((day) => day >= 1 && day <= 7));
  const off = new Set(calendar.non_working_dates);
  let at = Date.parse(`${from}T00:00:00Z`);
  if (!Number.isInteger(days) || days < 1 || days > MOST || working.size === 0) return null;
  if (!Number.isFinite(at)) return null;
  for (let left = days; left > 0;) {
    at += DAY;
    const date = new Date(at);
    if (working.has(date.getUTCDay() || 7) && !off.has(date.toISOString().slice(0, 10))) left -= 1;
  }
  return new Date(at).toISOString().slice(0, 10);
}
