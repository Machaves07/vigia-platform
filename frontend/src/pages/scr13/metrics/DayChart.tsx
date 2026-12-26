/**
 * La línea del día de una zona (A-139): personas dentro con la máquina en marcha, observaciones,
 * velocidad, bajadas y señales de resguardo a lo largo de las 24 horas, con los minutos sin dato.
 *
 * Enlazada con la lista en los dos sentidos: lo que señala el puntero se marca en la lista y lo que
 * señala la lista se enmarca aquí, y la línea oscura es el tramo que la lista tiene a la vista.
 */
import { memo, useId, useState, type ReactNode } from 'react';

import { signalName } from '@/pages/scr13/shared/signalName';
import type {
  MeasuredDay,
  MeasuredObservation,
  MeasuredSignal,
  MeasuredSpan,
  MeasuredZone,
} from '@/ports/scr13Measured';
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
import { countedOf, figureOf, inZoneValue, seenRunningText } from '@/pages/shared/inZone';
import { clockAt, conjunction, counted, decimal, edgeAt, fill, unitName } from './format';
import { duration } from '@/texts/duration';
import { Mark, stateName } from './marks';
import styles from './metrics.module.css';

const PEOPLE = 44;
const PEOPLE_HEIGHT = 120;
const BASE = PEOPLE + PEOPLE_HEIGHT;
const MACHINE = BASE + 22;
const MACHINE_HEIGHT = 44;
const MACHINE_BASE = MACHINE + MACHINE_HEIGHT;
const SIGNALS = MACHINE_BASE + 20;
const SIGNAL_HEIGHT = 30;
/** Con varias bajadas, su rótulo va en una línea propia debajo de las marcas. */
const STOPS_HEIGHT = 18;
const LETTER = 6.6;
const MOST_TIMES = 5;
const NARROW_BAND = 92;

export type Span = readonly [number, number];

/**
 * ¿Marcó la señal lo mismo en todo lo que tiene lectura? `changes` solo cuenta los pasos entre dos
 * lecturas válidas seguidas: si se movió durante un corte, vale cero y aun así se movió.
 */
export function isStill({ changes, asserted_ms, valid_ms }: MeasuredSignal): boolean {
  return changes === 0 && (asserted_ms === 0 || asserted_ms === valid_ms);
}

/** Las señales de resguardo que dicen algo en el gráfico: las que se movieron ese día. */
export function movingGuards(zone: MeasuredZone, day: MeasuredDay) {
  return zone.signals
    .filter((signal) => signal.role === 'guard')
    .flatMap((signal) => {
      const found = day.signals?.find((each) => each.signal_code === signal.signal_code);
      return found === undefined || isStill(found)
        ? []
        : [{ ...found, name: signalName(signal.description_es, signal.signal_code) }];
    });
}

/** Dónde empiezan las señales: más abajo si las bajadas necesitan su línea. */
const signalsTop = (day: MeasuredDay) => SIGNALS + (day.stops.length > 1 ? STOPS_HEIGHT : 0);

/** El umbral de marcha con su unidad («100 m/min»), o `null` si la señal no sale de una lectura. */
export function thresholdText(zone: MeasuredZone): string | null {
  const threshold = zone.machine?.threshold ?? null;
  return threshold === null
    ? null
    : `${decimal(threshold)} ${unitName(zone.machine?.unit ?? null)}`.trim();
}

/** ¿Llegó algún minuto de este tramo? Sin ninguno, no se dice que midió cero. */
function hasData(day: MeasuredDay, { from, to }: MeasuredSpan): boolean {
  const end = Math.min(to, day.elapsed_minutes);
  const lost = day.gaps.reduce(
    (sum, gap) => sum + Math.max(0, Math.min(gap.to, end) - Math.max(gap.from, from)),
    0,
  );
  return end - from > lost;
}

/**
 * La exposición de una franja (A-154, E6): lo que suma en ella según la serie (`in_zone.bands`),
 * las mismas franjas que suman el día. Sin cifras del día, por qué; en una zona unipersonal (sin
 * franjas, R-EXP-9) o sin ningún minuto recibido en la franja, «—».
 */
function bandValue(day: MeasuredDay, band: MeasuredSpan): string {
  if (!hasData(day, band)) return '—';
  if (countedOf(day.in_zone) === null) return inZoneValue(day.in_zone);
  const found = day.in_zone?.bands.find((each) => each.from === band.from && each.to === band.to);
  return found === undefined ? '—' : duration(found.counted_ms);
}

/** Un rótulo en dos líneas como mucho, que quepa a la izquierda del gráfico. */
function twoLines(value: string): readonly string[] {
  const lines = [''];
  for (const word of value.split(' ')) {
    const last = lines[lines.length - 1] ?? '';
    if (last === '' || last.length + word.length < 18)
      lines[lines.length - 1] = `${last} ${word}`.trim();
    else lines.push(word);
  }
  return lines.length > 2 ? [lines[0] ?? '', `${lines[1] ?? ''}…`] : lines;
}

function Machine({
  zone,
  day,
  scale,
}: {
  readonly zone: MeasuredZone;
  readonly day: MeasuredDay;
  readonly scale: Scale;
}): ReactNode {
  const { x } = scale;
  const speed = day.speed;
  const unit = unitName(zone.machine?.speed?.unit ?? null);
  const top = Math.max(zone.machine?.speed?.maximum ?? 0, ...(speed?.values ?? []).map(Number), 1);
  const y = (value: number) => MACHINE_BASE - (value / top) * MACHINE_HEIGHT;
  const lines: string[] = [];
  const areas: string[] = [];
  let run: string[] = [];
  const close = () => {
    const first = run[0]?.split(' ')[0];
    const last = run.at(-1)?.split(' ')[0];
    if (first !== undefined && last !== undefined) {
      const path = run.join('L');
      lines.push(`M${path}`);
      areas.push(`M${first} ${String(MACHINE_BASE)}L${path}L${last} ${String(MACHINE_BASE)}Z`);
    }
    run = [];
  };
  speed?.values.forEach((value, index) => {
    if (value === null) {
      close();
      return;
    }
    const at = speed.start + (index + 0.5) * speed.step_minutes;
    run.push(`${x(at).toFixed(1)} ${y(value).toFixed(1)}`);
  });
  close();
  const stop = day.stops[0];
  const once = day.stops.length === 1;
  const threshold = thresholdText(zone);
  const stopText = () => {
    if (stop === undefined) return '';
    const key = `scr13_day.chart.${threshold === null ? 'stopped' : 'fell'}_${once ? 'once' : 'other'}`;
    const times = day.stops.map((each) => clockAt(day.start, each.at, zone.timezone));
    const all = fill(key, {
      threshold: threshold ?? '',
      time: clockAt(day.start, stop.at, zone.timezone),
      duration: duration(stop.duration_ms),
      count: day.stops.length,
    });
    return once || times.length > MOST_TIMES ? all : `${all}: ${conjunction(times)}`;
  };
  const late = stop !== undefined && x(stop.at) > scale.width - 300;
  return (
    <g data-part="machine">
      <text className={styles.strong} x={0} y={MACHINE + 12}>
        {text('scr13_day.chart.machine')}
      </text>
      <text x={0} y={MACHINE + 28}>
        {speed === null ? text('scr13_day.chart.running') : unit}
      </text>
      {speed === null ? (
        day.running.map((span) => (
          <rect
            key={span.from}
            className={styles.running}
            x={x(span.from)}
            y={MACHINE_BASE - 16}
            width={Math.max(1.5, x(span.to) - x(span.from))}
            height={12}
            rx={2}
          />
        ))
      ) : (
        <>
          <text x={LEFT - 6} y={MACHINE + 9} textAnchor="end">
            {decimal(top, 0)}
          </text>
          <text x={LEFT - 6} y={MACHINE_BASE + 3} textAnchor="end">
            0
          </text>
          <path className={styles.speedArea} d={areas.join('')} />
          <path className={styles.speedLine} d={lines.join('')} />
        </>
      )}
      <line
        className={styles.axis}
        x1={LEFT}
        x2={scale.width - RIGHT}
        y1={MACHINE_BASE}
        y2={MACHINE_BASE}
      />
      {day.stops.map((each) => (
        <path
          key={each.at}
          className={styles.stop}
          d={`M${String(x(each.at))} ${String(MACHINE_BASE + 3)}l5 8h-10z`}
        />
      ))}
      {stop !== undefined && once && (
        <text
          className={`${styles.strong ?? ''} ${styles.halo ?? ''}`}
          x={x(stop.at) + (late ? -9 : 9)}
          y={MACHINE_BASE + 13}
          textAnchor={late ? 'end' : 'start'}
          data-part="stops"
        >
          {stopText()}
        </text>
      )}
      {day.stops.length > 1 && (
        <>
          {/* Sobre blanco: los cortes pasan por detrás. */}
          <rect
            className={styles.paper}
            x={LEFT}
            y={MACHINE_BASE + 14}
            width={Math.min(scale.width - RIGHT - LEFT, stopText().length * LETTER + 8)}
            height={STOPS_HEIGHT - 1}
          />
          <text className={styles.strong} x={LEFT + 4} y={MACHINE_BASE + 27} data-part="stops">
            {stopText()}
          </text>
        </>
      )}
    </g>
  );
}

interface LayerProps {
  readonly zone: MeasuredZone;
  readonly day: MeasuredDay;
  readonly scale: Scale;
  readonly bottom: number;
}

/** Lo que no cambia al mover el puntero. */
const Layer = memo(function Layer({ zone, day, scale, bottom }: LayerProps): ReactNode {
  const hatch = useId();
  const { x } = scale;
  const step = zone.aggregation_minutes;
  const highest = ceiling([highestOf(day)], step);
  const tall = (ms: number) => (ms / highest) * (PEOPLE_HEIGHT - 18);
  return (
    <>
      <Hatch id={hatch} />
      {day.bands.map((band, index) => {
        const wide = x(band.to) - x(band.from) >= NARROW_BAND;
        const at = wide ? x(band.from) + 6 : x(band.to) - 2;
        const anchor = wide ? 'start' : 'end';
        return (
          <g key={band.from} data-part="band">
            <rect
              className={index % 2 === 0 ? styles.bandOdd : styles.bandEven}
              x={x(band.from)}
              y={0}
              width={x(band.to) - x(band.from)}
              height={bottom}
            />
            <text x={at} y={14} textAnchor={anchor}>
              {edgeAt(day.start, band.from, day.minutes, zone.timezone)}–
              {edgeAt(day.start, band.to, day.minutes, zone.timezone)}
            </text>
            <text
              className={styles.bandValue}
              x={at}
              y={31}
              textAnchor={anchor}
              data-part="band_value"
            >
              {bandValue(day, band)}
            </text>
          </g>
        );
      })}
      <Hours day={day} timeZone={zone.timezone} scale={scale} top={PEOPLE} bottom={bottom} />
      <Unknown
        day={day}
        scale={scale}
        top={PEOPLE}
        bottom={bottom}
        labelAt={PEOPLE + PEOPLE_HEIGHT / 2}
        hatch={hatch}
      />
      <text className={styles.strong} x={0} y={PEOPLE + 14}>
        {text('scr13_day.chart.people')}
      </text>
      <text x={0} y={PEOPLE + 30}>
        {text('scr13_day.chart.seconds')}
      </text>
      <text x={0} y={PEOPLE + 45}>
        {text(step === 1 ? 'scr13_day.chart.per_minute' : 'scr13_day.chart.per_window')}
      </text>
      {[highest / 2, highest].map((value) => (
        <g key={value}>
          <line
            className={styles.gridline}
            x1={LEFT}
            x2={scale.width - RIGHT}
            y1={BASE - tall(value)}
            y2={BASE - tall(value)}
          />
          <text x={LEFT - 6} y={BASE - tall(value) + 4} textAnchor="end">
            {axisValue(value)}
          </text>
        </g>
      ))}
      <line className={styles.axis} x1={LEFT} x2={scale.width - RIGHT} y1={BASE} y2={BASE} />
      <PresenceBars day={day} scale={scale} base={BASE} height={tall} step={step} />
      <g data-part="marks">
        {day.observations.map((each, index) =>
          each.state === 'controlled' ? null : (
            <Mark
              key={index}
              state={each.state}
              x={x(each.at + (step === 1 ? 0 : step / 2)) + 0.5}
              y={Math.max(PEOPLE + 4, BASE - tall(peakOf(day, index)) - 10)}
            />
          ),
        )}
      </g>
      {day.presence.length === 0 && day.totals.minutes_received > 0 && (
        <text className={styles.halo} x={x(day.minutes / 2)} y={PEOPLE + 44} textAnchor="middle">
          {text('scr13_day.chart.none')}
        </text>
      )}
      <Machine zone={zone} day={day} scale={scale} />
      {movingGuards(zone, day).map((signal, index) => {
        const y = signalsTop(day) + index * SIGNAL_HEIGHT;
        const label = twoLines(signal.name);
        return (
          <g key={signal.signal_code} data-part="guard">
            {label.map((line, row) => (
              <text
                key={line}
                className={styles.strong}
                x={0}
                y={y + (label.length === 1 ? 12 : 6) + row * 13}
              >
                {line}
              </text>
            ))}
            <rect
              className={styles.track}
              x={LEFT}
              y={y + 3}
              width={x(day.elapsed_minutes) - LEFT}
              height={10}
              rx={2}
            />
            {signal.active.map((span) => (
              <rect
                key={span.from}
                className={styles.active}
                x={x(span.from)}
                y={y + 3}
                width={Math.max(3, x(span.to) - x(span.from))}
                height={10}
                rx={1.5}
              />
            ))}
          </g>
        );
      })}
    </>
  );
});

function Outline({
  scale,
  span,
  part,
}: {
  readonly scale: Scale;
  readonly span: Span;
  readonly part: string;
}): ReactNode {
  return (
    <rect
      className={styles.frame}
      data-part={part}
      x={scale.x(span[0]) - 8}
      y={PEOPLE - 4}
      width={Math.max(17, scale.x(span[1]) - scale.x(span[0]) + 16)}
      height={PEOPLE_HEIGHT + 6}
    />
  );
}

/** El tramo que ocupa una observación en el gráfico: sus minutos, o el de su inicio. */
function spanOf(day: MeasuredDay, index: number): Span {
  const own = day.presence.filter((point) => point.observation === index).map((point) => point.at);
  const at = day.observations[index]?.at ?? 0;
  return own.length === 0 ? [at, at + 1] : [Math.min(...own), Math.max(...own) + 1];
}

export function DayChart({
  zone,
  day,
  marked,
  visible,
  onPoint,
  onOpen,
}: {
  readonly zone: MeasuredZone;
  readonly day: MeasuredDay;
  /** La observación que señala la lista. */
  readonly marked: number | null;
  /** El tramo del día que la lista tiene a la vista. */
  readonly visible: Span | null;
  readonly onPoint: (observation: number | null) => void;
  /** `undefined` si la sesión no puede abrir observaciones. */
  readonly onOpen: ((observation: MeasuredObservation) => void) | undefined;
}): ReactNode {
  const { box, width } = useChartWidth();
  const [pointer, setPointer] = useState<Pointer | null>(null);
  const scale = scaleOf(width, day.minutes);
  const guards = movingGuards(zone, day).length;
  const bottom = signalsTop(day) + (guards === 0 ? -2 : guards * SIGNAL_HEIGHT - 6);
  // Sin franjas, el gráfico empieza más arriba.
  const skip = day.bands.length === 0 ? PEOPLE - 10 : 0;
  const height = bottom + 20 - skip;
  const moment = pointer === null ? null : nearestMoment(day.moments, pointer.minute);
  const pick = (minute: number) => {
    const index = nearestMoment(day.moments, minute)?.observation;
    const found = index == null ? undefined : day.observations[index];
    if (found !== undefined && found.finding_state_id !== null) onOpen?.(found);
  };
  const time = (offset: number) => clockAt(day.start, Math.floor(offset), zone.timezone);
  const speedLine = () => {
    const speed = day.speed;
    if (speed === null || pointer === null) return null;
    const value = speed.values[Math.floor((pointer.minute - speed.start) / speed.step_minutes)];
    return value == null
      ? text('scr13_day.chart.no_speed')
      : fill('scr13_day.chart.speed', {
          value: `${decimal(value, 0)} ${unitName(zone.machine?.speed?.unit ?? null)}`,
        });
  };
  const tip = () => {
    if (pointer === null) return null;
    if (pointer.minute >= day.elapsed_minutes)
      return { title: time(pointer.minute), lines: [text('scr13_day.not_yet')] };
    if (moment !== null) {
      const observation =
        moment.observation === null ? undefined : day.observations[moment.observation];
      const opens = onOpen !== undefined && observation?.finding_state_id != null;
      // La cifra de la observación es su tiempo en zona (R-EXP-8); lo visto en marcha en ese
      // momento, con su nombre, debajo (R-EXP-11). En una zona unipersonal, ninguna cifra suya.
      const figure =
        observation === undefined ? null : figureOf(observation, zone.single_occupancy).value;
      return {
        title:
          figure === null
            ? time(moment.from)
            : fill('scr13_day.chart.inside', { time: time(moment.from), duration: figure }),
        lines: [
          seenRunningText(moment.measured_ms),
          `${stateName(moment.state)} · ${counted('scr13_day.chart.entries', moment.entries)}`,
          speedLine(),
          opens
            ? text(
                moment.state === 'pending'
                  ? 'scr13_day.chart.open_pending'
                  : 'scr13_day.chart.open',
              )
            : day.active.length === 0
              ? text('scr13_day.chart.not_opens')
              : null,
        ],
      };
    }
    if (day.gaps.some((gap) => pointer.minute >= gap.from && pointer.minute < gap.to))
      return { title: time(pointer.minute), lines: [text('scr13_day.chart.gap')] };
    return {
      title: time(pointer.minute),
      lines: [text('scr13_day.chart.nothing'), speedLine()],
    };
  };
  const shown = tip();
  const framed = moment?.observation ?? marked;
  return (
    <div className={styles.scroller} ref={box}>
      <div className={styles.canvas} style={{ width, height }}>
        <svg
          className={styles.chart}
          viewBox={`0 ${String(skip)} ${String(width)} ${String(height)}`}
          width={width}
          height={height}
          role="img"
          aria-label={text('scr13_day.chart.label')}
        >
          <Layer zone={zone} day={day} scale={scale} bottom={bottom} />
          {visible !== null && (
            <rect
              className={styles.visible}
              data-part="visible"
              x={scale.x(visible[0]) - 4}
              y={BASE + 4}
              width={Math.max(10, scale.x(visible[1]) - scale.x(visible[0]) + 8)}
              height={5}
              rx={2.5}
            />
          )}
          {framed !== null && <Outline scale={scale} span={spanOf(day, framed)} part="framed" />}
          {pointer !== null && (
            <line
              className={styles.cursor}
              x1={scale.x(pointer.minute)}
              x2={scale.x(pointer.minute)}
              y1={PEOPLE}
              y2={bottom}
            />
          )}
        </svg>
        <Surface
          scale={scale}
          minutes={day.minutes}
          top={PEOPLE - skip}
          height={bottom - PEOPLE}
          onMove={(next) => {
            setPointer(next);
            onPoint(nearestMoment(day.moments, next.minute)?.observation ?? null);
          }}
          onLeave={() => {
            setPointer(null);
            onPoint(null);
          }}
          onPick={onOpen === undefined ? undefined : pick}
        />
      </div>
      {pointer !== null && shown !== null && <Tip pointer={pointer} {...shown} />}
    </div>
  );
}
