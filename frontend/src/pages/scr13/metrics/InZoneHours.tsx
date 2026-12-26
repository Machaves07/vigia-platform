/**
 * La exposición del día por hora (A-154, E6; D3, D6): las horas de pared que da el servidor
 * (`in_zone.hours`), cada una con lo confirmado y lo por revisar apilados y el riesgo controlado
 * encima, con su color, que **no suma**: la cifra de cada hora es lo que suma (`counted_ms`). Las
 * horas suman el día, porque el servidor reparte cada rato por el instante en que pasó.
 *
 * En una zona unipersonal (R-EXP-9, D4) no hay horas: solo las sumas de sus ventanas cerradas
 * (`in_zone.windows`), y ninguna cifra por observación. Sin cifras, por qué.
 */
import type { ReactNode } from 'react';

import { countedOf, inZoneValue, missingHint } from '@/pages/shared/inZone';
import type { MeasuredInZoneSpan } from '@/ports/scr13Measured';
import { ScrollBox } from '@/pages/scr13/shared/ScrollBox';
import { text } from '@/texts';
import { duration } from '@/texts/duration';

import { Table, Tables } from './Details';
import { clockAt, edgeAt, fill } from './format';
import { stateName, StateIcon } from './marks';
import type { ZoneDay } from './phrases';
import styles from './metrics.module.css';
import own from './inZone.module.css';

const STACK = ['confirmed', 'pending', 'controlled'] as const;
const hourText = (hour: number) => `${String(hour).padStart(2, '0')}:00`;

interface Part {
  readonly confirmed_ms: number;
  readonly pending_ms: number;
  readonly controlled_ms: number;
  readonly counted_ms: number;
}

const tallOf = (part: Part) => part.confirmed_ms + part.pending_ms + part.controlled_ms;
const MS = {
  confirmed: 'confirmed_ms',
  pending: 'pending_ms',
  controlled: 'controlled_ms',
} as const;

/** Las cifras de una hora o una ventana, en las columnas de su tabla. */
function cells(part: Part | undefined): string[] {
  if (part === undefined) return [duration(0), '', ''];
  return [
    duration(part.counted_ms),
    part.pending_ms > 0 ? duration(part.pending_ms) : '',
    part.controlled_ms > 0 ? duration(part.controlled_ms) : '',
  ];
}

function Legend(): ReactNode {
  return (
    <ul className={styles.legend}>
      {STACK.map((state) => (
        <li key={state}>
          <StateIcon state={state} />
          {state === 'controlled'
            ? fill('scr13_day.excluded', { state: stateName(state) })
            : stateName(state)}
        </li>
      ))}
    </ul>
  );
}

function Windows({ entry }: { readonly entry: ZoneDay }): ReactNode {
  const { zone, day } = entry;
  const windows: readonly MeasuredInZoneSpan[] = day.in_zone?.windows ?? [];
  // Una ventana puede acabar al día siguiente: su hora es la del reloj, salvo la medianoche justa.
  const edge = (offset: number) =>
    offset === day.minutes
      ? edgeAt(day.start, offset, day.minutes, zone.timezone)
      : clockAt(day.start, offset, zone.timezone);
  const name = (span: MeasuredInZoneSpan) => `${edge(span.from)}–${edge(span.to)}`;
  return (
    <>
      <p className={styles.muted}>
        {fill('scr13_day.in_zone.windows_hint', {
          window: duration(zone.aggregation_minutes * 60_000),
        })}
      </p>
      {windows.length === 0 ? (
        <p data-part="in_zone_windows_none">{text('scr13_day.in_zone.windows_none')}</p>
      ) : (
        <ul className={own.windows} data-part="in_zone_windows">
          {windows.map((span) => (
            <li key={span.from} data-part="in_zone_window" data-from={span.from}>
              <b>{name(span)}</b>{' '}
              <span data-part="in_zone_window_value">{duration(span.counted_ms)}</span>
              {span.controlled_ms > 0 && (
                <small>
                  {' · '}
                  {fill('scr13_day.excluded', { state: stateName('controlled') })}{' '}
                  {duration(span.controlled_ms)}
                </small>
              )}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function Hours({ entry }: { readonly entry: ZoneDay }): ReactNode {
  const hours = entry.day.in_zone?.hours ?? [];
  const byHour = new Map(hours.map((hour) => [hour.hour, hour]));
  const top = Math.max(1, ...hours.map(tallOf));
  const columns = { gridTemplateColumns: 'repeat(24, minmax(1.5rem, 1fr))' };
  return (
    <>
      <ScrollBox label={text('scr13_day.in_zone.hours_box')} className={own.scroll}>
        <div className={own.strip}>
          <ol className={own.hours} style={columns} aria-hidden="true">
            {Array.from({ length: 24 }, (_, index) => {
              const hour = byHour.get(index);
              return (
                <li
                  key={index}
                  className={own.cell}
                  data-part="in_zone_hour"
                  data-hour={index}
                  data-counted={hour?.counted_ms ?? 0}
                >
                  {hour !== undefined && hour.counted_ms > 0 && (
                    <span className={own.value}>{duration(hour.counted_ms)}</span>
                  )}
                  {hour !== undefined &&
                    [...STACK].reverse().map((state) =>
                      hour[MS[state]] > 0 ? (
                        <span
                          key={state}
                          className={own.bar}
                          data-state={state}
                          style={{
                            height: `${String(Math.max(3, (hour[MS[state]] / top) * 100))}%`,
                          }}
                        />
                      ) : null,
                    )}
                </li>
              );
            })}
          </ol>
          <div className={own.axis} style={columns} aria-hidden="true">
            {Array.from({ length: 24 }, (_, hour) => (
              <span key={hour}>{String(hour).padStart(2, '0')}</span>
            ))}
          </div>
        </div>
      </ScrollBox>
      <Tables>
        <Table
          caption={text('scr13_day.in_zone.hours_table')}
          head={[
            text('scr13_day.tables.time'),
            text('common.in_zone.title'),
            stateName('pending'),
            fill('scr13_day.excluded', { state: stateName('controlled') }),
          ]}
          rows={hours.map((hour) => [hourText(hour.hour), ...cells(hour)])}
        />
      </Tables>
    </>
  );
}

export function InZoneHours({ entry }: { readonly entry: ZoneDay }): ReactNode {
  const { zone, day } = entry;
  if (day.totals.minutes_received === 0) return null;
  const figures = countedOf(day.in_zone);
  const single = zone.single_occupancy;
  return (
    <section className={styles.card} aria-labelledby="scr13-in-zone" data-part="in_zone_hours">
      <div className={styles.head}>
        <div>
          <h2 id="scr13-in-zone">
            {text(single ? 'scr13_day.in_zone.windows_title' : 'scr13_day.in_zone.hours_title')}
          </h2>
          {!single && figures !== null && (
            <p className={styles.muted}>{text('scr13_day.in_zone.hours_hint')}</p>
          )}
        </div>
        {figures !== null && <Legend />}
      </div>
      {figures === null ? (
        <p data-part="in_zone_missing" data-status={day.in_zone?.status ?? 'unavailable'}>
          <b>{inZoneValue(day.in_zone)}</b> {missingHint(day.in_zone)}
        </p>
      ) : single ? (
        <Windows entry={entry} />
      ) : (
        <Hours entry={entry} />
      )}
    </section>
  );
}
