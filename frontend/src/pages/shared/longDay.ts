/** El día con su nombre, en letras: lo usan Métricas y lo compartido, sin depender de una pantalla. */

const LONG_DAY = new Intl.DateTimeFormat('es-CO', {
  weekday: 'long',
  day: 'numeric',
  month: 'long',
  timeZone: 'UTC',
});

/** «sábado 12 de diciembre». */
export function longDay(day: string): string {
  return LONG_DAY.format(Date.parse(`${day}T12:00:00Z`)).replace(',', '');
}
