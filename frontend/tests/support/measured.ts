/**
 * Días sintéticos de `GET /accreditation/measured-exposure` (A-139). Cada observación mide en el
 * minuto en que empieza; los totales se suman aquí, a mano, para no usar ningún cálculo de la
 * aplicación. Sin datos de personas ni de plantas reales.
 */
import type {
  Measured,
  MeasuredCounts,
  MeasuredDay,
  MeasuredTotals,
  MeasuredZone,
  MinuteState,
} from '@/ports/scr13Measured';

export const MEASURED_DAY = '2026-03-10';
/** Las 00:00 de ese día en Bogotá. */
const MEASURED_START = '2026-03-10T05:00:00.000Z';
export const NOTICE = 'Texto fijo sintético de uso de la exposición medida.';
const STANDARD = '0190a1b2-0000-7000-8000-0000000000c1';

export interface Seen {
  /** Minuto del día en que empieza. */
  readonly at: number;
  readonly state: MinuteState;
  /** Segundos medidos. */
  readonly seconds: number;
  readonly closed?: boolean;
  /** `null`: la sesión no puede leer hallazgos. */
  readonly id?: string | null;
}

/** El identificador sintético de la observación número `index`. */
export function findingId(index: number): string {
  return `0190a1b2-2222-7000-8000-${String(index).padStart(12, '0')}`;
}

const BANDS = [
  [0, 360],
  [360, 840],
  [840, 1320],
  [1320, 1440],
] as const;

export interface DayOptions {
  readonly day?: string;
  readonly seen?: readonly Seen[];
  readonly gaps?: readonly (readonly [number, number])[];
  readonly elapsed?: number;
  /** Desde qué minuto está activa la zona; `null`, nunca. */
  readonly activeFrom?: number | null;
  readonly runningMs?: number;
  readonly signals?: MeasuredDay['signals'];
  readonly stops?: MeasuredDay['stops'];
}

function countsOf(seen: readonly Seen[]): MeasuredCounts {
  const of = (state: MinuteState) => seen.filter((each) => each.state === state).length;
  const reviewed = of('confirmed') + of('false_alarm') + of('authorized');
  return {
    registered: reviewed + of('pending'),
    reviewed,
    confirmed: of('confirmed'),
    pending: of('pending'),
    false_alarm: of('false_alarm'),
    authorized: of('authorized'),
    controlled: of('controlled'),
  };
}

function totalsOf(
  seen: readonly Seen[],
  minutes: { readonly expected: number; readonly received: number },
  runningMs: number,
): MeasuredTotals {
  const of = (state: MinuteState) =>
    seen.filter((each) => each.state === state).reduce((sum, each) => sum + each.seconds * 1000, 0);
  const exposure = of('confirmed') + of('pending') + of('controlled') + of('unobserved');
  return {
    minutes_expected: minutes.expected,
    minutes_received: minutes.received,
    running_ms: runningMs,
    measured_ms: exposure + of('false_alarm') + of('authorized'),
    seen_running_ms: exposure + of('false_alarm') + of('authorized'),
    exposure_ms: exposure,
    exposure_ratio: runningMs === 0 ? null : exposure / runningMs,
    confirmed_ms: of('confirmed'),
    pending_ms: of('pending'),
    controlled_ms: of('controlled'),
    unobserved_ms: of('unobserved'),
    false_alarm_ms: of('false_alarm'),
    authorized_ms: of('authorized'),
    stopped_presence_ms: 0,
  };
}

const excluded = (state: MinuteState) => state === 'false_alarm' || state === 'authorized';

export function measuredDay(options: DayOptions = {}): MeasuredDay {
  const seen = [...(options.seen ?? [])].sort((a, b) => a.at - b.at);
  const gaps = options.gaps ?? [];
  const elapsed = options.elapsed ?? 1440;
  const lost = gaps.reduce((sum, [from, to]) => sum + to - from, 0);
  const runningMs = options.runningMs ?? (elapsed - lost) * 60_000;
  const start = Date.parse(MEASURED_START);
  const recorded = seen.filter((each) => each.state !== 'unobserved');
  const link = (each: Seen) => (each.state === 'unobserved' ? null : recorded.indexOf(each));
  const counted = seen.flatMap((each, index) => (excluded(each.state) ? [] : [{ each, index }]));
  const longest = counted.reduce<(typeof counted)[number] | null>(
    (best, next) => (best === null || next.each.seconds > best.each.seconds ? next : best),
    null,
  );
  const active = options.activeFrom === undefined ? 0 : options.activeFrom;
  return {
    day: options.day ?? MEASURED_DAY,
    start: MEASURED_START,
    minutes: 1440,
    elapsed_minutes: elapsed,
    totals: totalsOf(seen, { expected: elapsed, received: elapsed - lost }, runningMs),
    counts: countsOf(recorded),
    active: active === null ? [] : [{ from: active, to: 1440 }],
    hours: Array.from({ length: Math.ceil(elapsed / 60) }, (_, hour) => ({
      hour,
      minutes_expected: 60,
      minutes_received: gaps.some(([from, to]) => from <= hour * 60 && to >= (hour + 1) * 60)
        ? 0
        : 60,
      running_ms: 3_600_000,
      exposure_ms: 0,
      confirmed_ms: 0,
      pending_ms: 0,
      controlled_ms: 0,
      unobserved_ms: 0,
      false_alarm_ms: 0,
      authorized_ms: 0,
    })),
    bands: BANDS.map(([from, to]) => ({
      from,
      to,
      exposure_ms: counted
        .filter(({ each }) => each.at >= from && each.at < to)
        .reduce((sum, { each }) => sum + each.seconds * 1000, 0),
    })),
    gaps: gaps.map(([from, to]) => ({ from, to })),
    running: runningMs === 0 ? [] : [{ from: 0, to: elapsed }],
    stops: options.stops ?? [],
    presence: seen.map((each) => ({
      at: each.at,
      measured_ms: each.seconds * 1000,
      entries: 1,
      state: each.state,
      observation: link(each),
    })),
    moments: seen.map((each) => ({
      from: each.at,
      to: each.at + 1,
      measured_ms: each.seconds * 1000,
      entries: 1,
      state: each.state,
      observation: link(each),
    })),
    exposure_moments: counted.length,
    longest_moment: longest?.index ?? null,
    speed: { start: 0, step_minutes: 5, values: [100, 101, null, 99], running_mean: 100 },
    signals: options.signals ?? [],
    observations: recorded.map((each, index) => ({
      finding_state_id: each.id === undefined ? findingId(index) : each.id,
      at: each.at,
      started_at: new Date(start + each.at * 60_000).toISOString(),
      ended_at: new Date(start + (each.at + 1) * 60_000).toISOString(),
      condition_ms: each.seconds * 900,
      exposure_ms: each.seconds * 1000,
      state: each.state,
      lifecycle_state: each.closed === true ? 'closed' : 'received',
      closed: each.closed === true,
      standard_id: STANDARD,
      standard_version: 1,
    })),
  };
}

export function measuredZone(
  zoneId: string,
  day: MeasuredDay,
  overrides: Partial<MeasuredZone> = {},
): MeasuredZone {
  return {
    zone_id: zoneId,
    plant_id: '0190a1b2-0000-7000-8000-000000000003',
    node_id: null,
    timezone: 'America/Bogota',
    single_occupancy: false,
    aggregation_minutes: 1,
    standard_es: 'Nadie debe estar dentro con la máquina en marcha (sintético).',
    machine: {
      threshold: 50,
      unit: 'm_per_min',
      speed: { code: 'VEL', unit: 'm_per_min', maximum: 200 },
    },
    signals: [],
    totals: day.totals,
    counts: day.counts,
    days: [day],
    ...overrides,
  };
}

/** La respuesta con `zones`, agrupadas por su nodo como hace el servidor. */
export function measured(zones: readonly MeasuredZone[]): Measured {
  const day = zones[0]?.days[0]?.day ?? MEASURED_DAY;
  // Las zonas sin nodo, un grupo por planta.
  const groups = new Map(
    zones.map((zone) => [`${zone.plant_id}:${zone.node_id ?? ''}`, zone] as const),
  );
  return {
    from: day,
    to: day,
    usage_notice_es: NOTICE,
    nodes: [...groups.values()].map(({ node_id: nodeId, plant_id: plantId }) => {
      const own = zones.filter((zone) => zone.node_id === nodeId && zone.plant_id === plantId);
      const add = (key: Exclude<keyof MeasuredTotals, 'exposure_ratio'>) =>
        own.reduce((sum, zone) => sum + zone.totals[key], 0);
      const count = (key: keyof MeasuredCounts) =>
        own.reduce((sum, zone) => sum + zone.counts[key], 0);
      const running = Math.max(...own.map((zone) => zone.totals.running_ms));
      const exposure = add('exposure_ms');
      const heard = own.filter((zone) => zone.totals.minutes_received > 0);
      const least = [...(heard.length === 0 ? own : heard)].sort(
        (a, b) => a.totals.minutes_received - b.totals.minutes_received,
      )[0];
      const joint = running > 0 && (nodeId !== null || heard.length < 2);
      const top = [...own].sort((a, b) => b.totals.exposure_ms - a.totals.exposure_ms)[0];
      return {
        node_id: nodeId,
        zone_ids: own.map((zone) => zone.zone_id),
        totals: {
          minutes_expected: least?.totals.minutes_expected ?? 0,
          minutes_received: least?.totals.minutes_received ?? 0,
          running_ms: running,
          measured_ms: add('measured_ms'),
          seen_running_ms: add('measured_ms'),
          exposure_ms: exposure,
          exposure_ratio: joint ? exposure / running : null,
          confirmed_ms: add('confirmed_ms'),
          pending_ms: add('pending_ms'),
          controlled_ms: add('controlled_ms'),
          unobserved_ms: add('unobserved_ms'),
          false_alarm_ms: add('false_alarm_ms'),
          authorized_ms: add('authorized_ms'),
          stopped_presence_ms: add('stopped_presence_ms'),
        },
        counts: {
          registered: count('registered'),
          reviewed: count('reviewed'),
          confirmed: count('confirmed'),
          pending: count('pending'),
          false_alarm: count('false_alarm'),
          authorized: count('authorized'),
          controlled: count('controlled'),
        },
        top_zone_id: exposure === 0 ? null : (top?.zone_id ?? null),
        top_zone_share:
          exposure === 0 || top === undefined ? null : top.totals.exposure_ms / exposure,
      };
    }),
    zones: [...zones],
  };
}
