/**
 * El mismo día en las zonas de un nodo, una fila por zona y todas en la misma escala (A-139), con
 * la marcha de la máquina debajo. Tocar una marca abre su observación; tocar la fila, la zona.
 */
import { memo, useId, useState, type ReactNode } from 'react';

import type { MeasuredObservation } from '@/ports/scr13Measured';
import { text } from '@/texts';
import {
  axisValue,
  ceiling,
  Hatch,
  highestOf,
  Hours,
  LEFT,
  nearestMoment,
  peakOf,
  PresenceBars,
  RIGHT,
  scaleOf,
  Surface,
  Tip,
  Unknown,
  useChartWidth,
  type Pointer,
  type Scale,
} from './chart';
import { inZoneValue, ratioValue, seenRunningText } from '@/pages/shared/inZone';
import { clockAt, fill } from './format';
import { Mark, stateName } from './marks';
import type { ZoneDay } from './phrases';
import styles from './metrics.module.css';

const TOP = 20;
const ROW = 84;

const rowBase = (index: number) => TOP + ROW * (index + 1) - 4;

/** El nombre de la zona, que no invada el gráfico. */
function short(name: string): string {
  return name.length > 17 ? `${name.slice(0, 16).trimEnd()}…` : name;
}

const Layer = memo(function Layer({
  zones,
  scale,
  machineAt,
}: {
  readonly zones: readonly ZoneDay[];
  readonly scale: Scale;
  readonly machineAt: number;
}): ReactNode {
  const hatch = useId();
  const reference = zones[0];
  if (reference === undefined) return null;
  const { x } = scale;
  const step = Math.max(...zones.map(({ zone }) => zone.aggregation_minutes));
  const highest = ceiling(
    zones.map(({ day }) => highestOf(day)),
    step,
  );
  const tall = (ms: number) => (ms / highest) * (ROW - 22);
  // La marcha se ve una vez: la de la zona que más tiempo la midió, como en el porcentaje.
  const machine = zones.reduce((best, each) =>
    each.day.totals.running_ms > best.day.totals.running_ms ? each : best,
  );
  return (
    <>
      <Hatch id={hatch} />
      <Hours
        day={reference.day}
        timeZone={reference.zone.timezone}
        scale={scale}
        top={TOP}
        bottom={machineAt + 18}
      />
      {zones.map(({ zone, day, name }, index) => {
        const base = rowBase(index);
        return (
          <g key={zone.zone_id} data-part="zone_row">
            <Unknown
              day={day}
              scale={scale}
              top={base - ROW + 4}
              bottom={base}
              labelAt={base - ROW / 2 + 4}
              hatch={hatch}
            />
            <text className={styles.zoneName} x={0} y={base - ROW + 34}>
              {short(name)}
            </text>
            <text x={0} y={base - ROW + 52} data-part="zone_row_in_zone">
              {inZoneValue(day.in_zone)}
            </text>
            <line
              className={styles.gridline}
              x1={LEFT}
              x2={scale.width - RIGHT}
              y1={base - tall(highest)}
              y2={base - tall(highest)}
            />
            <text x={LEFT - 6} y={base - tall(highest) - 4} textAnchor="end">
              {axisValue(highest)}
            </text>
            <line className={styles.axis} x1={LEFT} x2={scale.width - RIGHT} y1={base} y2={base} />
            <PresenceBars
              day={day}
              scale={scale}
              base={base}
              height={tall}
              step={zone.aggregation_minutes}
            />
            {day.observations.map((each, position) =>
              each.state === 'controlled' ? null : (
                <Mark
                  key={position}
                  state={each.state}
                  x={x(each.at + (zone.single_occupancy ? zone.aggregation_minutes / 2 : 0)) + 0.5}
                  y={Math.max(base - ROW + 14, base - tall(peakOf(day, position)) - 9)}
                  size={4}
                />
              ),
            )}
          </g>
        );
      })}
      <text className={styles.strong} x={0} y={machineAt + 12}>
        {text('scr13_day.chart.machine')}
      </text>
      <text x={56} y={machineAt + 12}>
        {text('scr13_day.chart.running')}
      </text>
      {machine.day.running.map((span) => (
        <rect
          key={span.from}
          className={styles.running}
          x={x(span.from)}
          y={machineAt + 2}
          width={Math.max(1.5, x(span.to) - x(span.from))}
          height={12}
          rx={2}
        />
      ))}
      {machine.day.stops.map((stop) => (
        <rect
          key={stop.at}
          className={styles.halt}
          x={x(stop.at) - 1}
          y={machineAt}
          width={4}
          height={16}
        />
      ))}
    </>
  );
});

export function ZonesChart({
  zones,
  onZone,
  onOpen,
}: {
  readonly zones: readonly ZoneDay[];
  readonly onZone: (zoneId: string) => void;
  readonly onOpen: ((zoneId: string, observation: MeasuredObservation) => void) | undefined;
}): ReactNode {
  const { box, width } = useChartWidth();
  const [pointed, setPointed] = useState<{
    readonly index: number;
    readonly pointer: Pointer;
  } | null>(null);
  const minutes = zones[0]?.day.minutes ?? 1440;
  const scale = scaleOf(width, minutes);
  const machineAt = TOP + ROW * zones.length + 12;
  const height = machineAt + 44;
  const pointedZone = pointed === null ? undefined : zones[pointed.index];
  const observationAt = (entry: ZoneDay, minute: number) => {
    const index = nearestMoment(entry.day.moments, minute)?.observation;
    const found = index == null ? undefined : entry.day.observations[index];
    return found?.finding_state_id == null || onOpen === undefined ? undefined : found;
  };
  const tip = () => {
    if (pointed === null || pointedZone === undefined) return null;
    const { zone, day, name } = pointedZone;
    const moment = nearestMoment(day.moments, pointed.pointer.minute);
    if (moment === null)
      return {
        title: name,
        lines: [
          fill('scr13_day.chart.zone_summary', {
            duration: inZoneValue(day.in_zone),
            percent: ratioValue(day.in_zone) ?? '—',
          }),
          seenRunningText(day.totals.seen_running_ms),
          text('scr13_day.chart.open_zone'),
        ],
      };
    const opens = observationAt(pointedZone, pointed.pointer.minute) !== undefined;
    return {
      title: `${name}, ${clockAt(day.start, moment.from, zone.timezone)}`,
      lines: [
        `${seenRunningText(moment.measured_ms)} · ${stateName(moment.state)}`,
        text(
          !opens
            ? 'scr13_day.chart.open_zone'
            : moment.state === 'pending'
              ? 'scr13_day.chart.open_pending'
              : 'scr13_day.chart.open',
        ),
      ],
    };
  };
  const shown = tip();
  return (
    <div className={styles.scroller} ref={box}>
      <div className={styles.canvas} style={{ width, height }}>
        <svg
          className={styles.chart}
          viewBox={`0 0 ${String(width)} ${String(height)}`}
          width={width}
          height={height}
          role="img"
          aria-label={text('scr13_day.chart.zones_label')}
        >
          <Layer zones={zones} scale={scale} machineAt={machineAt} />
        </svg>
        {zones.map((entry, index) => (
          <Surface
            key={entry.zone.zone_id}
            scale={scale}
            minutes={minutes}
            top={rowBase(index) - ROW + 4}
            height={ROW - 2}
            wide
            onMove={(pointer) => {
              setPointed({ index, pointer });
            }}
            onLeave={() => {
              setPointed(null);
            }}
            onPick={(minute) => {
              const found = observationAt(entry, minute);
              if (found === undefined) onZone(entry.zone.zone_id);
              else onOpen?.(entry.zone.zone_id, found);
            }}
          />
        ))}
      </div>
      {pointed !== null && shown !== null && <Tip pointer={pointed.pointer} {...shown} />}
    </div>
  );
}
