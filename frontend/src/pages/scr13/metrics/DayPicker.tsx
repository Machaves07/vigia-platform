/**
 * El día que se mira: el anterior, el siguiente o uno cualquiera (A-141). La fecha se escribe
 * `dd/mm/aaaa`, como en toda la consola; nunca pasa de hoy ni de antes del primer día que hay.
 */
import { useId, useState, type ReactNode } from 'react';

import { DateInput } from '@/components/DateFields/DateFields';
import { text } from '@/texts';

import { longDay } from './format';
import { FIRST_DAY, isDay, shiftDay } from './location';
import styles from './metrics.module.css';

export function DayPicker({
  day,
  today,
  jumps,
  onPick,
}: {
  readonly day: string;
  readonly today: string;
  /** Con el campo para ir a una fecha (el coordinador SST). */
  readonly jumps: boolean;
  readonly onPick: (day: string) => void;
}): ReactNode {
  const id = useId();
  const [typed, setTyped] = useState(day);
  const [shown, setShown] = useState(day);
  // Con las flechas o «atrás», el campo sigue al día.
  if (day !== shown) {
    setShown(day);
    setTyped(day);
  }
  const beyond = typed > today;
  return (
    <div className={styles.days}>
      <div className={styles.segmented}>
        <button
          type="button"
          aria-label={text('scr13_day.previous_day')}
          data-part="previous_day"
          disabled={day <= FIRST_DAY}
          onClick={() => {
            onPick(shiftDay(day, -1));
          }}
        >
          ‹
        </button>
        <span className={styles.date} data-part="day" aria-live="polite">
          {longDay(day)}
        </span>
        <button
          type="button"
          aria-label={text('scr13_day.next_day')}
          data-part="next_day"
          disabled={day >= today}
          onClick={() => {
            onPick(shiftDay(day, 1));
          }}
        >
          ›
        </button>
      </div>
      {jumps && (
        <label className={styles.jump} htmlFor={id}>
          {text('scr13_day.jump')}
          <DateInput
            id={id}
            value={typed}
            aria-invalid={beyond}
            aria-describedby={beyond ? `${id}-beyond` : undefined}
            onChange={(next) => {
              setTyped(next);
              if (isDay(next) && next <= today && next !== day) onPick(next);
            }}
          />
        </label>
      )}
      {beyond && (
        <p id={`${id}-beyond`} role="alert" className={styles.beyond}>
          {text('scr13_day.jump.beyond')}
        </p>
      )}
    </div>
  );
}
