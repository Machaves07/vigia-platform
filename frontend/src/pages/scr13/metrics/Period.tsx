/**
 * La Semana y el Mes de Métricas (A-139, entrega 3; prototipo v6): de una zona o de todas, con la
 * lectura resumida (`GET /accreditation/measured-exposure/summary`). El servidor suma y reparte;
 * aquí solo se muestra.
 *
 * - La exposición es el tiempo en zona de la serie única (`in_zone`, A-154, E6): lo que suma, por
 *   estado, con el riesgo controlado aparte; su porcentaje es sobre lo observable. Lo visto con la
 *   máquina en marcha (A-139) va como dato secundario.
 * - «Cada día»: la exposición de cada día, con la misma escala para todas las zonas. Los días sin
 *   dato, sin señal dura («No calculable», nunca 0), del ensayo y los que aún no transcurren van
 *   aparte, con su trama y su texto. Tocar un día lo abre.
 * - «Por franja horaria»: las horas de los turnos de la planta, nunca su nombre.
 * - De las señales, solo «no cambió» o «se abrió con la máquina en marcha»: nunca un porcentaje.
 * - Cada gráfico tiene su tabla; nada se dice solo con el color.
 * - Si la zona empieza a contar dentro del periodo (A-152), el servidor suma desde ese día y no manda
 *   los anteriores: aquí salen como «Ensayo», nunca como «Sin dato». Lo del ensayo nunca suma; si
 *   el servidor da su cifra (`trial_ms`), se enseña con la marca (`trialText`).
 */
import { Fragment, type ReactNode } from 'react';
import { Link } from 'react-router';

import { RefreshIndicator } from '@/components/RefreshIndicator/RefreshIndicator';
import { ScrollBox } from '@/pages/scr13/shared/ScrollBox';
import { signalName } from '@/pages/scr13/shared/signalName';
import { ScreenState } from '@/pages/shared/ScreenState';
import { TrialNote, trialUntil } from '@/pages/shared/Trial';
import {
  measuredClock,
  readSummary,
  type MeasuredSummary,
  type MeasuredSummaryBand,
  type MeasuredSummaryDay,
  type MeasuredSummaryZone,
} from '@/ports/scr13Measured';
import { metricsFailure } from '@/ports/scr13Metrics';
import { isPortError } from '@/ports/shared';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { text } from '@/texts';

import { Card, Say } from './Day';
import { countsText, Table, Tables } from './Details';
import {
  countedOf,
  inZoneMarks,
  inZoneValue,
  missingHint,
  missingOf,
  ratioValue,
  SeenRunning,
  TrialPart,
  trialText,
} from '@/pages/shared/inZone';
import { label as label_ } from '@/texts/labels';
import { counted, fill, longDay, share } from './format';
import { duration } from '@/texts/duration';
import { InZoneCard, RatioCard } from './InZoneCards';
import { InZoneBreakdown, stateName } from './marks';
import { allPeriodSpeech, zonePeriodSpeech, type ZonePeriod } from './periodPhrases';
import { daysOf, periodThis, periodWhen, type Period } from './periods';
import styles from './metrics.module.css';
import own from './period.module.css';

/** Las horas resaltadas en «A qué horas pasa más». */
const TOP_HOURS = 3;

type Kind = 'measured' | 'not_computable' | 'none' | 'future' | 'trial';

/**
 * Cómo se dibuja un día: con su barra (la exposición de la serie, A-154), sin señal dura («No
 * calculable», nunca 0), sin dato, del ensayo (A-152), o por llegar.
 */
function kindOf(
  day: MeasuredSummaryDay | undefined,
  at: string,
  today: string,
  since: string | null,
): Kind {
  if (since !== null && at < since) return 'trial';
  if (at > today || (day?.elapsed_minutes === 0 && at >= today)) return 'future';
  if (day === undefined || day.totals.minutes_received === 0) return 'none';
  if (countedOf(day.in_zone) !== null) return 'measured';
  return missingOf(day.in_zone) === 'not_computable' ? 'not_computable' : 'none';
}

/** Lo que suma un día con cifras; si no, -1. */
const countedIn = (day: MeasuredSummaryDay | undefined): number =>
  countedOf(day?.in_zone)?.counted ?? -1;

const dayNumber = (day: string) => String(Number(day.slice(8)));
const hourText = (hour: number) => `${String(hour).padStart(2, '0')}:00`;
const bandText = (band: { readonly from: string; readonly to: string }) =>
  `${band.from}–${band.to === '00:00' && band.from !== '00:00' ? '24:00' : band.to}`;

/** La altura de una barra en %, con un mínimo visible si hay algo. */
function height(value: number | null, top: number): string {
  if (value === null || value <= 0 || top <= 0) return '0%';
  return `${String(Math.max(3, (value / top) * 100))}%`;
}

/** ¿Pidió más zonas por días de los que el servidor lee de una vez? */
function tooMany(error: Error): boolean {
  return (
    isPortError(error) &&
    error.failure.kind === 'http' &&
    error.failure.error.code === 'period_too_long'
  );
}

/** Demasiadas zonas para el periodo: se dice y se ofrece abrir una por una. */
function TooMany({
  period,
  zoneId,
  names,
  zonePath,
}: Pick<PeriodProps, 'period' | 'zoneId' | 'names' | 'zonePath'>): ReactNode {
  return (
    <div className={styles.card} role="status" data-part="too_many">
      <p>{fill('scr13_period.too_many', { this: periodThis(period) })}</p>
      {zoneId === null && (
        <>
          <p className={styles.muted}>{text('scr13_period.too_many_zones')}</p>
          <ul className={own.signals}>
            {[...names].map(([id, name]) => (
              <li key={id}>
                <Link to={zonePath(id)}>{name}</Link>
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function failureOf(error: Error): 'error' | 'unavailable' | 'not_available_in_scope' {
  const failure = metricsFailure(error);
  return failure === 'not_computable' ? 'error' : failure;
}

interface Row {
  readonly zoneId: string;
  /** El nombre de la fila, si hay varias zonas. */
  readonly name: string | null;
  readonly days: readonly MeasuredSummaryDay[];
  /** El día desde el que cuenta, si ya llegó. */
  readonly since: string | null;
}

const rowOf = (zone: MeasuredSummaryZone, name: string | null): Row => ({
  zoneId: zone.zone_id,
  name,
  days: zone.days,
  since: zone.counts_from ?? null,
});

const GAPS = {
  future: 'scr13_day.not_yet',
  trial: 'common.trial',
  none: 'scr13_day.no_data',
  not_computable: 'labels.in_zone_status.not_computable',
} as const;

/** Lo que no tiene barra, en tramos seguidos del mismo tipo. */
function Gap({
  kind,
  span,
}: {
  readonly kind: keyof typeof GAPS;
  readonly span: number;
}): ReactNode {
  const label = kind === 'not_computable' ? label_('in_zone_status', kind) : text(GAPS[kind]);
  return (
    <li className={own.gap} data-kind={kind} style={{ gridColumn: `span ${String(span)}` }}>
      <span className={span >= 3 ? undefined : styles.hidden}>{label}</span>
    </li>
  );
}

function DayRow({
  row,
  dates,
  top,
  today,
  dayPath,
}: {
  readonly row: Row;
  readonly dates: readonly string[];
  readonly top: number;
  readonly today: string;
  readonly dayPath: (zoneId: string, day: string) => string;
}): ReactNode {
  const byDay = new Map(row.days.map((day) => [day.day, day]));
  const kinds = dates.map((at) => kindOf(byDay.get(at), at, today, row.since));
  const amounts = dates.map((at, index) =>
    kinds[index] === 'measured' ? countedIn(byDay.get(at)) : -1,
  );
  const highest = Math.max(...amounts);
  const peak = highest > 0 ? amounts.indexOf(highest) : -1;
  const cells: ReactNode[] = [];
  for (let index = 0; index < dates.length;) {
    const kind = kinds[index];
    const at = dates[index] ?? '';
    if (kind !== undefined && kind !== 'measured') {
      let span = 1;
      while (kinds[index + span] === kind) span += 1;
      cells.push(<Gap key={at} kind={kind} span={span} />);
      index += span;
      continue;
    }
    const day = byDay.get(at);
    const amount = countedIn(day);
    const name = longDay(at);
    cells.push(
      <li key={at} className={own.cell}>
        <Link
          className={own.day}
          to={dayPath(row.zoneId, at)}
          data-part="period_day"
          data-day={at}
          data-kind={kind}
          data-top={index === peak ? 'true' : undefined}
          data-counted={amount}
          aria-label={fill('scr13_period.days.open', {
            day: name,
            exposure: inZoneValue(day?.in_zone),
            ratio: ratioValue(day?.in_zone) ?? '—',
          })}
        >
          {index === peak && (
            <span className={own.peak} aria-hidden="true">
              {duration(amount)}
            </span>
          )}
          <span className={own.bar} aria-hidden="true" style={{ height: height(amount, top) }} />
        </Link>
      </li>,
    );
    index += 1;
  }
  const columns = { gridTemplateColumns: `repeat(${String(dates.length)}, minmax(1.25rem, 1fr))` };
  return (
    <div className={own.row} data-zone={row.zoneId}>
      {row.name !== null && <p className={own.rowName}>{row.name}</p>}
      <ol className={own.days} style={columns}>
        {cells}
      </ol>
      <div className={own.axis} style={columns} aria-hidden="true">
        {dates.map((at) => (
          <span key={at}>{dayNumber(at)}</span>
        ))}
      </div>
    </div>
  );
}

function dayCells(
  day: MeasuredSummaryDay | undefined,
  at: string,
  today: string,
  since: string | null,
): string[] {
  const kind = kindOf(day, at, today, since);
  // El ensayo, con su cifra si la hay y la marca: nunca suma (A-152, `trialText`).
  if (kind === 'trial')
    return [trialText(day?.in_zone?.trial_ms) ?? text('common.trial'), '', '', '', ''];
  if (day === undefined || kind === 'future') return [text('scr13_day.not_yet'), '', '', '', ''];
  if (kind === 'none' && day.totals.minutes_received === 0)
    return [text('scr13_day.no_data'), '', '', '', ''];
  const { totals, counts } = day;
  const marks = inZoneMarks(day.in_zone);
  return [
    [inZoneValue(day.in_zone), ...marks].join(' · '),
    ratioValue(day.in_zone) ?? '',
    duration(totals.seen_running_ms),
    share(totals.minutes_received, totals.minutes_expected),
    counts.registered > 0 ? countsText(counts) : text('scr13_period.bands.none'),
  ];
}

function DaysCard({
  period,
  rows,
  today,
  dayPath,
}: {
  readonly period: Period;
  readonly rows: readonly Row[];
  readonly today: string;
  readonly dayPath: (zoneId: string, day: string) => string;
}): ReactNode {
  const dates = daysOf(period);
  const top = Math.max(
    0,
    ...rows.flatMap((row) =>
      row.days.filter((day) => row.since === null || day.day >= row.since).map(countedIn),
    ),
  );
  const head = [
    text('scr13_period.table.day'),
    text('common.in_zone.title'),
    text('scr13_period.table.ratio'),
    text('scr13_period.table.exposure'),
    text('scr13_period.table.minutes'),
    text('scr13_period.table.observations'),
  ];
  return (
    <section className={styles.card} aria-labelledby="scr13-period-days" data-part="period_days">
      <div className={own.head}>
        <div>
          <h2 id="scr13-period-days">{text(`scr13_period.days.${period.view}`)}</h2>
          <p className={styles.muted}>
            {text(rows.length > 1 ? 'scr13_period.days.hint_zones' : 'scr13_period.days.hint')}
          </p>
        </div>
        <ul className={styles.legend}>
          <li>
            <span className={own.swatchTop} aria-hidden="true" />
            {text('scr13_period.days.highest')}
          </li>
          <li>
            <span className={styles.hatch} aria-hidden="true" />
            {text('scr13_day.no_data')}
          </li>
        </ul>
      </div>
      <ScrollBox label={text('scr13_period.days.box')} className={own.scroll}>
        <div className={own.strip}>
          {rows.map((row) => (
            <DayRow
              key={row.zoneId}
              row={row}
              dates={dates}
              top={top}
              today={today}
              dayPath={dayPath}
            />
          ))}
        </div>
      </ScrollBox>
      <Tables>
        {rows.map((row) => {
          const byDay = new Map(row.days.map((day) => [day.day, day]));
          return (
            <Table
              key={row.zoneId}
              caption={
                row.name === null
                  ? text('scr13_period.days.table')
                  : `${text('scr13_period.days.table')} · ${row.name}`
              }
              head={head}
              rows={dates.map((at) => [
                longDay(at),
                ...dayCells(byDay.get(at), at, today, row.since),
              ])}
            />
          );
        })}
      </Tables>
    </section>
  );
}

/**
 * A qué horas pasa más (A-154, E6): la exposición de cada hora de pared, sumada en todos los días
 * (`in_zone_hours`). Una hora sin ningún minuto recibido en el periodo dice «Sin dato».
 */
function HoursCard({ zone }: { readonly zone: MeasuredSummaryZone }): ReactNode {
  const inZone = new Map((zone.in_zone_hours ?? []).map((hour) => [hour.hour, hour]));
  const seen = new Map((zone.hours ?? []).map((hour) => [hour.hour, hour]));
  const heard = (hour: number) => (seen.get(hour)?.minutes_received ?? 0) > 0;
  const amounts = Array.from({ length: 24 }, (_, hour) =>
    heard(hour) ? (inZone.get(hour)?.counted_ms ?? 0) : -1,
  );
  const top = Math.max(0, ...amounts);
  const highest = new Set(
    amounts
      .map((amount, hour) => ({ amount, hour }))
      .filter(({ amount }) => amount > 0)
      .sort((a, b) => b.amount - a.amount)
      .slice(0, TOP_HOURS)
      .map(({ hour }) => hour),
  );
  const columns = { gridTemplateColumns: 'repeat(24, minmax(1.5rem, 1fr))' };
  return (
    <section className={styles.card} aria-labelledby="scr13-period-hours" data-part="period_hours">
      <h2 id="scr13-period-hours">{text('scr13_period.hours.title')}</h2>
      <p className={styles.muted}>{text('scr13_period.hours.hint')}</p>
      <ScrollBox label={text('scr13_period.hours.box')} className={own.scroll}>
        <div className={own.strip}>
          <ol className={own.days} style={columns} aria-hidden="true">
            {amounts.map((amount, index) =>
              amount < 0 ? (
                <li key={index} className={own.gap} data-kind="none" />
              ) : (
                <li
                  key={index}
                  className={own.cell}
                  data-part="period_hour"
                  data-hour={index}
                  data-counted={amount}
                  data-top={highest.has(index) ? 'true' : undefined}
                >
                  {highest.has(index) && <span className={own.peak}>{duration(amount)}</span>}
                  <span className={own.bar} style={{ height: height(amount, top) }} />
                </li>
              ),
            )}
          </ol>
          <div className={own.axis} style={columns} aria-hidden="true">
            {amounts.map((_, hour) => (
              <span key={hour}>{String(hour).padStart(2, '0')}</span>
            ))}
          </div>
        </div>
      </ScrollBox>
      <Tables>
        <Table
          caption={text('scr13_period.hours.table')}
          head={[
            text('scr13_period.table.hour'),
            text('common.in_zone.title'),
            stateName('pending'),
            fill('scr13_day.excluded', { state: stateName('controlled') }),
          ]}
          rows={amounts.map((amount, index) => {
            const hour = inZone.get(index);
            return amount < 0
              ? [hourText(index), text('scr13_day.no_data'), '', '']
              : [
                  hourText(index) +
                    (highest.has(index) ? ` (${text('scr13_period.hours.top')})` : ''),
                  duration(amount),
                  hour !== undefined && hour.pending_ms > 0 ? duration(hour.pending_ms) : '',
                  hour !== undefined && hour.controlled_ms > 0 ? duration(hour.controlled_ms) : '',
                ];
          })}
        />
      </Tables>
    </section>
  );
}

function bandObservations(band: MeasuredSummaryBand): string {
  const { registered, pending } = band.counts;
  if (registered === 0) return text('scr13_period.bands.none');
  if (pending === registered) return fill('scr13_period.bands.pending', { count: pending });
  if (pending === 0) return String(registered);
  return fill('scr13_period.bands.some_pending', { count: registered, pending });
}

function BandsCard({
  entry,
  titled,
}: {
  readonly entry: ZonePeriod;
  readonly titled: boolean;
}): ReactNode {
  const { zone, name } = entry;
  const id = `scr13-bands-${zone.zone_id}`;
  // La exposición de cada franja sale de la serie (`in_zone_bands`); las observaciones, de `bands`.
  const bands = zone.in_zone_bands ?? [];
  const seen = new Map((zone.bands ?? []).map((band) => [band.from, band]));
  const top = Math.max(0, ...bands.map((band) => band.counted_ms));
  const caption = titled
    ? `${text('scr13_period.bands.caption')} · ${name}`
    : text('scr13_period.bands.caption');
  return (
    <div className={styles.card} role="group" aria-labelledby={id} data-part="period_bands">
      <h2 id={id}>
        {titled
          ? fill('scr13_period.bands.title_zone', { zone: name })
          : text('scr13_period.bands.title')}
      </h2>
      <p className={styles.muted}>{text('scr13_period.bands.hint')}</p>
      {zone.in_zone_bands == null ? (
        <p className={own.note} data-part={zone.single_occupancy ? 'single' : 'in_zone_missing'}>
          {zone.single_occupancy
            ? text('scr13_period.bands.single')
            : `${inZoneValue(zone.in_zone)}. ${missingHint(zone.in_zone)}`}
        </p>
      ) : (
        // Si la tarjeta es estrecha, la tabla se desplaza dentro de ella, nunca fuera.
        <ScrollBox label={caption} className={own.tableBox}>
          <table className={own.bands} data-part="bands_table">
            <caption className={styles.hidden}>{caption}</caption>
            <thead>
              <tr>
                <th scope="col">{text('scr13_period.bands.band')}</th>
                <th scope="col">{text('common.in_zone.title')}</th>
                <th scope="col">
                  {fill('scr13_day.excluded', { state: stateName('controlled') })}
                </th>
                <th scope="col">{text('scr13_period.bands.observations')}</th>
              </tr>
            </thead>
            <tbody>
              {bands.map((band) => {
                const peak = top > 0 && band.counted_ms === top;
                const same = seen.get(band.from);
                const heard = same === undefined || same.minutes_received > 0;
                return (
                  <tr
                    key={band.from}
                    data-part="band"
                    data-from={band.from}
                    data-counted={band.counted_ms}
                    data-top={peak ? 'true' : undefined}
                  >
                    <th scope="row">{bandText(band)}</th>
                    <td>
                      <span className={own.meter}>
                        <span
                          className={own.fill}
                          aria-hidden="true"
                          style={{ width: height(band.counted_ms, top) }}
                        />
                        <b>{heard ? duration(band.counted_ms) : text('scr13_day.no_data')}</b>
                        {peak && <small>{text('scr13_period.bands.highest')}</small>}
                      </span>
                    </td>
                    <td>{band.controlled_ms > 0 ? duration(band.controlled_ms) : ''}</td>
                    <td>{same === undefined ? '' : bandObservations(same)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </ScrollBox>
      )}
    </div>
  );
}

/** Solo lo que dicen las lecturas: «no cambió» o «se abrió con la máquina en marcha». */
function SignalsCard({
  zone,
  period,
}: {
  readonly zone: MeasuredSummaryZone;
  readonly period: Period;
}): ReactNode {
  const said = (zone.signals ?? []).flatMap((signal) => {
    const name = signalName(signal.description_es, signal.signal_code);
    const when = periodWhen(period);
    return [
      ...(signal.opened_running
        ? [
            {
              key: `${signal.signal_code}:opened`,
              line: fill('scr13_period.signals.opened', { signal: name, when }),
            },
          ]
        : []),
      ...(signal.unchanged
        ? [
            {
              key: `${signal.signal_code}:still`,
              line: fill('scr13_period.signals.unchanged', { signal: name, when }),
            },
          ]
        : []),
    ];
  });
  if (said.length === 0) return null;
  return (
    <section
      className={styles.card}
      aria-labelledby="scr13-period-signals"
      data-part="period_signals"
    >
      <h2 id="scr13-period-signals">{text('scr13_period.signals.title')}</h2>
      <p className={styles.muted}>{text('scr13_period.signals.hint')}</p>
      <ul className={own.signals}>
        {said.map(({ key, line }) => (
          <li key={key} data-signal={key}>
            {line}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Cards({ zone }: { readonly zone: MeasuredSummaryZone }): ReactNode {
  const { totals, counts } = zone;
  const silent = totals.minutes_received === 0;
  return (
    <div className={own.cards} data-part="period_cards">
      <InZoneCard inZone={zone.in_zone} seenMs={totals.seen_running_ms} silent={silent} />
      <RatioCard inZone={zone.in_zone} silent={silent} />
      <Card
        id="observations"
        title={text('scr13_period.card.observations')}
        value={String(counts.registered)}
      >
        <p className={styles.muted}>
          {counts.registered > 0 ? countsText(counts) : text('scr13_period.card.no_observations')}
        </p>
        {counts.controlled > 0 && (
          <p className={styles.muted}>
            {fill('scr13_period.card.controlled', { count: counts.controlled })}
          </p>
        )}
      </Card>
      <Card
        id="minutes"
        title={text('scr13_period.card.minutes')}
        value={share(totals.minutes_received, totals.minutes_expected)}
      >
        <p className={styles.muted}>{text('scr13_period.card.minutes_hint')}</p>
      </Card>
    </div>
  );
}

function ZoneLink({
  entry,
  zonePath,
}: {
  readonly entry: ZonePeriod;
  readonly zonePath: (zoneId: string) => string;
}): ReactNode {
  const { zone, name } = entry;
  const id = `scr13-period-zone-${zone.zone_id}`;
  return (
    <div className={styles.card} role="group" aria-labelledby={id} data-part="period_zone">
      <div className={styles.zoneHead}>
        <h3 id={id}>{name}</h3>
        <Link
          className={styles.secondary}
          to={zonePath(zone.zone_id)}
          aria-label={fill('scr13_period.zones.see', { zone: name })}
        >
          {text('scr13_day.card.see')} ›
        </Link>
      </div>
      {zone.totals.minutes_received > 0 ? (
        <>
          <dl className={styles.pair}>
            <div>
              <dt>{text('scr13_period.card.ratio')}</dt>
              <dd data-part="zone_ratio">{ratioValue(zone.in_zone) ?? '—'}</dd>
            </div>
            <div>
              <dt>{text('common.in_zone.title')}</dt>
              <dd data-part="zone_in_zone" data-status={zone.in_zone?.status ?? 'unavailable'}>
                {inZoneValue(zone.in_zone)}
              </dd>
            </div>
          </dl>
          <InZoneBreakdown figures={countedOf(zone.in_zone)} />
          {inZoneMarks(zone.in_zone).map((mark) => (
            <p key={mark} className={styles.muted} data-part="in_zone_mark">
              {mark}
            </p>
          ))}
          <TrialPart ms={zone.in_zone?.trial_ms} />
          <SeenRunning ms={zone.totals.seen_running_ms} className={styles.muted} />
        </>
      ) : (
        <p className={styles.muted}>{text('scr13_period.zones.no_data')}</p>
      )}
      <p className={styles.muted}>
        {zone.counts.registered > 0
          ? `${counted('scr13_day.count.observations', zone.counts.registered)}: ${countsText(zone.counts)}.`
          : text('scr13_period.card.no_observations')}
      </p>
    </div>
  );
}

export interface PeriodProps {
  readonly period: Period;
  readonly zoneId: string | null;
  readonly names: ReadonlyMap<string, string>;
  /** Las zonas retiradas: no salen en el resumen de todas. */
  readonly retired?: ReadonlySet<string>;
  readonly today: string;
  readonly organizationId: string;
  readonly concession: string | null;
  readonly dayPath: (zoneId: string, day: string) => string;
  readonly zonePath: (zoneId: string) => string;
}

function Body({ data, ...props }: PeriodProps & { readonly data: MeasuredSummary }): ReactNode {
  const { period, zoneId, names, retired, today, dayPath, zonePath } = props;
  const entries: readonly ZonePeriod[] = data.zones
    .filter((zone) => retired?.has(zone.zone_id) !== true)
    .map((zone) => ({
      zone,
      name: names.get(zone.zone_id) ?? text('scr13_day.zone'),
    }));
  const entry = zoneId === null ? undefined : entries.find(({ zone }) => zone.zone_id === zoneId);
  const shown = (entry === undefined ? entries : [entry]).map(({ zone }) => zone);
  /** Desde cuándo se suma: si todas empiezan a contar el mismo día del periodo, la frase lo dice. */
  const since = trialUntil(shown, period.from);
  const together = shown.every((zone) => zone.counts_from === since);
  const crossing = since !== null && together && since <= period.to ? since : null;
  const counted: Period = crossing === null ? period : { ...period, from: crossing };
  const note =
    since === null ? null : together && crossing === null ? (
      <TrialNote since={since} />
    ) : (
      <p role="note" data-part="trial_crossing">
        {fill(together ? 'common.trial_crossing' : 'common.trial_some', { day: longDay(since) })}
      </p>
    );
  if (entry !== undefined)
    return (
      <>
        {note}
        <Say speech={zonePeriodSpeech(entry, counted)} />
        <Cards zone={entry.zone} />
        <DaysCard
          period={period}
          rows={[rowOf(entry.zone, null)]}
          today={today}
          dayPath={dayPath}
        />
        {period.view === 'week' && entry.zone.in_zone_hours != null && (
          <HoursCard zone={entry.zone} />
        )}
        <BandsCard entry={entry} titled={false} />
        <SignalsCard zone={entry.zone} period={period} />
      </>
    );
  return (
    <>
      {note}
      <Say speech={allPeriodSpeech(entries, data.nodes, counted)} />
      <DaysCard
        period={period}
        rows={entries.map(({ zone, name }) => rowOf(zone, name))}
        today={today}
        dayPath={dayPath}
      />
      <div className={own.zones} role="group" aria-label={text('scr13_period.zones.title')}>
        {entries.map((each) => (
          <ZoneLink key={each.zone.zone_id} entry={each} zonePath={zonePath} />
        ))}
      </div>
      <div className={own.zones}>
        {entries.map((each) => (
          <Fragment key={each.zone.zone_id}>
            <BandsCard entry={each} titled />
          </Fragment>
        ))}
      </div>
    </>
  );
}

export function PeriodView(props: PeriodProps): ReactNode {
  const { period, zoneId, organizationId, concession } = props;
  const summary = useScreenQuery({
    key: screenKey({
      screen: 'scr13',
      operation: 'GET /accreditation/measured-exposure/summary',
      scope: organizationId,
      concession,
      params: { from: period.from, to: period.to, zone_id: zoneId },
    }),
    policy: policyFor('GET /accreditation/measured-exposure/summary'),
    read: ({ signal }) =>
      readSummary(period.from, period.to, zoneId === null ? null : [zoneId], signal),
  });
  let body: ReactNode;
  if (summary.data !== undefined) body = <Body {...props} data={summary.data} />;
  else if (summary.error !== null)
    body = tooMany(summary.error) ? (
      <TooMany {...props} />
    ) : (
      <ScreenState state={failureOf(summary.error)} />
    );
  else body = <ScreenState state="loading" />;
  return (
    <div className={styles.page} data-part="period" data-view={period.view}>
      {body}
      {summary.data !== undefined && (
        <footer className={styles.foot}>
          <p data-part="usage_notice">{summary.data.usage_notice_es}</p>
          <RefreshIndicator
            clock={measuredClock()}
            fetchedAt={summary.fetchedAt}
            isFetching={summary.isFetching}
            refreshPolicy="on_demand"
            onRefresh={() => {
              void summary.refresh();
            }}
          />
        </footer>
      )}
    </div>
  );
}
