/**
 * Cómo se ve cada estado en los gráficos, las leyendas y la lista: una forma y un tono para cada
 * uno. La forma basta: ningún estado se distingue solo por el color.
 */
import type { ReactNode } from 'react';

import type { MeasuredTotals, MinuteState } from '@/ports/scr13Measured';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { fill } from './format';
import { duration } from '@/texts/duration';
import styles from './metrics.module.css';

/** En este orden se apilan las barras segmentadas y se leen las leyendas. */
export const STATES: readonly MinuteState[] = [
  'confirmed',
  'pending',
  'controlled',
  'unobserved',
  'false_alarm',
  'authorized',
];

/** Lo que se midió y no suma en lo visto en marcha. */
const EXCLUDED: ReadonlySet<MinuteState> = new Set(['false_alarm', 'authorized']);

export function stateName(state: MinuteState): string {
  return label('minute_state', state);
}

/** La marca de una observación, centrada en (`x`, `y`). */
export function Mark({
  state,
  x,
  y,
  size = 5,
}: {
  readonly state: MinuteState;
  readonly x: number;
  readonly y: number;
  readonly size?: number;
}): ReactNode {
  const common = { className: styles.mark, 'data-state': state };
  if (state === 'confirmed') return <circle {...common} cx={x} cy={y} r={size} />;
  if (state === 'false_alarm') return <circle {...common} cx={x} cy={y} r={size - 0.5} />;
  if (state === 'pending') {
    const reach = size + 1.5;
    return (
      <path
        {...common}
        d={`M${String(x)} ${String(y - reach)}l${String(reach)} ${String(reach)}l${String(-reach)} ${String(reach)}l${String(-reach)} ${String(-reach)}z`}
      />
    );
  }
  if (state === 'authorized')
    return (
      <rect
        {...common}
        x={x - size + 0.5}
        y={y - size + 0.5}
        width={2 * size - 1}
        height={2 * size - 1}
        rx={1}
      />
    );
  return <rect {...common} x={x - 2} y={y - size} width={4} height={2 * size} rx={1.5} />;
}

export function StateIcon({ state }: { readonly state: MinuteState }): ReactNode {
  return (
    <svg className={styles.icon} viewBox="0 0 16 16" aria-hidden="true">
      <Mark state={state} x={8} y={8} />
    </svg>
  );
}

/** La leyenda de los estados presentes, con «Sin dato». */
export function Legend({ states }: { readonly states: readonly MinuteState[] }): ReactNode {
  return (
    <ul className={styles.legend}>
      {states.map((state) => (
        <li key={state}>
          <StateIcon state={state} />
          {stateName(state)}
        </li>
      ))}
      <li>
        <span className={styles.hatch} aria-hidden="true" />
        {text('scr13_day.no_data')}
      </li>
    </ul>
  );
}

const MEASURED = {
  confirmed: 'confirmed_ms',
  pending: 'pending_ms',
  controlled: 'controlled_ms',
  unobserved: 'unobserved_ms',
  false_alarm: 'false_alarm_ms',
  authorized: 'authorized_ms',
} as const satisfies Record<MinuteState, keyof MeasuredTotals>;

/** La barra segmentada de lo que suma y, debajo, cada parte con su cifra. */
export function Breakdown({ totals }: { readonly totals: MeasuredTotals }): ReactNode {
  const parts = STATES.filter((state) => totals[MEASURED[state]] > 0);
  const adding = parts.filter((state) => !EXCLUDED.has(state));
  return (
    <>
      {adding.length > 0 && (
        <div className={styles.segments} aria-hidden="true" data-part="segments">
          {adding.map((state) => (
            <span key={state} data-state={state} style={{ flexGrow: totals[MEASURED[state]] }} />
          ))}
        </div>
      )}
      {parts.length > 0 && (
        <ul className={styles.legend} data-part="breakdown">
          {parts.map((state) => (
            <li key={state} data-state={state}>
              <StateIcon state={state} />
              <span>
                {EXCLUDED.has(state)
                  ? fill('scr13_day.excluded', { state: stateName(state) })
                  : stateName(state)}{' '}
                <b>{duration(totals[MEASURED[state]])}</b>
              </span>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
