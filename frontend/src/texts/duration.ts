/**
 * El único formateador de duraciones de la consola (R-EXP-12, A-154): el servidor da
 * milisegundos enteros y la pantalla los muestra en segundos, minutos u horas, nunca en «ms».
 * La misma cifra se lee igual en todas las pantallas (sistema visual v1, VIG-366): el detalle, la
 * foto, Métricas, Mes, las listas y Proceso llaman a este módulo y a ningún otro. Se redondea solo
 * aquí, al mostrar.
 *
 * Por debajo de un minuto, segundos con un decimal como máximo («4,2 s»); después, unidades
 * enteras sin las que valen cero («1 min 5 s», «2 h 3 min»). Una duración positiva nunca se lee
 * «0 s»: por debajo de una décima, «menos de 0,1 s».
 *
 * Quedan fuera, a propósito, la duración exacta de la cobertura (UI-11, hasta el milisegundo) y la
 * latencia de la puesta en marcha de SCR-06, que está en actas firmadas.
 */
import { text } from '@/texts';

const seconds = new Intl.NumberFormat('es-CO', { maximumFractionDigits: 1 });

/** `null` si el valor no es un número finito y no negativo. */
export function formatDuration(ms: number): string | null {
  if (!Number.isFinite(ms) || ms < 0) return null;
  const tenths = Math.round(ms / 100) / 10;
  if (tenths === 0 && ms > 0) return text('common.duration_below_tenth');
  if (tenths < 60) return `${seconds.format(tenths)} s`;
  const total = Math.round(ms / 1000);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const rest = total % 60;
  if (hours > 0)
    return minutes === 0 ? `${String(hours)} h` : `${String(hours)} h ${String(minutes)} min`;
  return rest === 0 ? `${String(minutes)} min` : `${String(minutes)} min ${String(rest)} s`;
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
  return duration(minutes * 60_000);
}
