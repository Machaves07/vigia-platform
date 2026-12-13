/** Lo que acompaña a las cifras del día: «Para tener en cuenta» y las tablas equivalentes. */
import type { ReactNode } from 'react';

import type { MeasuredCounts, MeasuredSpan } from '@/ports/scr13Measured';
import { text } from '@/texts';
import { isStill, movingGuards, thresholdText } from './DayChart';
import {
  clockAt,
  conjunction,
  counted,
  decimal,
  duration,
  edgeAt,
  fill,
  longDuration,
  signalName,
  unitName,
} from './format';
import { stateName } from './marks';
import type { ZoneDay } from './phrases';
import { ScrollBox } from './ScrollBox';
import styles from './metrics.module.css';

const MINUTE = 60_000;

/** Los minutos esperados que no llegaron. */
export function missing(totals: {
  readonly minutes_expected: number;
  readonly minutes_received: number;
}): number {
  return Math.max(0, totals.minutes_expected - totals.minutes_received);
}

/** «10 confirmadas · 8 por revisar · 4 falsas alarmas», sin las que no hay. */
export function countsText(counts: MeasuredCounts): string {
  return (['confirmed', 'pending', 'false_alarm', 'authorized'] as const)
    .filter((state) => counts[state] > 0)
    .map((state) => counted(`scr13_day.count.${state}`, counts[state]))
    .join(' · ');
}

interface Note {
  readonly id: string;
  readonly warns: boolean;
  readonly title: string;
  readonly hint: string | null;
}

/** Las señales que no se movieron en todo el día, según lo que marcaron. */
function stillSignals({ zone, day }: ZoneDay, on: boolean): readonly string[] {
  return zone.signals.flatMap((signal) => {
    const found = day.signals?.find((each) => each.signal_code === signal.signal_code);
    if (found === undefined || found.valid_ms === 0 || !isStill(found)) return [];
    return found.asserted_ms > 0 === on
      ? [signalName(signal.description_es, signal.signal_code)]
      : [];
  });
}

export function notesOf(entry: ZoneDay): readonly Note[] {
  const { zone, day } = entry;
  const { totals, counts } = day;
  const threshold = thresholdText(zone);
  const received = totals.minutes_received * MINUTE;
  const notes: Note[] = [];
  const add = (id: string, warns: boolean, title: string, hint: string | null = null) => {
    notes.push({ id, warns, title, hint });
  };
  if (zone.single_occupancy)
    add(
      'single',
      false,
      text('scr13_day.notes.single'),
      fill('scr13_day.notes.single_hint', {
        window: longDuration(zone.aggregation_minutes * MINUTE),
      }),
    );
  if (received > 0) {
    const mean = day.speed?.running_mean ?? null;
    const hints = [
      mean === null
        ? null
        : fill('scr13_day.notes.mean', {
            value: `${decimal(mean, 0)} ${unitName(zone.machine?.speed?.unit ?? null)}`,
          }),
      day.stops.length === 0
        ? null
        : counted(
            threshold === null ? 'scr13_day.notes.stopped' : 'scr13_day.notes.fell',
            day.stops.length,
            { threshold: threshold ?? '' },
          ),
    ].filter((hint) => hint !== null);
    // En marcha en todos los minutos recibidos: si `running_ms` no llega al total es por los que
    // llegaron a medias (el nodo cortó y volvió), no porque la máquina parara.
    const throughout =
      day.running.reduce((sum, { from, to }) => sum + to - from, 0) >= totals.minutes_received;
    const stopped = day.stops.reduce((sum, stop) => sum + stop.duration_ms, 0);
    const running =
      totals.running_ms === 0
        ? text('scr13_day.notes.running_none')
        : totals.running_ms >= received - MINUTE || (throughout && !zone.single_occupancy)
          ? stopped === 0
            ? text('scr13_day.notes.running_all')
            : fill('scr13_day.notes.running_but', { stopped: duration(stopped) })
          : fill('scr13_day.notes.running_part', {
              running: longDuration(totals.running_ms),
              received: longDuration(received),
            });
    add('running', false, running, hints.length === 0 ? null : hints.join(' '));
  }
  if (counts.pending > 0)
    add(
      'pending',
      true,
      counted('scr13_day.notes.pending', counts.pending),
      text('scr13_day.notes.pending_hint'),
    );
  const excluded = (['false_alarm', 'authorized'] as const)
    .filter((state) => counts[state] > 0)
    .map((state) => counted(`scr13_day.count.${state}`, counts[state]));
  if (excluded.length > 0)
    add(
      'excluded',
      false,
      fill('scr13_day.notes.excluded', { list: conjunction(excluded) }),
      text('scr13_day.notes.excluded_hint'),
    );
  if (missing(totals) > 0)
    add(
      'gaps',
      true,
      fill('scr13_day.notes.gaps', { missing: longDuration(missing(totals) * MINUTE) }),
      text('scr13_day.notes.gaps_hint'),
    );
  if (totals.stopped_presence_ms > 0)
    add(
      'stopped_presence',
      false,
      fill(
        threshold === null
          ? 'scr13_day.notes.stopped_presence_plain'
          : 'scr13_day.notes.stopped_presence',
        { duration: duration(totals.stopped_presence_ms), threshold: threshold ?? '' },
      ),
      text('scr13_day.notes.stopped_presence_hint'),
    );
  for (const on of [false, true]) {
    const names = stillSignals(entry, on);
    if (names.length > 0)
      add(
        on ? 'signals_on' : 'signals_off',
        !on,
        counted('scr13_day.notes.signals', names.length, { names: conjunction(names) }),
        counted(on ? 'scr13_day.notes.signals_on' : 'scr13_day.notes.signals_off', names.length),
      );
  }
  return notes;
}

export function Notes({ entry }: { readonly entry: ZoneDay }): ReactNode {
  return (
    <section className={styles.card} aria-labelledby="scr13-notes" data-part="notes">
      <h2 id="scr13-notes">{text('scr13_day.notes.title')}</h2>
      <ul className={styles.notes}>
        {notesOf(entry).map((note) => (
          <li key={note.id} data-note={note.id} data-warns={note.warns}>
            <span aria-hidden="true">{note.warns ? '⚠' : '✓'}</span>
            <div>
              {note.warns && (
                <span className={styles.hidden}>{text('scr13_day.notes.warning')}: </span>
              )}
              {note.title}
              {note.hint !== null && <small>{note.hint}</small>}
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Table({
  caption,
  head,
  rows,
}: {
  readonly caption: string;
  readonly head: readonly string[];
  readonly rows: readonly (readonly string[])[];
}): ReactNode {
  return (
    <table className={styles.table}>
      <caption>{caption}</caption>
      <thead>
        <tr>
          {head.map((cell) => (
            <th key={cell} scope="col">
              {cell}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.length === 0 && (
          <tr>
            <td colSpan={head.length}>{text('scr13_day.tables.none')}</td>
          </tr>
        )}
        {rows.map((cells, index) => (
          <tr key={index}>
            {cells.map((cell, column) =>
              column === 0 ? (
                <th key={column} scope="row">
                  {cell}
                </th>
              ) : (
                <td key={column}>{cell}</td>
              ),
            )}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Tables({ children }: { readonly children: ReactNode }): ReactNode {
  return (
    <details className={styles.tables} data-part="tables">
      <summary>{text('scr13_day.tables.show')}</summary>
      <ScrollBox label={text('scr13_day.tables.show')} className={styles.card}>
        {children}
      </ScrollBox>
    </details>
  );
}

/** Lo medido en una hora, o «Sin dato»: un cero diría que se miró y no hubo nada. */
const hourValue = (
  hour: { readonly minutes_received: number } | undefined,
  measured: string,
): string =>
  hour === undefined || hour.minutes_received === 0 ? text('scr13_day.no_data') : measured;

const hourText = (hour: number) => `${String(hour).padStart(2, '0')}:00`;

/** Todo lo que dibuja el gráfico del día, en tablas. */
export function DayTables({ entry }: { readonly entry: ZoneDay }): ReactNode {
  const { zone, day } = entry;
  const time = (offset: number) => clockAt(day.start, offset, zone.timezone);
  const edge = (offset: number) => edgeAt(day.start, offset, day.minutes, zone.timezone);
  const span = (what: string, { from, to }: MeasuredSpan) => ({
    from,
    cells: [what, time(from), edge(to)],
  });
  const events = [
    ...day.gaps.map((gap) => span(text('scr13_day.no_data'), gap)),
    ...day.stops.map((stop) => ({
      from: stop.at,
      cells: [text('scr13_day.tables.fell'), time(stop.at), duration(stop.duration_ms)],
    })),
    ...movingGuards(zone, day).flatMap((signal) =>
      signal.active.map((active) => span(signal.name, active)),
    ),
  ].sort((a, b) => a.from - b.from);
  return (
    <Tables>
      <Table
        caption={text('scr13_day.tables.moments')}
        head={['time', 'exposure', 'entries', 'state'].map((key) =>
          text(`scr13_day.tables.${key}`),
        )}
        rows={day.moments.map((moment) => [
          time(moment.from),
          duration(moment.measured_ms),
          decimal(moment.entries, 0),
          stateName(moment.state),
        ])}
      />
      <Table
        caption={text('scr13_day.tables.hours')}
        head={['time', 'received', 'running', 'exposure'].map((key) =>
          text(`scr13_day.tables.${key}`),
        )}
        rows={day.hours.map((hour) => [
          hourText(hour.hour),
          fill('scr13_day.tables.received_of', {
            received: hour.minutes_received,
            expected: hour.minutes_expected,
          }),
          hourValue(hour, longDuration(hour.running_ms)),
          hourValue(hour, duration(hour.exposure_ms)),
        ])}
      />
      <Table
        caption={text('scr13_day.tables.cuts')}
        head={['what', 'from', 'to'].map((key) => text(`scr13_day.tables.${key}`))}
        rows={events.map((event) => event.cells)}
      />
    </Tables>
  );
}

/** El gráfico de las zonas, en una tabla por hora. */
export function ZonesTable({ zones }: { readonly zones: readonly ZoneDay[] }): ReactNode {
  const hours = [...new Set(zones.flatMap(({ day }) => day.hours.map((hour) => hour.hour)))].sort(
    (a, b) => a - b,
  );
  return (
    <Tables>
      <Table
        caption={text('scr13_day.tables.zones')}
        head={[text('scr13_day.tables.time'), ...zones.map(({ name }) => name)]}
        rows={hours.map((hour) => [
          hourText(hour),
          ...zones.map(({ day }) => {
            const found = day.hours.find((each) => each.hour === hour);
            return hourValue(found, duration(found?.exposure_ms ?? 0));
          }),
        ])}
      />
    </Tables>
  );
}
