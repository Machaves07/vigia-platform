/** Formato de las cifras de Métricas: cambia la unidad de lo que manda el servidor, no lo recalcula. */
import { formatInTimeZone } from 'date-fns-tz';
import type { ReactNode } from 'react';
import { createElement, Fragment } from 'react';
import { hasLabel, labelInline } from '@/texts/labels';
import { text } from '@/texts';

const LIST = new Intl.ListFormat('es', { type: 'conjunction' });
const formats = new Map<number, Intl.NumberFormat>();

export function decimal(value: number, digits = 1): string {
  let format = formats.get(digits);
  if (format === undefined) {
    format = new Intl.NumberFormat('es-CO', { maximumFractionDigits: digits });
    formats.set(digits, format);
  }
  return format.format(value);
}

/*
 * Las duraciones no se formatean aquí: salen del único formateador de la consola,
 * `@/texts/duration` (R-EXP-12, A-154), para que la misma cifra se lea igual en todas las pantallas.
 */

/** «2,8 %», «0,19 %». Con tiempo visto nunca dice 0 %, y sin marcha no hay porcentaje. */
export function percent(ratio: number | null): string {
  if (ratio === null) return text('scr13_day.no_ratio');
  const value = ratio * 100;
  if (value > 0 && value < 0.01) return text('scr13_day.tiny_ratio');
  return `${decimal(value, value < 1 ? 2 : 1)}\u00a0%`;
}

/** La parte con dato, hacia abajo: con un solo minuto sin recibir no se dice 100 %. */
export function share(part: number, whole: number): string {
  if (whole === 0) return text('scr13_day.no_ratio');
  return `${String(Math.floor((part / whole) * 100))}\u00a0%`;
}

/** Rellena `{marcas}` del texto `key`. */
export function fill(key: string, values: Readonly<Record<string, string | number>> = {}): string {
  return Object.entries(values).reduce(
    (result, [name, value]) =>
      result.replaceAll(`{${name}}`, typeof value === 'number' ? decimal(value, 0) : value),
    text(key),
  );
}

/** Como `fill`, y lo que va entre corchetes sale en negrita. */
export function rich(
  key: string,
  values: Readonly<Record<string, string | number>> = {},
): ReactNode {
  return createElement(
    Fragment,
    null,
    ...fill(key, values)
      .split(/\[([^\]]*)\]/)
      .map((part, index) => (index % 2 === 1 ? createElement('b', { key: index }, part) : part)),
  );
}

/** El texto en singular (`<key>_one`) o en plural (`<key>_other`), con `{count}`. */
export function counted(
  key: string,
  count: number,
  values: Readonly<Record<string, string | number>> = {},
): string {
  return fill(`${key}_${count === 1 ? 'one' : 'other'}`, { count, ...values });
}

export function conjunction(items: readonly string[]): string {
  return LIST.format(items);
}

/** La hora local de un minuto del día (`offset` minutos después de `start`). */
export function clockAt(start: string, offset: number, timeZone: string): string {
  return formatInTimeZone(Date.parse(start) + offset * 60_000, timeZone, 'HH:mm');
}

/** El borde de un tramo: el final del día se lee «24:00». */
export function edgeAt(start: string, offset: number, length: number, timeZone: string): string {
  return offset >= length ? '24:00' : clockAt(start, offset, timeZone);
}

const WEEKDAY = new Intl.DateTimeFormat('es-CO', { weekday: 'long', timeZone: 'UTC' });
const noon = (day: string) => Date.parse(`${day}T12:00:00Z`);

/** «sábado». */
export function weekday(day: string): string {
  return WEEKDAY.format(noon(day));
}

export { longDay } from '@/pages/shared/longDay';

/** La unidad con su nombre del catálogo de etiquetas; si no lo tiene, tal cual. */
export function unitName(unit: string | null): string {
  if (unit === null) return '';
  return hasLabel('process_unit', unit) ? labelInline('process_unit', unit) : unit;
}
