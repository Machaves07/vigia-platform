/**
 * Piezas comunes de los dos gráficos del día: el ancho disponible, el eje de las horas, lo que aún
 * no se sabe, las barras de presencia y el cuadro que acompaña al puntero.
 *
 * Los gráficos son una imagen con su descripción: todo lo que dicen está también en la lista y en
 * las tablas, que se recorren con el teclado.
 */
import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';

import type { MeasuredDay, MeasuredMoment, MinuteState } from '@/ports/scr13Measured';
import { text } from '@/texts';
import { duration } from '@/texts/duration';
import { clockAt } from './format';
import styles from './metrics.module.css';

/** Margen izquierdo para los rótulos y derecho, en unidades del dibujo. */
export const LEFT = 126;
export const RIGHT = 8;
const NARROWEST = 680;

export interface Scale {
  readonly width: number;
  readonly plot: number;
  /** Minutos del día → posición. */
  readonly x: (offset: number) => number;
}

export function scaleOf(width: number, minutes: number): Scale {
  const plot = width - LEFT - RIGHT;
  return { width, plot, x: (offset) => LEFT + (offset / minutes) * plot };
}

/** El ancho del contenedor, con un mínimo: en un teléfono el gráfico se desplaza a lo ancho. */
export function useChartWidth(
  fallback = 1000,
  narrowest = NARROWEST,
): {
  readonly box: RefObject<HTMLDivElement | null>;
  readonly width: number;
} {
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const element = box.current;
    if (element === null || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry !== undefined) setWidth(Math.max(narrowest, Math.round(entry.contentRect.width)));
    });
    observer.observe(element);
    return () => {
      observer.disconnect();
    };
  }, [narrowest]);
  return { box, width };
}

export function Hatch({ id }: { readonly id: string }): ReactNode {
  return (
    <defs>
      <pattern
        id={id}
        width="6"
        height="6"
        patternUnits="userSpaceOnUse"
        patternTransform="rotate(45)"
      >
        <rect className={styles.hatchGround} width="6" height="6" />
        <rect className={styles.hatchLine} width="2" height="6" />
      </pattern>
    </defs>
  );
}

/** Las horas cada dos (o cada cuatro si no caben) con su línea, de `top` a `bottom`. */
export function Hours({
  day,
  timeZone,
  scale,
  top,
  bottom,
}: {
  readonly day: MeasuredDay;
  readonly timeZone: string;
  readonly scale: Scale;
  readonly top: number;
  readonly bottom: number;
}): ReactNode {
  const step = (scale.width < 900 ? 4 : 2) * 60;
  const ticks = Array.from({ length: Math.floor(day.minutes / step) }, (_, index) => index * step);
  return (
    <g>
      {[...ticks, day.minutes].map((at) => {
        const last = at === day.minutes;
        return (
          <g key={at}>
            <line
              className={styles.gridline}
              x1={scale.x(at)}
              x2={scale.x(at)}
              y1={top}
              y2={bottom}
            />
            <text
              x={scale.x(at)}
              y={bottom + 15}
              textAnchor={last ? 'end' : at === 0 ? 'start' : 'middle'}
            >
              {last ? '24:00' : clockAt(day.start, at, timeZone)}
            </text>
          </g>
        );
      })}
    </g>
  );
}

/** Los cortes de datos (rayados) y lo que aún no transcurre. */
export function Unknown({
  day,
  scale,
  top,
  bottom,
  labelAt,
  hatch,
}: {
  readonly day: MeasuredDay;
  readonly scale: Scale;
  readonly top: number;
  readonly bottom: number;
  readonly labelAt: number;
  readonly hatch: string;
}): ReactNode {
  const { x } = scale;
  const center = (from: number, to: number) => (x(from) + x(to)) / 2;
  return (
    <g>
      {day.elapsed_minutes < day.minutes && (
        <>
          <rect
            className={styles.future}
            x={x(day.elapsed_minutes)}
            y={top}
            width={x(day.minutes) - x(day.elapsed_minutes)}
            height={bottom - top}
          />
          {day.minutes - day.elapsed_minutes > 150 && (
            <text x={center(day.elapsed_minutes, day.minutes)} y={labelAt} textAnchor="middle">
              {text('scr13_day.not_yet')}
            </text>
          )}
        </>
      )}
      {day.gaps.map((gap) => (
        <g key={gap.from}>
          <rect
            x={x(gap.from)}
            y={top}
            width={Math.max(1.5, x(gap.to) - x(gap.from))}
            height={bottom - top}
            fill={`url(#${hatch})`}
          />
          {gap.to - gap.from > 90 && (
            <text
              className={`${styles.strong ?? ''} ${styles.halo ?? ''}`}
              x={center(gap.from, gap.to)}
              y={labelAt}
              textAnchor="middle"
            >
              {text('scr13_day.no_data')}
            </text>
          )}
        </g>
      ))}
    </g>
  );
}

/** De arriba abajo. */
const LAYERS: readonly MinuteState[] = [
  'controlled',
  'unobserved',
  'authorized',
  'false_alarm',
  'pending',
  'confirmed',
];

/** Los segundos de presencia en marcha de cada minuto (o ventana), sobre la línea `base`. */
export function PresenceBars({
  day,
  scale,
  base,
  height,
  step,
}: {
  readonly day: MeasuredDay;
  readonly scale: Scale;
  readonly base: number;
  /** Milisegundos → alto. */
  readonly height: (ms: number) => number;
  /** Minutos que abarca cada punto. */
  readonly step: number;
}): ReactNode {
  const width = Math.max(3, scale.x(step) - scale.x(0) - 2);
  const ordered = [...day.presence].sort(
    (a, b) => LAYERS.indexOf(b.state) - LAYERS.indexOf(a.state) || a.at - b.at,
  );
  // En una ventana puede haber varios estados: se apilan, con lo confirmado abajo.
  const reached = new Map<number, number>();
  return (
    <g data-part="presence">
      {ordered.map((point) => {
        const tall = Math.max(2, height(point.measured_ms));
        const below = reached.get(point.at) ?? 0;
        reached.set(point.at, below + tall);
        return (
          <rect
            key={`${String(point.at)}:${point.state}`}
            className={styles.bar}
            data-state={point.state}
            x={scale.x(point.at) - (step === 1 ? 1 : 0)}
            y={base - below - tall}
            width={width}
            height={tall}
            rx={1}
          />
        );
      })}
    </g>
  );
}

/** Lo medido en cada minuto (o ventana) del día, con todos sus estados. */
function measuredAt(day: MeasuredDay): ReadonlyMap<number, number> {
  const sums = new Map<number, number>();
  for (const point of day.presence)
    sums.set(point.at, (sums.get(point.at) ?? 0) + point.measured_ms);
  return sums;
}

/**
 * Hasta dónde llega lo medido de una observación: el mayor de sus minutos o, en una zona
 * unipersonal, lo de su ventana (no se sabe cuál de ellas fue).
 */
export function peakOf(day: MeasuredDay, index: number): number {
  const own = day.presence.filter((point) => point.observation === index);
  if (own.length > 0) return Math.max(...own.map((point) => point.measured_ms));
  const observation = day.observations[index];
  return observation?.exposure_ms === null ? (measuredAt(day).get(observation.at) ?? 0) : 0;
}

/** El mayor valor que hay que dibujar. */
export function highestOf(day: MeasuredDay): number {
  return Math.max(0, ...measuredAt(day).values());
}

/** El alto de la escala: la decena de segundos (o de minutos, con ventanas) que cubre lo mayor. */
export function ceiling(values: readonly number[], step: number): number {
  const unit = step === 1 ? 20_000 : 60_000;
  return Math.max(1, Math.ceil(Math.max(0, ...values) / unit)) * unit;
}

/** «20 s», «1 min» o «10 min»: la marca del eje, con el único formateador (A-154, R-EXP-12). */
export function axisValue(ms: number): string {
  return duration(ms);
}

const CLOSE = 7;
const STATE_ORDER: readonly MinuteState[] = [
  'confirmed',
  'pending',
  'false_alarm',
  'authorized',
  'controlled',
  'unobserved',
];

/**
 * El momento que se quiso tocar: el más cercano a `minute` a menos de 7 minutos. Si hay otros casi
 * igual de cerca, gana el que está por revisar.
 */
export function nearestMoment(
  moments: readonly MeasuredMoment[],
  minute: number,
): MeasuredMoment | null {
  const distance = ({ from, to }: MeasuredMoment) =>
    minute < from ? from - minute : minute > to ? minute - to : 0;
  const close = moments.filter((moment) => distance(moment) <= CLOSE);
  const least = Math.min(...close.map(distance));
  return (
    close
      .filter((moment) => distance(moment) <= least + 1.6)
      .sort(
        (a, b) =>
          Number(b.state === 'pending') - Number(a.state === 'pending') ||
          distance(a) - distance(b) ||
          STATE_ORDER.indexOf(a.state) - STATE_ORDER.indexOf(b.state),
      )[0] ?? null
  );
}

export interface Pointer {
  readonly minute: number;
  readonly left: number;
  readonly top: number;
}

const TIP = 280;

/**
 * La superficie que sigue al puntero. No entra en el orden del teclado ni en el árbol de
 * accesibilidad: con el teclado, lo mismo se abre desde la lista.
 */
export function Surface({
  scale,
  minutes,
  top,
  height,
  wide = false,
  onMove,
  onLeave,
  onPick,
}: {
  readonly scale: Scale;
  readonly minutes: number;
  readonly top: number;
  readonly height: number;
  /** También los rótulos de la izquierda. */
  readonly wide?: boolean;
  readonly onMove: (pointer: Pointer) => void;
  readonly onLeave: () => void;
  /** `undefined` si ahí no hay nada que abrir: entonces no parece un enlace. */
  readonly onPick: ((minute: number) => void) | undefined;
}): ReactNode {
  const left = wide ? 0 : LEFT;
  const minuteAt = (clientX: number, element: HTMLElement) => {
    const box = element.getBoundingClientRect();
    const at = ((clientX - box.left + left - LEFT) / scale.plot) * minutes;
    // Sobre los rótulos no hay ningún minuto: nada queda cerca.
    return at < 0 ? (wide ? -60 : 0) : Math.min(minutes - 1, at);
  };
  return (
    <button
      type="button"
      className={styles.surface}
      style={{ left, top, width: scale.width - left - RIGHT, height }}
      tabIndex={-1}
      aria-hidden="true"
      data-part="surface"
      data-opens={onPick !== undefined}
      onPointerMove={(event) => {
        onMove({
          minute: minuteAt(event.clientX, event.currentTarget),
          left: event.clientX,
          top: event.clientY,
        });
      }}
      onPointerLeave={onLeave}
      onClick={(event) => {
        // Sin nada que abrir, tocar enseña el cuadro que dice por qué (en el teléfono no hay puntero).
        if (onPick !== undefined) onPick(minuteAt(event.clientX, event.currentTarget));
        else
          onMove({
            minute: minuteAt(event.clientX, event.currentTarget),
            left: event.clientX,
            top: event.clientY,
          });
      }}
    />
  );
}

/** El cuadro junto al puntero, siempre dentro de la ventana. */
export function Tip({
  pointer,
  title,
  lines,
}: {
  readonly pointer: Pointer;
  readonly title: string;
  readonly lines: readonly (string | null)[];
}): ReactNode {
  const flips = pointer.left + TIP > window.innerWidth;
  const rises = pointer.top + 140 > window.innerHeight;
  return (
    <div
      className={styles.tip}
      aria-hidden="true"
      data-part="tip"
      style={{
        ...(flips ? { right: window.innerWidth - pointer.left + 14 } : { left: pointer.left + 14 }),
        ...(rises ? { bottom: window.innerHeight - pointer.top + 14 } : { top: pointer.top + 14 }),
      }}
    >
      <b>{title}</b>
      {lines
        .filter((line) => line !== null)
        .map((line) => (
          <span key={line}>{line}</span>
        ))}
    </div>
  );
}
