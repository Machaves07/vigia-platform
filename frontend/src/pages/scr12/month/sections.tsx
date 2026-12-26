/** Las partes de la reunión del mes: lo primero, qué pasó, qué se corrigió y qué sigue pendiente. */
import { formatInTimeZone } from 'date-fns-tz';
import type { ReactNode } from 'react';
import { Link } from 'react-router';

import { roleOf } from '@/pages/scr08/observations/role';
import { lastDay } from '@/pages/scr08/observations/rows';
import { conjunction, counted, fill, longDay } from '@/pages/scr13/metrics/format';
import { inZoneMarks, inZoneValue, ratioValue } from '@/pages/shared/inZone';
import { duration } from '@/texts/duration';
import { gapsOf } from '@/pages/scr13/metrics/gaps';
import { ScrollBox } from '@/pages/scr13/shared/ScrollBox';
import { ScreenState } from '@/pages/shared/ScreenState';
import { validTimeZone } from '@/pages/shared/timeZone';
import type {
  MeasuredSummaryZone,
  useClosedInMonth,
  useMonthExposure,
  useOpenActions,
} from '@/pages/shared/useMonth';
import type { usePendingWork } from '@/pages/shared/usePendingWork';
import shared from '@/pages/shared/zone.module.css';
import type { SealedMonth } from '@/ports/scr12Monthly';
import { text } from '@/texts';

import styles from './month.module.css';
import {
  confirmedIn,
  controlledIn,
  measuredOf,
  sealedTotal,
  type Month,
  type Waiting,
} from './months';
import { monthName } from './names';

interface MeetingZone {
  readonly zone_id: string;
  readonly name: string;
  readonly timeZone: string;
}

/** Cuántas filas se enseñan; con más, se enlaza a la lista entera. */
const SHOWN = 20;

/** La lista de «Pendientes» de un grupo; con una sola zona, ya filtrada por ella. */
function pendingPath(tab: string, zones: readonly MeetingZone[]): string {
  const only = zones.length === 1 ? zones[0] : undefined;
  return `/pending?t=${tab}${only === undefined ? '' : `&z=${only.zone_id}`}`;
}

/**
 * Lo cerrado en el mes, en el Historial: con una sola zona, ya filtrado por ella. El Historial filtra
 * por una zona o por ninguna, así que con varias salen todas, y se dice.
 */
function closedPath(period: string, zones: readonly MeetingZone[]): string {
  const only = zones.length === 1 ? zones[0] : undefined;
  return `/history?t=closed&m=${period}${only === undefined ? '' : `&z=${only.zone_id}`}`;
}

const zoneTime = (zone: MeetingZone | undefined) =>
  zone !== undefined && validTimeZone(zone.timeZone) ? zone.timeZone : 'UTC';

const localDay = (instant: string, zone: MeetingZone | undefined) =>
  longDay(formatInTimeZone(instant, zoneTime(zone), 'yyyy-MM-dd'));

const line = (parts: readonly (string | null | undefined)[]) =>
  parts.filter((part) => part !== null && part !== undefined).join(' · ');

/** Lo primero de la reunión: los riesgos confirmados que nadie ha empezado a resolver. Es de hoy. */
export function TopTask({
  pending,
  waiting,
  zones,
  nameOf,
  sealed,
}: {
  readonly pending: ReturnType<typeof usePendingWork>;
  readonly waiting: Waiting | undefined;
  readonly zones: readonly MeetingZone[];
  readonly nameOf: (id: string) => string;
  readonly sealed: boolean;
}): ReactNode {
  // Si falla volver a leer, valen las de antes: la página ya dice de cuándo son.
  const work = pending.data;
  if (waiting === undefined || work === undefined)
    return pending.error === null ? (
      <ScreenState state="loading" />
    ) : (
      <p className={shared.card} role="status" data-part="first_unknown">
        {text('scr12_month.first.unknown')}
      </p>
    );
  const count = waiting.without_action;
  const outside = waiting.without_action_elsewhere;
  const outsideZones = work.zones.filter(
    (zone) => zone.without_action > 0 && !zones.some((own) => own.zone_id === zone.zone_id),
  );
  // Con una lectura incompleta un cero no es «no hay»: no se sabe.
  const none = waiting.partial ? 'scr12_month.partial' : 'scr12_month.first.none';
  const title =
    count > 0
      ? counted('scr12_month.first', count)
      : outside > 0
        ? counted('scr12_month.first.outside', outside)
        : text(none);
  const inZone = (id: string) =>
    work.zones.find((zone) => zone.zone_id === id)?.without_action ?? 0;
  const each = zones.length > 1 ? zones.filter((zone) => inZone(zone.zone_id) > 0) : [];
  return (
    <section className={shared.card} aria-labelledby="scr12-month-first" data-part="first">
      <h2 id="scr12-month-first" className={count + outside > 0 ? styles.first : undefined}>
        {title}
      </h2>
      {count + outside > 0 && <p>{text('scr12_month.first.why')}</p>}
      {sealed && <p className={styles.muted}>{text('scr12_month.first.today')}</p>}
      {waiting.partial && count + outside > 0 && (
        <p data-part="partial">{text('scr12_month.partial')}</p>
      )}
      {count > 0 && (
        <ul className={styles.inline}>
          <li className={styles.noPrint}>
            <Link to={pendingPath('without_action', zones)}>{text('scr12_month.first.open')}</Link>
          </li>
          {each.map((zone) => (
            <li key={zone.zone_id}>
              <Link to={`/pending?t=without_action&z=${zone.zone_id}`}>
                {fill('scr12_month.first.zone', { zone: zone.name, count: inZone(zone.zone_id) })}
              </Link>
            </li>
          ))}
        </ul>
      )}
      {outside > 0 && (
        <div data-part="outside">
          {count > 0 && <p>{counted('scr12_month.first.more_outside', outside)}</p>}
          <ul className={styles.inline}>
            {outsideZones.map((zone) => (
              <li key={zone.zone_id}>
                <Link to={`/pending?t=without_action&z=${zone.zone_id}`}>
                  {fill('scr12_month.first.zone', {
                    zone: nameOf(zone.zone_id),
                    count: zone.without_action,
                  })}
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}
      {waiting.elsewhere > 0 && (
        <p className={styles.muted} data-part="elsewhere">
          {counted('scr12_month.elsewhere', waiting.elsewhere)}{' '}
          <Link className={styles.noPrint} to="/pending">
            {text('scr12_month.elsewhere.open')}
          </Link>
        </p>
      )}
    </section>
  );
}

interface Figure {
  readonly id: string;
  /** `null`: no se sabe. */
  readonly value: number | null;
  readonly to?: string;
  readonly note: string;
  /** Qué sale al tocarla: en papel no se toca nada. */
  readonly opens?: string;
}

function Figures({ figures }: { readonly figures: readonly Figure[] }): ReactNode {
  return (
    <ul className={styles.figures} data-part="figures">
      {figures.map(({ id, value, to, note, opens }) => {
        const body = (
          <>
            <b data-figure={id}>{value ?? text('scr12_month.no_figure')}</b>
            <span>{text(`scr12_month.figure.${id}`)}</span>
            <small>
              {note}
              {opens !== undefined && <span className={styles.noPrint}>. {opens}</span>}
            </small>
          </>
        );
        return (
          <li key={id}>{to === undefined ? <div>{body}</div> : <Link to={to}>{body}</Link>}</li>
        );
      })}
    </ul>
  );
}

/**
 * La exposición del mes en una zona (A-154, E6): el tiempo en zona de la serie, la misma que el
 * indicador mensual, con sus marcas («en curso, hasta ahora» o «parcial»). Sin señal dura, «No
 * calculable», nunca 0; sin ningún minuto, «Sin datos».
 */
function exposureText(zone: MeasuredSummaryZone): string {
  if (zone.totals.minutes_received === 0) return text('scr12_month.zone.no_data');
  return [inZoneValue(zone.in_zone), ...inZoneMarks(zone.in_zone)].join(' · ');
}

function gapText(zone: MeasuredSummaryZone, name: string): string | null {
  const gaps = gapsOf(zone);
  if (gaps === null) return null;
  return gaps.days > 0
    ? counted('scr12_month.gap.days', gaps.days, { zone: name, of: zone.days_expected })
    : fill('scr12_month.gap.minutes', { zone: name });
}

function Bands({
  zones,
  nameOf,
  printing,
}: {
  readonly zones: readonly MeasuredSummaryZone[];
  readonly nameOf: (id: string) => string;
  readonly printing: boolean;
}): ReactNode {
  // Las franjas de la exposición, de la serie (`in_zone_bands`); una zona unipersonal no tiene.
  const banded = zones.filter((zone) => zone.in_zone_bands != null);
  const bandsOf = (zone: MeasuredSummaryZone) => zone.in_zone_bands ?? [];
  const heard = (zone: MeasuredSummaryZone, from: string) =>
    (zone.bands ?? []).find((band) => band.from === from)?.minutes_received !== 0;
  const spans = [
    ...new Set(banded.flatMap((zone) => bandsOf(zone).map(({ from, to }) => `${from} a ${to}`))),
  ];
  if (spans.length === 0) return null;
  return (
    <details className={shared.fold} data-part="bands" {...(printing ? { open: true } : {})}>
      <summary>{text('scr12_month.bands')}</summary>
      <ScrollBox label={text('scr12_month.bands')} className={styles.box}>
        <table className={styles.table}>
          {/* Dentro de la tabla: en papel, suelta en otra página no se sabe de qué habla. */}
          <caption>
            {text('scr12_month.bands.caption')} {text('scr12_month.bands.note')}
          </caption>
          <thead>
            <tr>
              <th scope="col">{text('scr12_month.bands.band')}</th>
              {banded.map((zone) => (
                <th key={zone.zone_id} scope="col">
                  {nameOf(zone.zone_id)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {spans.map((span) => (
              <tr key={span}>
                <th scope="row">{span}</th>
                {banded.map((zone) => {
                  const band = bandsOf(zone).find(({ from, to }) => `${from} a ${to}` === span);
                  return (
                    <td key={zone.zone_id}>
                      {band === undefined || !heard(zone, band.from)
                        ? text('scr12_month.zone.no_data')
                        : duration(band.counted_ms)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </ScrollBox>
    </details>
  );
}

/** Un mes que todavía no tiene informe: las cifras de «Mes» y de «Pendientes». */
export function Happened({
  month,
  zones,
  waiting,
  today,
  printing,
  exposure,
  closed,
}: {
  readonly month: Month;
  readonly zones: readonly MeetingZone[];
  readonly waiting: Waiting | undefined;
  readonly today: string;
  readonly printing: boolean;
  readonly exposure: ReturnType<typeof useMonthExposure>;
  readonly closed: ReturnType<typeof useClosedInMonth>;
}): ReactNode {
  const ids = zones.map((zone) => zone.zone_id);
  const nameOf = (id: string) =>
    zones.find((zone) => zone.zone_id === id)?.name ?? text('common.unknown');
  const found = exposure.data === undefined ? undefined : measuredOf(exposure.data, ids);
  const unread = exposure.data?.unread ?? [];
  const inMonth = `/metrics?v=mes&d=${month.kind === 'current' ? today : `${month.period}-01`}`;
  /** Con una lectura incompleta el número es un mínimo, y un cero no se sabe. */
  const atLeast = (value: number | undefined, partial: boolean) =>
    value === undefined || (partial && value === 0) ? null : value;
  const partly = waiting?.partial ?? false;
  const noted = (partial: boolean, note: string) => (partial ? text('scr12_month.partial') : note);
  const controlled = found === undefined ? 0 : controlledIn(found);
  const doubtful = waiting?.doubtful ?? 0;
  return (
    <section className={shared.card} aria-labelledby="scr12-month-happened" data-part="happened">
      <h2 id="scr12-month-happened">{text('scr12_month.happened')}</h2>
      <Figures
        figures={[
          {
            id: 'confirmed',
            value: atLeast(found === undefined ? undefined : confirmedIn(found), unread.length > 0),
            to: inMonth,
            note: noted(unread.length > 0, text('scr12_month.figure.in_month')),
          },
          {
            id: 'closed',
            value: atLeast(closed.data?.total, closed.data?.partial ?? false),
            to: closedPath(month.period, zones),
            note: noted(closed.data?.partial ?? false, text('scr12_month.figure.in_month')),
            // Al abrir, el Historial no sabe de varias zonas a la vez.
            ...(zones.length > 1 && closed.data?.partial !== true
              ? { opens: text('scr12_month.figure.closed_all') }
              : {}),
          },
          {
            id: 'overdue',
            value: atLeast(waiting?.overdue, partly),
            to: pendingPath('overdue', zones),
            note: noted(partly, text('scr12_month.figure.today')),
          },
          {
            id: 'to_review',
            value: atLeast(waiting?.to_review, partly),
            to: pendingPath('to_review', zones),
            note: noted(
              partly,
              doubtful > 0
                ? counted('scr12_month.figure.doubtful', doubtful)
                : text('scr12_month.figure.today'),
            ),
          },
        ]}
      />
      {found === undefined ? (
        exposure.error === null ? (
          <ScreenState state="loading" />
        ) : (
          <p role="status" data-part="exposure_unknown">
            {text('scr12_month.exposure_unknown')}
          </p>
        )
      ) : (
        <>
          <ScrollBox label={text('scr12_month.table')} className={styles.box}>
            <table className={styles.table} data-part="zones_table">
              <caption>{text('scr12_month.table')}</caption>
              <thead>
                <tr>
                  {['zone', 'exposure', 'ratio', 'confirmed'].map((key) => (
                    <th key={key} scope="col">
                      {text(`scr12_month.table.${key}`)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {found.map((zone) => (
                  <tr key={zone.zone_id} data-zone={zone.zone_id}>
                    <th scope="row">
                      <Link to={`${inMonth}&z=${zone.zone_id}`}>{nameOf(zone.zone_id)}</Link>
                    </th>
                    <td
                      data-part="month_in_zone"
                      data-status={zone.in_zone?.status ?? 'unavailable'}
                    >
                      {exposureText(zone)}
                    </td>
                    <td>{ratioValue(zone.in_zone) ?? '—'}</td>
                    <td>{zone.counts.confirmed}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollBox>
          {unread.length > 0 && (
            <p role="status" data-part="unread">
              {counted('scr12_month.unread', unread.length, {
                zones: conjunction(unread.map(nameOf)),
              })}
            </p>
          )}
          {found.map((zone) => {
            const said = gapText(zone, nameOf(zone.zone_id));
            return said === null ? null : (
              <p key={zone.zone_id} data-part="gap">
                {said}
              </p>
            );
          })}
          {controlled > 0 && (
            <p className={styles.muted} data-part="controlled">
              {counted('scr12_month.controlled', controlled)}
            </p>
          )}
          <Bands zones={found} nameOf={nameOf} printing={printing} />
        </>
      )}
    </section>
  );
}

/** Lo que se cerró en el mes, con lo que se hizo y el cargo de quien respondió. */
export function Corrected({
  closed,
  zones,
  period,
  waits,
}: {
  readonly closed: ReturnType<typeof useClosedInMonth>;
  readonly zones: readonly MeetingZone[];
  readonly period: string;
  /** Lo de arriba todavía está llegando. */
  readonly waits: boolean;
}): ReactNode {
  const zoneOf = (id: string) => zones.find((zone) => zone.zone_id === id);
  const items = closed.data?.items ?? [];
  const partial = closed.data?.partial ?? false;
  const total = Math.max(closed.data?.total ?? 0, items.length);
  return (
    <section className={shared.card} aria-labelledby="scr12-month-corrected" data-part="corrected">
      <h2 id="scr12-month-corrected">{text('scr12_month.corrected')}</h2>
      {waits || closed.data === undefined ? (
        waits || closed.error === null ? (
          <ScreenState state="loading" />
        ) : (
          <p role="status">{text('scr12_month.corrected.unknown')}</p>
        )
      ) : items.length === 0 ? (
        <p className={styles.muted}>
          {text(partial ? 'scr12_month.partial' : 'scr12_month.corrected.none')}
        </p>
      ) : (
        <ul className={styles.list}>
          {items.slice(0, SHOWN).map((item) => {
            const zone = zoneOf(item.zone_id);
            return (
              <li key={item.finding_state_id}>
                <Link to={`/findings/${item.finding_state_id}/timeline`}>
                  {item.action?.summary ?? text('scr12_month.no_action')}
                </Link>
                <small>
                  {line([
                    zone?.name,
                    item.action === null ? null : roleOf(item.action),
                    item.closed_at === null
                      ? null
                      : fill('scr12_month.corrected.on', { day: localDay(item.closed_at, zone) }),
                  ])}
                </small>
              </li>
            );
          })}
        </ul>
      )}
      {partial && items.length > 0 && <p>{text('scr12_month.partial')}</p>}
      {total > SHOWN && (
        <p data-part="cut">
          {fill('scr12_month.cut', { shown: SHOWN, total })}{' '}
          <Link className={styles.noPrint} to={closedPath(period, zones)}>
            {text('scr12_month.corrected.more')}
          </Link>
        </p>
      )}
    </section>
  );
}

/** Las acciones abiertas hoy, con su vencimiento; las vencidas, arriba. */
export function OpenActions({
  actions,
  zones,
  now,
  waits,
}: {
  readonly actions: ReturnType<typeof useOpenActions>;
  readonly zones: readonly MeetingZone[];
  readonly now: number;
  /** Lo de arriba todavía está llegando. */
  readonly waits: boolean;
}): ReactNode {
  const items = actions.data?.items ?? [];
  const partial = actions.data?.partial ?? false;
  return (
    <section className={shared.card} aria-labelledby="scr12-month-open" data-part="open_actions">
      <h2 id="scr12-month-open">{text('scr12_month.open')}</h2>
      {waits || actions.data === undefined ? (
        waits || actions.error === null ? (
          <ScreenState state="loading" />
        ) : (
          <p role="status">{text('scr12_month.open.unknown')}</p>
        )
      ) : items.length === 0 ? (
        <p className={styles.muted}>
          {text(partial ? 'scr12_month.partial' : 'scr12_month.open.none')}
        </p>
      ) : (
        <ul className={styles.list}>
          {items.slice(0, SHOWN).map((item) => {
            const zone = zones.find((each) => each.zone_id === item.zone_id);
            const day = item.due_at === null ? null : lastDay(item.due_at, zoneTime(zone));
            const late =
              item.lifecycle_state === 'overdue' ||
              (item.due_at !== null && Date.parse(item.due_at) <= now);
            return (
              <li key={item.finding_state_id} data-late={late ? 'true' : undefined}>
                <Link to={`/findings/${item.finding_state_id}`}>
                  {item.action?.summary ?? text('scr12_month.no_action')}
                </Link>
                <small>
                  {line([
                    zone?.name,
                    item.action === null ? null : roleOf(item.action),
                    day === null
                      ? null
                      : fill(late ? 'scr12_month.open.was_due' : 'scr12_month.open.due', { day }),
                    // A-143: sigue abierta, y vencida si lo está.
                    (item.action?.control_review_due_at ?? null) === null
                      ? null
                      : text('scr12_month.open.with_control'),
                  ])}
                </small>
              </li>
            );
          })}
        </ul>
      )}
      {partial && items.length > 0 && <p>{text('scr12_month.partial')}</p>}
      {items.length > SHOWN && (
        <p data-part="cut">
          {fill(actions.data?.more === true ? 'scr12_month.cut_of_more' : 'scr12_month.cut', {
            shown: SHOWN,
            total: items.length,
          })}{' '}
          <Link className={styles.noPrint} to="/pending">
            {text('scr12_month.open.more')}
          </Link>
        </p>
      )}
    </section>
  );
}

const SEALED = ['confirmed', 'closed', 'overdue', 'discarded'] as const;

/** Un mes sellado: las cifras del informe, tal como quedaron. Lo que no guardó, se dice. */
export function Sealed({
  month,
  rows,
  zones,
}: {
  readonly month: string;
  readonly rows: readonly SealedMonth[];
  readonly zones: readonly MeetingZone[];
}): ReactNode {
  const rowOf = (zone: MeetingZone) => rows.find((row) => row.zone_id === zone.zone_id);
  return (
    <section className={shared.card} aria-labelledby="scr12-month-sealed" data-part="sealed">
      <h2 id="scr12-month-sealed">{text('scr12_month.happened')}</h2>
      <Figures
        figures={SEALED.map((key) => ({
          id: `sealed_${key}`,
          value: sealedTotal(rows, key),
          note: text('scr12_month.figure.sealed'),
        }))}
      />
      <ScrollBox label={text('scr12_month.sealed.table')} className={styles.box}>
        <table className={styles.table}>
          <caption>{text('scr12_month.sealed.table')}</caption>
          <thead>
            <tr>
              <th scope="col">{text('scr12_month.table.zone')}</th>
              {SEALED.map((key) => (
                <th key={key} scope="col">
                  {text(`scr12_month.sealed.${key}`)}
                </th>
              ))}
              <th scope="col">{text('scr12_month.sealed.report')}</th>
            </tr>
          </thead>
          <tbody>
            {zones.map((zone) => {
              const row = rowOf(zone);
              return row === undefined ? null : (
                <tr key={zone.zone_id} data-zone={zone.zone_id}>
                  <th scope="row">{zone.name}</th>
                  {SEALED.map((key) => (
                    <td key={key}>{row.findings_summary[key]}</td>
                  ))}
                  <td>
                    <Link to={`/zones/${zone.zone_id}/monthly/${month}`}>
                      {fill('scr12_month.sealed.on', { day: localDay(row.generated_at, zone) })}
                    </Link>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </ScrollBox>
      {zones
        .filter((zone) => rowOf(zone) === undefined)
        .map((zone) => (
          <p key={zone.zone_id} data-part="without_report">
            {fill('scr12_month.sealed.without', { zone: zone.name, month: monthName(month) })}
          </p>
        ))}
      <p data-part="not_kept">
        {text('scr12_month.sealed.not_kept')}{' '}
        <Link className={styles.noPrint} to={`/metrics?v=mes&d=${month}-01`}>
          {text('scr12_month.sealed.see_month')}
        </Link>
      </p>
      <p data-part="not_listed">
        {text('scr12_month.sealed.not_listed')}{' '}
        <Link className={styles.noPrint} to={closedPath(month, zones)}>
          {text('scr12_month.sealed.history')}
        </Link>
      </p>
      <p className={styles.muted}>{text('scr12_month.sealed.basis')}</p>
    </section>
  );
}
