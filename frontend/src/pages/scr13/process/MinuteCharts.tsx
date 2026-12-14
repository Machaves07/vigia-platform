/**
 * Gráficas del minuto a minuto (TASK-625), extensión propia de UI-23 para esta vista: una línea por
 * variable del proceso, barras por minuto y franjas 0/1. Un solo tono (la identidad la da el
 * título, nunca el color), sin mapas de calor ni color por valor. Una casilla sin dato lleva `null`
 * y no se dibuja: la línea se corta y la barra no aparece (BR-CTR-52); la franja la marca con su
 * trama y su texto.
 */
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { text } from '@/texts';
import { fill } from './format';
import { clock, type Segment, type StripState } from './series';
import styles from './process.module.css';

/** Paso 450 de la rampa azul (`dataviz`), el mismo de `MetricsChart`. */
const TONE = '#2a78d6';
const SIZE = { width: 720, height: 200 };
const MARGIN = { top: 8, right: 8, bottom: 8, left: 8 };

export interface ChartPoint {
  readonly x: string;
  /** `null` = sin dato: no se dibuja. */
  readonly value: number | null;
}

interface Titled {
  readonly title: string;
  /** El código del catálogo, como detalle del nombre; sin él, el título es el código. */
  readonly code?: string | undefined;
}

function Caption({ title, code }: Titled) {
  return (
    <figcaption>
      {title}
      {code !== undefined && code !== title && (
        <>
          {' '}
          <small data-part="code">{code}</small>
        </>
      )}
    </figcaption>
  );
}

export function LineFigure({
  title,
  code,
  data,
  threshold,
}: Titled & {
  readonly data: readonly ChartPoint[];
  readonly threshold?: { readonly value: number; readonly label: string } | null;
}) {
  return (
    <figure className={styles.figure} data-part="line">
      <Caption title={title} code={code} />
      <LineChart
        width={SIZE.width}
        height={SIZE.height}
        data={[...data]}
        margin={MARGIN}
        title={title}
        accessibilityLayer
      >
        <CartesianGrid vertical={false} strokeDasharray="2 4" />
        <XAxis dataKey="x" tickLine={false} minTickGap={24} />
        <YAxis tickLine={false} width={56} />
        <Tooltip />
        {threshold != null && (
          <ReferenceLine
            y={threshold.value}
            stroke="currentColor"
            strokeDasharray="6 3"
            label={threshold.label}
          />
        )}
        <Line
          dataKey="value"
          name={title}
          stroke={TONE}
          dot={false}
          isAnimationActive={false}
          connectNulls={false}
        />
      </LineChart>
    </figure>
  );
}

export function BarFigure({
  title,
  code,
  data,
}: Titled & {
  readonly data: readonly ChartPoint[];
}) {
  return (
    <figure className={styles.figure} data-part="bars">
      <Caption title={title} code={code} />
      <BarChart
        width={SIZE.width}
        height={SIZE.height}
        data={[...data]}
        margin={MARGIN}
        title={title}
        accessibilityLayer
      >
        <CartesianGrid vertical={false} strokeDasharray="2 4" />
        <XAxis dataKey="x" tickLine={false} minTickGap={24} />
        <YAxis tickLine={false} width={56} />
        <Tooltip />
        <Bar dataKey="value" name={title} fill={TONE} isAnimationActive={false} />
      </BarChart>
    </figure>
  );
}

/** Franja 0/1: tramos seguidos del mismo estado, cada uno con su texto (no solo su trama). */
export function Strip({
  title,
  code,
  segments,
  timeZone,
}: Titled & {
  readonly segments: readonly Segment[];
  readonly timeZone: string;
}) {
  return (
    <figure className={styles.figure} data-part="strip" data-signal={code ?? title}>
      <Caption title={title} code={code} />
      <ol className={styles.strip} aria-label={title}>
        {segments.map((segment) => {
          const label = fill('scr13_process.minute.segment', {
            from: clock(segment.fromMs, timeZone),
            to: clock(segment.toMs, timeZone),
            state: stateText(segment.state),
          });
          return (
            <li
              key={segment.fromMs}
              className={styles.segment}
              data-state={segment.state}
              data-from={segment.fromMs}
              data-to={segment.toMs}
              style={{ flexGrow: segment.slots }}
              title={label}
            >
              <span className={styles.hidden}>{label}</span>
            </li>
          );
        })}
      </ol>
    </figure>
  );
}

export function stateText(state: StripState): string {
  return text(`scr13_process.state.${state}`);
}

const LEGEND: readonly StripState[] = ['asserted', 'deasserted', 'changing', 'no_data', 'future'];

export function StripLegend() {
  return (
    <ul className={styles.legend} data-part="legend">
      {LEGEND.map((state) => (
        <li key={state}>
          <span className={styles.swatch} data-state={state} aria-hidden="true" />
          {stateText(state)}
        </li>
      ))}
    </ul>
  );
}
