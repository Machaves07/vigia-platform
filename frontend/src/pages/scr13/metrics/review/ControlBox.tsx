/**
 * El control temporal de la acción vigente, a la vista en el paso 3 (A-143): qué protege hoy, qué
 * falta y cuándo se revisa, o la invitación a decirlo si la solución toma tiempo. Nunca dice que el
 * riesgo esté resuelto: el caso sigue abierto.
 */
import { formatInTimeZone } from 'date-fns-tz';
import type { ReactNode } from 'react';

import { missingText, protectionText } from '@/pages/shared/controlText';
import { text } from '@/texts';
import { fill, longDay } from '../format';
import metrics from '../metrics.module.css';
import type { Control } from './control';
import styles from './review.module.css';

export function ControlBox({
  control,
  now,
  timeZone,
  resumes,
  onOpen,
}: {
  readonly control: Control | null;
  readonly now: number;
  readonly timeZone: string;
  /** Se dejó uno a medias. */
  readonly resumes: boolean;
  /** `null`: la sesión lo ve, pero no lo registra. */
  readonly onOpen: (() => void) | null;
}): ReactNode {
  const dayOf = (instant: string) => longDay(formatInTimeZone(instant, timeZone, 'yyyy-MM-dd'));
  if (control === null)
    return (
      onOpen !== null && (
        <p className={styles.aside} data-part="control_ask">
          {text('scr13_control.ask')}{' '}
          <button type="button" className={styles.link} data-part="control_open" onClick={onOpen}>
            {text(resumes ? 'scr13_control.resume' : 'scr13_control.open')}
          </button>
        </p>
      )
    );
  const review = formatInTimeZone(control.reviewDueAt, timeZone, 'yyyy-MM-dd');
  const today = formatInTimeZone(now, timeZone, 'yyyy-MM-dd');
  return (
    <section className={styles.read} aria-label={text('scr13_control.title')} data-part="control">
      <h3>{text('scr13_control.title')}</h3>
      <p data-part="still_open">{text('scr13_control.still_open')}</p>
      {review <= today && (
        <p
          className={styles.warning}
          role="note"
          data-part="control_late"
          data-late={review < today}
        >
          {review === today
            ? text('scr13_control.late_today')
            : fill('scr13_control.late', { day: longDay(review) })}
        </p>
      )}
      <dl className={styles.summary}>
        <dt>{text('scr13_control.protects')}</dt>
        <dd data-part="protects">
          {protectionText(control)}{' '}
          <span className={metrics.muted}>
            {fill('scr13_control.checked', { day: dayOf(control.verifiedAt) })}
          </span>
        </dd>
        <dt>{text('scr13_control.lacks')}</dt>
        <dd data-part="lacks">{missingText(control)}</dd>
        <dt>{text('scr13_control.next_review')}</dt>
        <dd data-part="next_review">{dayOf(control.reviewDueAt)}</dd>
      </dl>
      {onOpen !== null && (
        <div className={styles.buttons}>
          <button
            type="button"
            className={metrics.secondary}
            data-part="control_open"
            onClick={onOpen}
          >
            {text(resumes ? 'scr13_control.resume' : 'scr13_control.review_it')}
          </button>
        </div>
      )}
    </section>
  );
}
