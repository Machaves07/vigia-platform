/** Formato es-CO de números y porcentajes, y relleno de los textos con `{marcas}`. */
import { text } from '@/texts';

const NUMBER = new Intl.NumberFormat('es-CO', { maximumFractionDigits: 1 });
const PERCENT = new Intl.NumberFormat('es-CO', { style: 'percent', maximumFractionDigits: 1 });

export function number(value: number): string {
  return NUMBER.format(value);
}

/*
 * Las duraciones no se formatean aquí: salen del único formateador de la consola,
 * `@/texts/duration` (R-EXP-12, A-154).
 */

export function percent(ratio: number): string {
  return PERCENT.format(ratio);
}

export function fill(key: string, values: Readonly<Record<string, string | number>>): string {
  return Object.entries(values).reduce(
    (result, [name, value]) =>
      result.replaceAll(`{${name}}`, typeof value === 'number' ? number(value) : value),
    text(key),
  );
}
