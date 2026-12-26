/**
 * El porcentaje de la consola: «2,8 %», «0,19 %»; algo que no es cero nunca dice 0 %. Vive aquí, y no
 * en el formato de Métricas, para que la exposición (`inZone.tsx`) lo use sin arrastrar las palabras
 * de Métricas a las pantallas que no las cargan (SCR-08, presupuesto de tamaño NFR-APP-01).
 */
import { text } from '@/texts';

const formats = new Map<number, Intl.NumberFormat>();

function decimal(value: number, digits: number): string {
  let format = formats.get(digits);
  if (format === undefined) {
    format = new Intl.NumberFormat('es-CO', { maximumFractionDigits: digits });
    formats.set(digits, format);
  }
  return format.format(value);
}

export function percentOf(ratio: number): string {
  const value = ratio * 100;
  if (value > 0 && value < 0.01) return text('scr13_day.tiny_ratio');
  return `${decimal(value, value < 1 ? 2 : 1)}\u00a0%`;
}
