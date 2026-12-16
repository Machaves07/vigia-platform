/**
 * «Expediente para una auditoría» (entrega 7, 7C): las fechas que se piden, cómo se nombra cada uno ya
 * preparado y qué se puede decir de la integridad. Sin hora del sistema: el instante lo da la pantalla.
 */
import { formatInTimeZone, fromZonedTime } from 'date-fns-tz';

import { fill, longDay } from '@/pages/scr13/metrics/format';
import { validTimeZone } from '@/pages/shared/timeZone';
import type { IntegrityResult, OwnExport, Plant } from '@/ports/scr14Exports';
import { text } from '@/texts';

const HOUR = 3_600_000;
const DAY = 24 * HOUR;

export type Range = 'month' | 'quarter' | 'custom';

export function zoneOf(plant: Plant | undefined): string {
  const zone = plant?.timezone;
  return validTimeZone(zone) ? zone : 'UTC';
}
export const dayAt = (at: number, timeZone: string) => formatInTimeZone(at, timeZone, 'yyyy-MM-dd');
const startOf = (day: string, timeZone: string) =>
  fromZonedTime(`${day}T00:00:00`, timeZone).getTime();
const nextDay = (day: string) =>
  new Date(Date.parse(`${day}T12:00:00Z`) + DAY).toISOString().slice(0, 10);

/** El mismo día de hace tres meses; si ese mes no lo tiene, el último suyo. */
function threeMonthsBefore(day: string): string {
  const [year = 0, month = 1, date = 1] = day.split('-').map(Number);
  const last = new Date(Date.UTC(year, month - 3, 0)).getUTCDate();
  return new Date(Date.UTC(year, month - 4, Math.min(date, last))).toISOString().slice(0, 10);
}

/**
 * El periodo que se pide, en la hora de la planta, o `null` si las fechas no valen. Nunca pasa de
 * ahora: de lo que todavía no ha pasado no hay nada que entregar.
 */
export function periodOf(
  range: Range,
  custom: { readonly from: string; readonly to: string },
  now: number,
  timeZone: string,
): { readonly from: string; readonly to: string } | null {
  const today = dayAt(now, timeZone);
  const first =
    range === 'month'
      ? `${today.slice(0, 8)}01`
      : range === 'quarter'
        ? threeMonthsBefore(today)
        : custom.from;
  const last = range === 'custom' ? custom.to : today;
  if (first === '' || last === '' || first > last || last > today) return null;
  const from = startOf(first, timeZone);
  const to = Math.min(startOf(nextDay(last), timeZone), now);
  return to > from ? { from: new Date(from).toISOString(), to: new Date(to).toISOString() } : null;
}

/** «12 de diciembre», y el año solo si no es este. */
function dayName(day: string, today: string): string {
  const name = longDay(day).split(' ').slice(1).join(' ');
  return day.slice(0, 4) === today.slice(0, 4) ? name : `${name} de ${day.slice(0, 4)}`;
}

/** «Del 11 al 12 de diciembre», «Del 15 de noviembre al 1 de diciembre», «El 11 de diciembre». */
export function periodName(period: OwnExport['period'], timeZone: string, today: string): string {
  const first = dayAt(Date.parse(period.from), timeZone);
  // El final es exclusivo: la medianoche que sigue al último día.
  const last = dayAt(Date.parse(period.to) - 1, timeZone);
  if (first === last) return fill('scr14_dossier.on', { day: dayName(first, today) });
  const from =
    first.slice(0, 7) === last.slice(0, 7)
      ? String(Number(first.slice(8)))
      : dayName(first, first.slice(0, 4) === last.slice(0, 4) ? last : today);
  return fill('scr14_dossier.from_to', { from, to: dayName(last, today) });
}

/** «12 de diciembre, 11:49». */
export function momentName(instant: string, timeZone: string, today: string): string {
  const at = Date.parse(instant);
  const day = dayAt(at, timeZone);
  const name = day === today ? text('scr14_dossier.today') : dayName(day, today);
  return `${name}, ${formatInTimeZone(at, timeZone, 'HH:mm')}`;
}

export type Shown = 'ready' | 'working' | 'late' | 'failed' | 'expired';

/** Lo que se dice de una solicitud. Una que lleva más de un día no se promete: se dice. */
export function shownState(item: OwnExport, now: number): Shown {
  switch (item.export_state) {
    case 'ready':
    case 'failed':
    case 'expired':
      return item.export_state;
    default:
      return now - Date.parse(item.requested_at) > DAY ? 'late' : 'working';
  }
}

/** La comprobación es diaria: a las 36 horas falta una entera. */
const MAX_AGE = 36 * HOUR;

export type Integrity =
  | { readonly kind: 'intact' | 'old'; readonly at: string }
  | { readonly kind: 'broken'; readonly at: string | null }
  | { readonly kind: 'unknown' };

/**
 * Qué se puede decir de la integridad: lo peor de todas las cadenas. «Intacto» solo si están la de
 * auditoría y las de las plantas a la vista, ninguna rota y ninguna sin comprobar desde hace más de un día y medio; la
 * hora es la de la que lleva más tiempo sin comprobarse.
 */
export function integrityOf(
  results: readonly IntegrityResult[],
  plants: readonly Plant[],
  now: number,
): Integrity {
  const broken = results.find(({ result }) => result === 'broken');
  if (broken !== undefined) return { kind: 'broken', at: broken.verified_at };
  const checked =
    results.some(({ chain }) => chain.kind === 'audit') &&
    plants.every((plant) =>
      results.some(({ chain }) => chain.kind === 'ledger' && chain.plant_id === plant.plant_id),
    );
  const times = results.map(({ verified_at: at }) => (at === null ? NaN : Date.parse(at)));
  if (
    results.length === 0 ||
    !checked ||
    results.some(({ result }) => result !== 'intact') ||
    times.some((at) => !Number.isFinite(at))
  )
    return { kind: 'unknown' };
  const oldest = Math.min(...times);
  return {
    kind: now - oldest > MAX_AGE ? 'old' : 'intact',
    at: new Date(oldest).toISOString(),
  };
}

/** «43 MB», «menos de 1 MB». */
export function sizeName(bytes: number): string {
  const size = Math.round(bytes / 1_000_000);
  return size < 1 ? text('scr14_dossier.small') : fill('scr14_dossier.size', { size });
}
