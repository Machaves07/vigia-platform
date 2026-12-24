/**
 * El único formateador de duraciones de la consola (R-EXP-12, A-154): el servidor da
 * milisegundos enteros y la pantalla los muestra en segundos, minutos u horas, nunca en «ms».
 * La misma cifra se lee igual en todas las pantallas (sistema visual v1, VIG-366): el detalle, la
 * foto, Métricas, Mes, las listas, la hoja de vida, SCR-11 y Proceso llaman a este módulo y a ningún
 * otro. Fuera de aquí nadie pasa milisegundos a otra unidad para mostrarlos: lo vigila
 * `no-restricted-syntax` (`eslint.config.js`, «A-154»).
 *
 * **Redondeo**, siempre al más cercano y solo aquí, al mostrar:
 * - por debajo de un minuto, a la décima de segundo: «4,2 s», «59,9 s»;
 * - de un minuto a una hora, al segundo: «1 min 5 s», «41 min 45 s»;
 * - desde una hora, al minuto: «2 h 5 min», «23 h 6 min». No se trunca: 1 h 29 min 40 s es «1 h 30 min».
 *
 * El escalón lo decide la cifra ya redondeada: 59,96 s es «1 min» y 59 min 59,6 s es «1 h».
 * Una duración positiva nunca se lee «0 s»: por debajo de una décima, «menos de 0,1 s».
 *
 * Entre la cifra y su unidad, y entre «2 h» y «5 min», va un espacio duro (`\u00a0`): la duración
 * no se parte al final de una línea.
 *
 * Quedan fuera, a propósito y con su motivo en `eslint.config.js`: la duración exacta de la
 * cobertura (UI-11), el cronómetro y la latencia de SCR-06, los desfases con signo de un reloj y el
 * tiempo relativo («hace 2 horas»).
 */
import { text } from '@/texts';

const NB = '\u00a0';
const SECOND = 1000;
const MINUTE = 60 * SECOND;
const HOUR = 60 * MINUTE;
const tenths = new Intl.NumberFormat('es-CO', { maximumFractionDigits: 1 });

const amount = (value: number, unit: string) => `${String(value)}${NB}${unit}`;

/** `null` si el valor no es un número finito y no negativo. */
export function formatDuration(ms: number): string | null {
  if (!Number.isFinite(ms) || ms < 0) return null;
  const inTenths = Math.round(ms / (SECOND / 10));
  if (inTenths === 0) return ms > 0 ? text('common.duration_below_tenth') : amount(0, 's');
  if (inTenths < 600) return `${tenths.format(inTenths / 10)}${NB}s`;
  const inSeconds = Math.round(ms / SECOND);
  if (inSeconds < 3600) {
    const minutes = Math.floor(inSeconds / 60);
    const rest = inSeconds % 60;
    return rest === 0
      ? amount(minutes, 'min')
      : `${amount(minutes, 'min')}${NB}${amount(rest, 's')}`;
  }
  const inMinutes = Math.round(ms / MINUTE);
  const hours = Math.floor(inMinutes / 60);
  const minutes = inMinutes % 60;
  return minutes === 0 ? amount(hours, 'h') : `${amount(hours, 'h')}${NB}${amount(minutes, 'min')}`;
}

/** `formatDuration` para las cifras que siempre llegan: sin un número válido, «—». */
export function duration(ms: number): string {
  return formatDuration(ms) ?? text('common.duration_unavailable');
}

/**
 * Las cifras que el servidor da en minutos con decimales (el indicador mensual, A-153): se pasan a
 * milisegundos y se leen con el mismo formateador, nunca como número suelto.
 */
export function durationOfMinutes(minutes: number): string {
  return duration(minutes * MINUTE);
}

/** La parte de cada hora que representa un cociente («Son 2,9 s por hora»). */
export function durationPerHour(ratio: number): string {
  return duration(ratio * HOUR);
}
