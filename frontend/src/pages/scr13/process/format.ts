/** Formato es-CO de números, minutos y porcentajes, y relleno de los textos con `{marcas}`. */
import { text } from '@/texts';

const NUMBER = new Intl.NumberFormat('es-CO', { maximumFractionDigits: 1 });
const PERCENT = new Intl.NumberFormat('es-CO', { style: 'percent', maximumFractionDigits: 1 });

/**
 * ¿Es `zone` una zona horaria IANA que el navegador conoce? Una planta con una zona que no lo es no
 * tumba la pantalla: su minuto a minuto no se pide y los días por defecto se calculan en UTC.
 */
export function validTimeZone(zone: string | undefined): zone is string {
  if (zone === undefined || zone === '') return false;
  try {
    new Intl.DateTimeFormat('es-CO', { timeZone: zone });
    return true;
  } catch {
    return false;
  }
}

export function number(value: number): string {
  return NUMBER.format(value);
}

/** Milisegundos del servidor como minutos (solo cambia la unidad, no recalcula). */
export function minutes(ms: number): string {
  return NUMBER.format(ms / 60_000);
}

export function seconds(ms: number): string {
  return NUMBER.format(ms / 1000);
}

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
