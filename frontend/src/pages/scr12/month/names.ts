/** El nombre de un mes (`aaaa-mm`) en español. */
const MONTH_YEAR = new Intl.DateTimeFormat('es-CO', {
  month: 'long',
  year: 'numeric',
  timeZone: 'UTC',
});
const MONTH = new Intl.DateTimeFormat('es-CO', { month: 'long', timeZone: 'UTC' });

const middle = (period: string) => Date.parse(`${period}-15T12:00:00Z`);

/** «diciembre de 2026». */
export const monthName = (period: string) => MONTH_YEAR.format(middle(period));

/** «diciembre». */
export const monthOnly = (period: string) => MONTH.format(middle(period));

export const capital = (value: string) =>
  value.charAt(0).toLocaleUpperCase('es-CO') + value.slice(1);
