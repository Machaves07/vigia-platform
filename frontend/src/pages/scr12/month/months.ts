/**
 * Qué meses se ofrecen en la reunión del mes (R-16) y qué cifras trae cada uno. Solo suma enteros
 * que ya dio el servidor, zona por zona: ninguna proporción se calcula aquí.
 */
import type { MeasuredSummary, MeasuredSummaryZone, PendingWork } from '@/pages/shared/useMonth';
import { isBlind, type ZoneStanding } from '@/pages/shared/zoneStanding';
import type { SealedMonth } from '@/ports/scr12Monthly';

/** En curso, terminado sin su informe, o con el informe sellado. */
type MonthKind = 'current' | 'ended' | 'sealed';

export interface Month {
  readonly period: string;
  readonly kind: MonthKind;
}

/** El mes `step` meses después (o antes, si es negativo) de `period`. */
export function shiftMonth(period: string, step: number): string {
  const month = Number(period.slice(0, 4)) * 12 + Number(period.slice(5, 7)) - 1 + step;
  return `${String(Math.floor(month / 12))}-${String((month % 12) + 1).padStart(2, '0')}`;
}

/**
 * Las zonas de la reunión: las que están en uso y las aprobadas de las que no llegan datos, que no
 * se callan. `null` si no se sabe: entonces van todas.
 */
export function meetingZones<T extends { readonly zone_id: string }>(
  zones: readonly T[],
  standings: readonly ZoneStanding[] | null,
): readonly T[] {
  if (standings === null) return zones;
  const byZone = new Map(standings.map((each) => [each.zone_id, each]));
  return zones.filter(({ zone_id: id }) => {
    const found = byZone.get(id);
    return found === undefined || found.in_use || isBlind(found);
  });
}

/**
 * Los meses con datos, del más nuevo al más antiguo: el mes en curso, el que acaba de terminar si
 * tiene datos y aún no tiene informe, y los sellados. Ninguno más.
 */
export function monthsOf(
  current: string,
  sealed: readonly SealedMonth[],
  endedHasData: boolean,
): readonly Month[] {
  const periods = new Set(sealed.map(({ period }) => period));
  const ended = shiftMonth(current, -1);
  const months: Month[] = [{ period: current, kind: 'current' }];
  if (endedHasData && !periods.has(ended)) months.push({ period: ended, kind: 'ended' });
  for (const period of [...periods].sort().reverse())
    if (period !== current) months.push({ period, kind: 'sealed' });
  return months;
}

/** El mes de la dirección (`?m=`), si es uno de los que se ofrecen; si no, el primero. */
export function monthAt(value: string | null, months: readonly Month[]): Month | undefined {
  return months.find(({ period }) => period === value) ?? months[0];
}

function sum<T>(rows: readonly T[], of: (row: T) => number): number {
  return rows.reduce((total, row) => total + of(row), 0);
}

/** Las zonas de la reunión en el resumen del mes: es la misma lectura que «Mes». */
export function measuredOf(
  data: MeasuredSummary,
  zoneIds: readonly string[],
): readonly MeasuredSummaryZone[] {
  return zoneIds.flatMap((id) => data.zones.filter((zone) => zone.zone_id === id));
}

export interface Waiting {
  readonly without_action: number;
  readonly to_review: number;
  readonly doubtful: number;
  readonly overdue: number;
  /** Confirmados sin acción en zonas que no entran: van aparte, pero en lo primero. */
  readonly without_action_elsewhere: number;
  /** Lo demás que espera algo en esas zonas. */
  readonly elsewhere: number;
  /** Alguna planta no se pudo contar: todo es un mínimo, y un cero no se sabe. */
  readonly partial: boolean;
}

/** Lo que espera algo en esas zonas: son los recuentos de «Pendientes», repartidos por zona. */
export function waitingIn(work: PendingWork, zoneIds: readonly string[]): Waiting {
  const zones = work.zones.filter((zone) => zoneIds.includes(zone.zone_id));
  const here = sum(
    zones,
    (zone) =>
      zone.to_review + zone.doubtful + zone.without_action + zone.in_progress + zone.overdue,
  );
  const without_action = sum(zones, (zone) => zone.without_action);
  const outside = work.without_action - without_action;
  return {
    without_action,
    without_action_elsewhere: outside,
    to_review: sum(zones, (zone) => zone.to_review),
    doubtful: sum(zones, (zone) => zone.doubtful),
    overdue: sum(zones, (zone) => zone.overdue),
    elsewhere: work.total - here - outside,
    partial: work.partitions.length > 0,
  };
}

export const confirmedIn = (zones: readonly MeasuredSummaryZone[]) =>
  sum(zones, ({ counts }) => counts.confirmed);

export const controlledIn = (zones: readonly MeasuredSummaryZone[]) =>
  sum(zones, ({ counts }) => counts.controlled);

type Summary = SealedMonth['findings_summary'];
/** Las que todo informe trae; las del cierre del mes faltan en los de antes (A-143). */
type Count = {
  [Key in keyof Summary]-?: Summary[Key] extends number ? Key : never;
}[keyof Summary];

/** Una cifra sellada, sumada entre los informes de ese mes. */
export function sealedTotal(rows: readonly SealedMonth[], key: Count): number {
  return sum(rows, (row) => row.findings_summary[key]);
}
