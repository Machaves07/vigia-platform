/** La semana o el mes que se mira: el anterior o el siguiente, nunca después de hoy (A-139). */
import type { ReactNode } from 'react';

import { text } from '@/texts';

import { canShift, periodName, shiftPeriod, type Period } from './periods';
import styles from './metrics.module.css';

export function PeriodPicker({
  period,
  today,
  onPick,
}: {
  readonly period: Period;
  readonly today: string;
  /** Un día del periodo elegido: su primero. */
  readonly onPick: (day: string) => void;
}): ReactNode {
  const go = (step: -1 | 1) => {
    onPick(shiftPeriod(period, step).from);
  };
  return (
    <div className={styles.days}>
      <div className={styles.segmented}>
        <button
          type="button"
          aria-label={text(`scr13_period.previous_${period.view}`)}
          data-part="previous_period"
          disabled={!canShift(period, -1, today)}
          onClick={() => {
            go(-1);
          }}
        >
          ‹
        </button>
        <span className={styles.date} data-part="period_name" aria-live="polite">
          {periodName(period)}
        </span>
        <button
          type="button"
          aria-label={text(`scr13_period.next_${period.view}`)}
          data-part="next_period"
          disabled={!canShift(period, 1, today)}
          onClick={() => {
            go(1);
          }}
        >
          ›
        </button>
      </div>
    </div>
  );
}
