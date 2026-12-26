/**
 * Resúmenes sintéticos de `GET /accreditation/measured-exposure/summary` (A-139, entrega 3). Los
 * totales se suman aquí, a mano, sin ningún cálculo de la aplicación. Sin datos reales.
 */
import type {
  MeasuredCounts,
  MeasuredNode,
  MeasuredSummary,
  MeasuredSummaryBand,
  MeasuredSummaryDay,
  MeasuredSummaryHour,
  MeasuredSummarySignal,
  MeasuredSummaryZone,
  MeasuredTotals,
} from '@/ports/scr13Measured';

import { NOTICE } from './measured';

const PLANT = '0190a1b2-0000-7000-8000-000000000003';

export interface SummaryDayOptions {
  /** Segundos de exposición (por revisar si hay alguna por revisar; si no, confirmados). */
  readonly seconds?: number;
  /** Horas en marcha con dato. */
  readonly hours?: number;
  readonly received?: number;
  readonly expected?: number;
  readonly pending?: number;
  readonly confirmed?: number;
  readonly elapsed?: number;
}

const ZERO_COUNTS: MeasuredCounts = {
  registered: 0,
  reviewed: 0,
  confirmed: 0,
  pending: 0,
  false_alarm: 0,
  authorized: 0,
  controlled: 0,
};

function totals(exposure: number, running: number, received: number, expected: number) {
  return {
    minutes_expected: expected,
    minutes_received: received,
    running_ms: running,
    measured_ms: exposure,
    seen_running_ms: exposure,
    exposure_ms: exposure,
    exposure_ratio: running === 0 ? null : exposure / running,
    confirmed_ms: 0,
    pending_ms: 0,
    controlled_ms: 0,
    unobserved_ms: exposure,
    false_alarm_ms: 0,
    authorized_ms: 0,
    stopped_presence_ms: 0,
  } satisfies MeasuredTotals;
}

/** Un día con dato (por omisión, completo y 20 h en marcha) o sin él (`received: 0`). */
export function summaryDay(day: string, options: SummaryDayOptions = {}): MeasuredSummaryDay {
  const received = options.received ?? 1_440;
  const running = received === 0 ? 0 : (options.hours ?? 20) * 3_600_000;
  const pending = options.pending ?? 0;
  const confirmed = options.confirmed ?? 0;
  return {
    day,
    minutes: 1_440,
    elapsed_minutes: options.elapsed ?? 1_440,
    totals: totals((options.seconds ?? 0) * 1000, running, received, options.expected ?? 1_440),
    counts: {
      ...ZERO_COUNTS,
      registered: pending + confirmed,
      reviewed: confirmed,
      pending,
      confirmed,
    },
  };
}

/** Un día que aún no empieza. */
export function futureDay(day: string): MeasuredSummaryDay {
  return summaryDay(day, { received: 0, expected: 0, elapsed: 0 });
}

const sum = (
  days: readonly MeasuredSummaryDay[],
  key: Exclude<keyof MeasuredTotals, 'exposure_ratio'>,
) => days.reduce((total, day) => total + day.totals[key], 0);

export function band(
  from: string,
  to: string,
  seconds: number,
  hours: number,
  counts: Partial<MeasuredCounts> = {},
): MeasuredSummaryBand {
  const exposure = seconds * 1000;
  const running = hours * 3_600_000;
  return {
    from,
    to,
    minutes_received: hours * 60,
    running_ms: running,
    exposure_ms: exposure,
    exposure_ratio: running === 0 ? null : exposure / running,
    confirmed_ms: 0,
    pending_ms: 0,
    controlled_ms: 0,
    unobserved_ms: exposure,
    false_alarm_ms: 0,
    authorized_ms: 0,
    counts: { ...ZERO_COUNTS, ...counts },
  };
}

export function hour(at: number, seconds: number, hours = 5): MeasuredSummaryHour {
  return {
    hour: at,
    minutes_received: hours * 60,
    running_ms: hours * 3_600_000,
    exposure_ms: seconds * 1000,
    exposure_ratio: seconds / (hours * 3_600),
  };
}

export interface ZoneOptions {
  readonly bands?: readonly MeasuredSummaryBand[] | null;
  readonly hours?: readonly MeasuredSummaryHour[] | null;
  readonly signals?: readonly MeasuredSummarySignal[] | null;
  readonly single?: boolean;
  readonly node?: string | null;
}

export function summaryZone(
  zoneId: string,
  days: readonly MeasuredSummaryDay[],
  options: ZoneOptions = {},
): MeasuredSummaryZone {
  const exposure = sum(days, 'exposure_ms');
  const running = sum(days, 'running_ms');
  const counts = days.reduce<MeasuredCounts>(
    (total, day) => ({
      registered: total.registered + day.counts.registered,
      reviewed: total.reviewed + day.counts.reviewed,
      confirmed: total.confirmed + day.counts.confirmed,
      pending: total.pending + day.counts.pending,
      false_alarm: 0,
      authorized: 0,
      controlled: 0,
    }),
    ZERO_COUNTS,
  );
  return {
    zone_id: zoneId,
    plant_id: PLANT,
    node_id: options.node ?? null,
    timezone: 'America/Bogota',
    single_occupancy: options.single === true,
    aggregation_minutes: options.single === true ? 60 : 1,
    standard_es: 'Nadie debe estar dentro con la máquina en marcha (sintético).',
    totals: totals(exposure, running, sum(days, 'minutes_received'), sum(days, 'minutes_expected')),
    counts,
    days_expected: days.filter((day) => day.totals.minutes_expected > 0).length,
    days_with_data: days.filter((day) => day.totals.minutes_received > 0).length,
    days: [...days],
    hours: options.hours === undefined ? [] : options.hours === null ? null : [...options.hours],
    bands: options.bands === undefined ? [] : options.bands === null ? null : [...options.bands],
    signals:
      options.signals === undefined ? [] : options.signals === null ? null : [...options.signals],
  };
}

/** Un nodo con sus zonas: «hasta», con el mayor tiempo en marcha. */
export function summaryNode(
  node: string | null,
  zones: readonly MeasuredSummaryZone[],
): MeasuredNode {
  const exposure = zones.reduce((total, zone) => total + zone.totals.exposure_ms, 0);
  const running = Math.max(0, ...zones.map((zone) => zone.totals.running_ms));
  const pending = zones.reduce((total, zone) => total + zone.counts.pending, 0);
  return {
    node_id: node,
    zone_ids: zones.map((zone) => zone.zone_id),
    totals: totals(exposure, running, 0, 0),
    counts: { ...ZERO_COUNTS, pending, registered: pending },
    top_zone_id: null,
    top_zone_share: null,
  };
}

export function summary(
  from: string,
  to: string,
  zones: readonly MeasuredSummaryZone[],
  nodes: readonly MeasuredNode[] = [summaryNode(null, zones)],
): MeasuredSummary {
  return { from, to, usage_notice_es: NOTICE, nodes: [...nodes], zones: [...zones] };
}

/** Los días `aaaa-mm-dd` de `from` a `to`. */
export function datesBetween(from: string, to: string): readonly string[] {
  const days: string[] = [];
  for (
    let at = Date.parse(`${from}T00:00:00Z`);
    at <= Date.parse(`${to}T00:00:00Z`);
    at += 86_400_000
  )
    days.push(new Date(at).toISOString().slice(0, 10));
  return days;
}

/** Un resumen sin nada que decir: cada día del periodo, pasado sin dato o aún por llegar. */
export function emptySummary(
  from: string,
  to: string,
  zoneIds: readonly string[],
  today: string,
): MeasuredSummary {
  return summary(
    from,
    to,
    zoneIds.map((zoneId) =>
      summaryZone(
        zoneId,
        datesBetween(from, to).map((day) =>
          day > today ? futureDay(day) : summaryDay(day, { received: 0 }),
        ),
      ),
    ),
  );
}
