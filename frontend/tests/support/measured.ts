/**
 * Días sintéticos de `GET /accreditation/measured-exposure` (A-139; A-154, E5). Cada observación mide
 * en el minuto en que empieza; los totales se suman aquí, a mano, para no usar ningún cálculo de la
 * aplicación. Sin datos de personas ni de plantas reales.
 *
 * La exposición (`in_zone`, E5) se arma como la da el servidor: suma lo confirmado y lo por revisar,
 * el riesgo controlado va aparte, y la cifra de cada observación es su tiempo en zona (`inZone`, por
 * omisión los mismos segundos que lo visto en marcha). Una zona unipersonal (`single`) no trae horas,
 * franjas ni cifras por observación: solo ventanas.
 */
import type {
  Measured,
  MeasuredCounts,
  MeasuredDay,
  MeasuredInZone,
  MeasuredInZoneDay,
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
  /** Segundos medidos (lo visto con la máquina en marcha). */
  readonly seconds: number;
  /** Segundos de su tiempo en zona; por omisión, `seconds`. */
  readonly inZone?: number;
  /** Su tiempo en zona en ms exactos, si se da (manda sobre `inZone`). */
  readonly inZoneMs?: number;
  /** Cómo cuenta en la exposición (E4); por omisión, según su estado. */
  readonly countedStatus?: NonNullable<MeasuredDay['observations'][number]['counted_status']>;
  readonly sharedMs?: number;
  readonly uncoveredMs?: number;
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
  /** Zona unipersonal: ventanas de `window` minutos, sin horas, franjas ni cifra por observación. */
  readonly single?: boolean;
  readonly window?: number;
  /** Lo que cambia de la exposición del día; `null`, la respuesta no la trae. */
  readonly inZone?: Partial<MeasuredInZoneDay> | null;
}

const COUNTED: ReadonlySet<MinuteState> = new Set(['confirmed', 'pending']);
const inZoneMs = (each: Seen) => each.inZoneMs ?? (each.inZone ?? each.seconds) * 1000;

function statusOf(state: MinuteState) {
  if (state === 'controlled') return 'controlled' as const;
  return COUNTED.has(state) ? ('counts' as const) : ('not_counted_state' as const);
}

/** Las cuatro cifras de lo que cae en `[from, to)`. */
function partOf(seen: readonly Seen[], from: number, to: number) {
  const of = (state: MinuteState) =>
    seen
      .filter((each) => each.state === state && each.at >= from && each.at < to)
      .reduce((sum, each) => sum + inZoneMs(each), 0);
  const confirmed = of('confirmed');
  const pending = of('pending');
  return {
    confirmed_ms: confirmed,
    pending_ms: pending,
    controlled_ms: of('controlled'),
    counted_ms: confirmed + pending,
  };
}

/** La exposición del día como la da el servidor (E5), sumada a mano. */
function inZoneOf(
  seen: readonly Seen[],
  observable: number,
  elapsed: number,
  options: DayOptions,
): MeasuredInZoneDay {
  const whole = partOf(seen, 0, 1440);
  const single = options.single === true;
  const window = options.window ?? 60;
  const hours = single
    ? []
    : Array.from({ length: 24 }, (_, hour) => ({
        hour,
        ...partOf(seen, hour * 60, hour * 60 + 60),
      })).filter((hour) => hour.confirmed_ms + hour.pending_ms + hour.controlled_ms > 0);
  const windows = single
    ? Array.from({ length: Math.ceil(1440 / window) }, (_, index) => ({
        from: index * window,
        to: index * window + window,
        ...partOf(seen, index * window, index * window + window),
      })).filter((span) => span.confirmed_ms + span.pending_ms + span.controlled_ms > 0)
    : [];
  return {
    status: 'computed',
    in_progress: elapsed < 1440,
    ...whole,
    observable_ms: observable,
    ratio: single || observable === 0 ? null : whole.counted_ms / observable,
    trial_ms: null,
    hours,
    bands: single ? [] : BANDS.map(([from, to]) => ({ from, to, ...partOf(seen, from, to) })),
    windows,
    ...options.inZone,
  };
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
  const single = options.single === true;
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
    observations: recorded.map((each, index) => {
      const status = each.countedStatus ?? statusOf(each.state);
      const own = inZoneMs(each);
      const shared = each.sharedMs ?? 0;
      const uncovered = each.uncoveredMs ?? 0;
      return {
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
        time_in_zone_ms: single ? null : own,
        time_in_zone_approximate: single ? null : false,
        counted_ms: single ? null : status === 'counts' ? own - shared - uncovered : 0,
        controlled_ms: single ? null : status === 'controlled' ? own : 0,
        counted_status: single ? null : status,
        uncovered_ms: single ? null : uncovered,
        shared_ms: single ? null : shared,
      };
    }),
    in_zone:
      options.inZone === null ? null : inZoneOf(seen, (elapsed - lost) * 60_000, elapsed, options),
  };
}

/** La exposición de un periodo a partir de la de sus días: sin horas, franjas ni ventanas. */
export function periodInZone(
  days: readonly (MeasuredInZone | null | undefined)[],
): MeasuredInZone | null {
  const found = days.filter((each): each is MeasuredInZone => each != null);
  if (found.length === 0) return null;
  const blocked = found.find(
    (each) => each.status === 'not_computable' || each.status === 'unavailable',
  );
  const add = (
    key: 'confirmed_ms' | 'pending_ms' | 'controlled_ms' | 'counted_ms' | 'observable_ms',
  ) => found.reduce((sum, each) => sum + (each[key] ?? 0), 0);
  const trial = found.reduce((sum, each) => sum + (each.trial_ms ?? 0), 0);
  if (blocked !== undefined)
    return {
      status: blocked.status,
      in_progress: found.some((each) => each.in_progress),
      confirmed_ms: null,
      pending_ms: null,
      controlled_ms: null,
      counted_ms: null,
      observable_ms: null,
      ratio: null,
      trial_ms: null,
    };
  const observable = add('observable_ms');
  const single = found.some((each) => each.ratio === null && (each.observable_ms ?? 0) > 0);
  return {
    status: found.some((each) => each.status === 'partial') ? 'partial' : 'computed',
    in_progress: found.some((each) => each.in_progress),
    confirmed_ms: add('confirmed_ms'),
    pending_ms: add('pending_ms'),
    controlled_ms: add('controlled_ms'),
    counted_ms: add('counted_ms'),
    observable_ms: observable,
    ratio: single || observable === 0 ? null : add('counted_ms') / observable,
    trial_ms: trial === 0 ? null : trial,
  };
}

/** Lo de un periodo, sin horas, franjas ni ventanas. */
function periodOf(day: MeasuredInZoneDay | null | undefined): MeasuredInZone | null {
  if (day == null) return null;
  return {
    status: day.status,
    in_progress: day.in_progress,
    confirmed_ms: day.confirmed_ms,
    pending_ms: day.pending_ms,
    controlled_ms: day.controlled_ms,
    counted_ms: day.counted_ms,
    observable_ms: day.observable_ms,
    ratio: day.ratio,
    trial_ms: day.trial_ms ?? null,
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
    in_zone: periodOf(day.in_zone),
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
      // La exposición del nodo es la suma de sus zonas y su porcentaje se lee «hasta» (E5).
      const summed = periodInZone(own.map((zone) => zone.in_zone));
      const most = Math.max(0, ...own.map((zone) => zone.in_zone?.observable_ms ?? 0));
      const inZone =
        summed === null
          ? null
          : {
              ...summed,
              observable_ms: summed.counted_ms === null ? null : most,
              ratio:
                summed.counted_ms === null || most === 0 || !(nodeId !== null || own.length < 2)
                  ? null
                  : Math.min(1, summed.counted_ms / most),
            };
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
        in_zone: inZone,
      };
    }),
    zones: [...zones],
  };
}
