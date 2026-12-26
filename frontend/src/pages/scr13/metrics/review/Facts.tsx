/**
 * Lo que ya se sabe del momento de la observación, de la lectura del día: cuatro datos y los veinte
 * minutos de antes y de después. En una zona unipersonal, nada más fino que su ventana (BR-LAZ-06).
 */
import { useId, type ReactNode } from 'react';

import { figureOf } from '@/pages/shared/inZone';
import { text } from '@/texts';
import { Hatch, useChartWidth } from '../chart';
import { Table, Tables } from '../Details';
import { clockAt, counted, decimal, fill, unitName } from '../format';
import { duration } from '@/texts/duration';
import { stateName } from '../marks';
import metrics from '../metrics.module.css';
import type { ZoneDay } from '../phrases';
import styles from './review.module.css';

const REACH = 20;
const MINUTE = 60_000;
const UNKNOWN = '—';

export interface FactsProps {
  readonly entry: ZoneDay;
  /** La posición de la observación en las del día. */
  readonly index: number;
}

/** La velocidad media del tramo en que empezó, o `null` sin lectura. */
function speedAt({ zone, day }: ZoneDay, at: number): string | null {
  if (day.speed === null) return null;
  const value = day.speed.values[Math.floor((at - day.speed.start) / day.speed.step_minutes)];
  return value == null
    ? null
    : `${decimal(value, 0)} ${unitName(zone.machine?.speed?.unit ?? null)}`.trim();
}

export function Facts({ entry, index }: FactsProps): ReactNode {
  const { zone, day } = entry;
  const observation = day.observations[index];
  if (observation === undefined) return null;
  const { at } = observation;
  const own = day.presence.filter((point) => point.observation === index);
  const entries = own.reduce((sum, point) => sum + point.entries, 0);
  // Dos en el mismo minuto: lo medido en él está en una de las dos.
  const shared =
    own.length === 0 && day.presence.some((point) => point.at === at && point.observation !== null);
  const others = day.presence.some(
    (point) =>
      point.observation !== index &&
      point.state !== 'controlled' &&
      Math.abs(point.at - at) <= REACH,
  );
  const speed = [speedAt(entry, at) ?? UNKNOWN, 'speed'] as const;
  // La exposición de la observación es su tiempo en zona (R-EXP-8, D7); lo visto en marcha va
  // aparte y con su nombre (R-EXP-11). En una zona unipersonal, ninguna de las dos (R-EXP-9).
  const figure = figureOf(observation, zone.single_occupancy);
  const seen = observation.exposure_ms ?? 0;
  const facts: readonly (readonly [string, string])[] = zone.single_occupancy
    ? [speed]
    : [
        [figure.value ?? UNKNOWN, 'exposure'],
        [seen === 0 ? UNKNOWN : duration(seen), 'seen'],
        [entries === 0 ? UNKNOWN : counted('scr13_review.fact.times', entries), 'entries'],
        speed,
        [text(others ? 'scr13_review.fact.yes' : 'scr13_review.fact.no'), 'more'],
      ];
  return (
    <>
      <dl className={styles.facts}>
        {facts.map(([value, name]) => (
          <div key={name} data-fact={name}>
            <dt>{text(`scr13_review.fact.${name}`)}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {figure.notes.length > 0 && (
        <p className={metrics.muted} data-part="in_zone_notes">
          {figure.notes.join(' · ')}
        </p>
      )}
      {shared && !zone.single_occupancy && (
        <p className={metrics.muted} data-part="shared_minute">
          {text('scr13_review.fact.shared')}
        </p>
      )}
      {zone.single_occupancy ? (
        <p className={metrics.muted} data-part="single">
          {fill('scr13_review.fact.single', {
            window: duration(zone.aggregation_minutes * MINUTE),
          })}
        </p>
      ) : (
        <details data-part="around_fold">
          <summary>{text('scr13_steps.around')}</summary>
          <Around entry={entry} index={index} at={at} />
        </details>
      )}
    </>
  );
}

const HEIGHT = 104;
const BASE = HEIGHT - 22;

function Around({ entry, index, at }: FactsProps & { readonly at: number }): ReactNode {
  const hatch = useId();
  const { box, width } = useChartWidth(600, 280);
  const { zone, day } = entry;
  const from = Math.max(0, at - REACH);
  const to = Math.min(day.minutes, at + REACH);
  const x = (minute: number) => ((minute - from) / (to - from)) * width;
  const points = day.presence.filter((point) => point.at >= from && point.at < to);
  const highest = Math.max(20_000, ...points.map((point) => point.measured_ms));
  // Solo uno lleva su cifra, aunque varios midan lo mismo (una larga llena cada minuto).
  const own = points.filter((point) => point.observation === index);
  const peak = Math.max(0, ...own.map((point) => point.measured_ms));
  const tallest = own.find((point) => point.measured_ms === peak);
  const time = (minute: number) => clockAt(day.start, minute, zone.timezone);
  const first = Math.ceil(from / 10) * 10;
  const ticks = Array.from({ length: Math.ceil((to - first) / 10) }, (_, n) => first + n * 10);
  const unknown = [
    ...day.gaps,
    ...(day.elapsed_minutes < to ? [{ from: day.elapsed_minutes, to }] : []),
  ].filter((gap) => gap.to > from && gap.from < to);
  return (
    <>
      <p className={metrics.muted}>{text('scr13_review.around')}</p>
      <div ref={box}>
        <svg
          className={`${metrics.chart ?? ''} ${styles.around ?? ''}`}
          viewBox={`0 0 ${String(width)} ${String(HEIGHT)}`}
          role="img"
          aria-label={text('scr13_review.around.label')}
          data-part="around"
        >
          <Hatch id={hatch} />
          {unknown.map((gap) => {
            const left = x(Math.max(from, gap.from));
            return (
              <rect
                key={gap.from}
                data-part="gap"
                x={left}
                y={8}
                width={x(Math.min(to, gap.to)) - left}
                height={BASE - 8}
                fill={`url(#${hatch})`}
              />
            );
          })}
          <line className={metrics.axis} x1={0} x2={width} y1={BASE} y2={BASE} />
          {points.map((point) => {
            const tall = Math.max(2, (point.measured_ms / highest) * (BASE - 22));
            const mine = point.observation === index;
            return (
              <g key={`${String(point.at)}:${point.state}`}>
                <rect
                  className={metrics.bar}
                  data-state={point.state}
                  data-mine={mine}
                  opacity={mine ? 1 : 0.35}
                  x={x(point.at) + 1}
                  y={BASE - tall}
                  width={Math.min(14, width / (to - from) - 2)}
                  height={tall}
                  rx={2}
                />
                {point === tallest && (
                  <text
                    className={metrics.strong}
                    x={x(point.at) + 8}
                    y={BASE - tall - 5}
                    textAnchor="middle"
                  >
                    {duration(point.measured_ms)}
                  </text>
                )}
              </g>
            );
          })}
          {ticks.map((minute) => (
            <text
              key={minute}
              x={x(minute)}
              y={HEIGHT - 5}
              textAnchor={x(minute) < 20 ? 'start' : x(minute) > width - 20 ? 'end' : 'middle'}
            >
              {time(minute)}
            </text>
          ))}
        </svg>
      </div>
      <Tables>
        <Table
          caption={text('scr13_review.around')}
          head={[
            text('scr13_day.tables.time'),
            text('scr13_review.around.seconds'),
            text('scr13_day.tables.entries'),
            text('scr13_day.tables.state'),
          ]}
          rows={[
            ...points.map((point) => ({
              at: point.at,
              cells: [
                time(point.at),
                duration(point.measured_ms),
                decimal(point.entries, 0),
                point.observation === index
                  ? `${stateName(point.state)} · ${text('scr13_review.around.this')}`
                  : stateName(point.state),
              ],
            })),
            ...unknown.map((gap) => ({
              at: gap.from,
              cells: [
                `${time(Math.max(from, gap.from))}–${time(Math.min(to, gap.to))}`,
                text('scr13_day.no_data'),
                UNKNOWN,
                UNKNOWN,
              ],
            })),
          ]
            .sort((a, b) => a.at - b.at)
            .map((row) => row.cells)}
        />
      </Tables>
    </>
  );
}
