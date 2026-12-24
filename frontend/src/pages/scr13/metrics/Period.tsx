/**
 * La Semana y el Mes de Métricas (A-139, entrega 3; prototipo v6): de una zona o de todas, con la
 * lectura resumida (`GET /accreditation/measured-exposure/summary`). El servidor suma y reparte;
 * aquí solo se muestra.
 *
 * - «Cada día»: el % del tiempo en marcha con personas dentro, con la misma escala para todas las
 *   zonas. Los días sin dato y los que aún no transcurren van aparte, con su trama y su texto.
 *   Tocar un día lo abre.
 * - «Por franja horaria»: las horas de los turnos de la planta, nunca su nombre.
 * - De las señales, solo «no cambió» o «se abrió con la máquina en marcha»: nunca un porcentaje.
 * - Cada gráfico tiene su tabla; nada se dice solo con el color.
 * - Si la zona empieza a contar dentro del periodo (A-152), el servidor suma desde ese día y no manda
 *   los anteriores: aquí salen como «Ensayo», nunca como «Sin dato».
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
  type MeasuredSummaryHour,
  type MeasuredSummaryZone,
} from '@/ports/scr13Measured';
import { metricsFailure } from '@/ports/scr13Metrics';
import { isPortError } from '@/ports/shared';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { text } from '@/texts';

import { Card, Say } from './Day';
import { countsText, Table, Tables } from './Details';
import { counted, fill, longDay, percent, share } from './format';
import { duration } from '@/texts/duration';
import { Breakdown } from './marks';
import { allPeriodSpeech, zonePeriodSpeech, type ZonePeriod } from './periodPhrases';
import { daysOf, periodThis, periodWhen, type Period } from './periods';
import styles from './metrics.module.css';
import own from './period.module.css';

/** Las horas resaltadas en «A qué horas pasa más». */
const TOP_HOURS = 3;

type Kind = 'measured' | 'idle' | 'none' | 'future' | 'trial';

/** Cómo se dibuja un día: con su barra, con dato y sin marcha, sin dato, del ensayo, o por llegar. */
function kindOf(
  day: MeasuredSummaryDay | undefined,
  at: string,
  today: string,
  since: string | null,
): Kind {
  if (day === undefined && since !== null && at < since) return 'trial';
  if (at > today || (day?.elapsed_minutes === 0 && at >= today)) return 'future';
  if (day === undefined || day.totals.minutes_received === 0) return 'none';
  return day.totals.exposure_ratio === null ? 'idle' : 'measured';
}

const dayNumber = (day: string) => String(Number(day.slice(8)));
const hourText = (hour: number) => `${String(hour).padStart(2, '0')}:00`;
const bandText = (band: MeasuredSummaryBand) =>
  `${band.from}–${band.to === '00:00' && band.from !== '00:00' ? '24:00' : band.to}`;

/** La altura de una barra en %, con un mínimo visible si hay algo. */
function height(ratio: number | null, top: number): string {
  if (ratio === null || ratio <= 0 || top <= 0) return '0%';
  return `${String(Math.max(3, (ratio / top) * 100))}%`;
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
} as const;

/** Lo que no tiene barra, en tramos seguidos del mismo tipo. */
function Gap({
  kind,
  span,
}: {
  readonly kind: keyof typeof GAPS;
  readonly span: number;
}): ReactNode {
  const label = text(GAPS[kind]);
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
  const ratios = dates.map((at, index) =>
    kinds[index] === 'measured' ? (byDay.get(at)?.totals.exposure_ratio ?? 0) : -1,
  );
  const highest = Math.max(...ratios);
  const peak = highest > 0 ? ratios.indexOf(highest) : -1;
  const cells: ReactNode[] = [];
  for (let index = 0; index < dates.length;) {
    const kind = kinds[index];
    const at = dates[index] ?? '';
    if (kind === 'none' || kind === 'future' || kind === 'trial') {
      let span = 1;
      while (kinds[index + span] === kind) span += 1;
      cells.push(<Gap key={at} kind={kind} span={span} />);
      index += span;
      continue;
    }
    const day = byDay.get(at);
    const ratio = day?.totals.exposure_ratio ?? null;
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
          aria-label={
            kind === 'idle'
              ? fill('scr13_period.days.no_ratio', { day: name })
              : fill('scr13_period.days.open', {
                  day: name,
                  ratio: percent(ratio),
                  exposure: duration(day?.totals.exposure_ms ?? 0),
                })
          }
        >
          {index === peak && (
            <span className={own.peak} aria-hidden="true">
              {percent(ratio)}
            </span>
          )}
          <span className={own.bar} aria-hidden="true" style={{ height: height(ratio, top) }} />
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
  if (kind === 'trial') return [text('common.trial'), '', '', '', ''];
  if (day === undefined || kind === 'future') return [text('scr13_day.not_yet'), '', '', '', ''];
  if (kind === 'none') return [text('scr13_day.no_data'), '', '', '', ''];
  const { totals, counts } = day;
  return [
    percent(totals.exposure_ratio),
    duration(totals.exposure_ms),
    duration(totals.running_ms),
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
    ...rows.flatMap((row) => row.days.map((day) => day.totals.exposure_ratio ?? 0)),
  );
  const head = [
    text('scr13_period.table.day'),
    text('scr13_period.table.ratio'),
    text('scr13_period.table.exposure'),
    text('scr13_period.table.running'),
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

function HoursCard({ hours }: { readonly hours: readonly MeasuredSummaryHour[] }): ReactNode {
  const byHour = new Map(hours.map((hour) => [hour.hour, hour]));
  const all = Array.from({ length: 24 }, (_, hour) => byHour.get(hour));
  const ratios = all.map((hour) =>
    hour === undefined || hour.minutes_received === 0 ? -1 : (hour.exposure_ratio ?? -1),
  );
  const top = Math.max(0, ...ratios);
  const highest = new Set(
    ratios
      .map((ratio, hour) => ({ ratio, hour }))
      .filter(({ ratio }) => ratio > 0)
      .sort((a, b) => b.ratio - a.ratio)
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
            {all.map((hour, index) =>
              hour === undefined || hour.minutes_received === 0 ? (
                <li key={index} className={own.gap} data-kind="none" />
              ) : (
                <li
                  key={index}
                  className={own.cell}
                  data-part="period_hour"
                  data-hour={index}
                  data-top={highest.has(index) ? 'true' : undefined}
                >
                  {highest.has(index) && (
                    <span className={own.peak}>{percent(hour.exposure_ratio)}</span>
                  )}
                  <span className={own.bar} style={{ height: height(hour.exposure_ratio, top) }} />
                </li>
              ),
            )}
          </ol>
          <div className={own.axis} style={columns} aria-hidden="true">
            {all.map((_, hour) => (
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
            text('scr13_period.table.ratio'),
            text('scr13_period.table.exposure'),
            text('scr13_period.table.running'),
          ]}
          rows={all.map((hour, index) =>
            hour === undefined || hour.minutes_received === 0
              ? [hourText(index), text('scr13_day.no_data'), '', '']
              : [
                  hourText(index) +
                    (highest.has(index) ? ` (${text('scr13_period.hours.top')})` : ''),
                  percent(hour.exposure_ratio),
                  duration(hour.exposure_ms),
                  duration(hour.running_ms),
                ],
          )}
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
  const bands = zone.bands ?? [];
  const top = Math.max(0, ...bands.map((band) => band.exposure_ratio ?? 0));
  return (
    <div className={styles.card} role="group" aria-labelledby={id} data-part="period_bands">
      <h2 id={id}>
        {titled
          ? fill('scr13_period.bands.title_zone', { zone: name })
          : text('scr13_period.bands.title')}
      </h2>
      <p className={styles.muted}>{text('scr13_period.bands.hint')}</p>
      {zone.bands === null ? (
        <p className={own.note} data-part="single">
          {text('scr13_period.bands.single')}
        </p>
      ) : (
        // Si la tarjeta es estrecha, la tabla se desplaza dentro de ella, nunca fuera.
        <ScrollBox
          label={
            titled
              ? `${text('scr13_period.bands.caption')} · ${name}`
              : text('scr13_period.bands.caption')
          }
          className={own.tableBox}
        >
          <table className={own.bands} data-part="bands_table">
            <caption className={styles.hidden}>
              {titled
                ? `${text('scr13_period.bands.caption')} · ${name}`
                : text('scr13_period.bands.caption')}
            </caption>
            <thead>
              <tr>
                <th scope="col">{text('scr13_period.bands.band')}</th>
                <th scope="col">{text('scr13_period.bands.ratio')}</th>
                <th scope="col">{text('scr13_period.bands.exposure')}</th>
                <th scope="col">{text('scr13_period.bands.observations')}</th>
              </tr>
            </thead>
            <tbody>
              {bands.map((band) => {
                const peak = top > 0 && band.exposure_ratio === top;
                return (
                  <tr
                    key={band.from}
                    data-part="band"
                    data-from={band.from}
                    data-top={peak ? 'true' : undefined}
                  >
                    <th scope="row">{bandText(band)}</th>
                    <td>
                      <span className={own.meter}>
                        <span
                          className={own.fill}
                          aria-hidden="true"
                          style={{ width: height(band.exposure_ratio, top) }}
                        />
                        <b>
                          {band.minutes_received === 0
                            ? text('scr13_day.no_data')
                            : percent(band.exposure_ratio)}
                        </b>
                        {peak && <small>{text('scr13_period.bands.highest')}</small>}
                      </span>
                    </td>
                    <td>{band.minutes_received === 0 ? '' : duration(band.exposure_ms)}</td>
                    <td>{bandObservations(band)}</td>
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
  const received = totals.minutes_received > 0;
  return (
    <div className={own.cards} data-part="period_cards">
      <Card
        id="exposure"
        title={text('scr13_period.card.exposure')}
        value={received ? duration(totals.exposure_ms) : '—'}
      >
        <Breakdown totals={totals} />
      </Card>
      <Card
        id="ratio"
        title={text('scr13_period.card.ratio')}
        value={percent(totals.exposure_ratio)}
      >
        <p className={styles.muted}>
          {totals.exposure_ratio === null
            ? text(received ? 'scr13_period.card.not_running' : 'scr13_day.no_data')
            : fill('scr13_period.card.of_running', { running: duration(totals.running_ms) })}
        </p>
      </Card>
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
              <dd>{percent(zone.totals.exposure_ratio)}</dd>
            </div>
            <div>
              <dt>{text('scr13_period.card.exposure')}</dt>
              <dd>{duration(zone.totals.exposure_ms)}</dd>
            </div>
          </dl>
          <Breakdown totals={zone.totals} />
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
        {period.view === 'week' && entry.zone.hours !== null && (
          <HoursCard hours={entry.zone.hours} />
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
