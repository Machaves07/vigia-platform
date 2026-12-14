/** El botón principal de un paso y lo que se dice de su envío. Solo hay uno a la vista. */
import type { ReactNode } from 'react';

import { text } from '@/texts';
import metrics from '../metrics.module.css';
import type { Entry } from '../work';
import styles from './review.module.css';

export function Submit({
  what,
  label,
  locked,
  sending,
  failed,
  local,
  children,
}: {
  /** Qué se registra: si no queda, se dice por su nombre. */
  readonly what: Entry;
  readonly label: string;
  readonly locked: boolean;
  readonly sending: boolean;
  readonly failed: boolean;
  /** No llegó a salir: sin conexión, o lo escrito no cumple su forma. */
  readonly local: 'invalid_input' | 'unavailable' | null;
  /** Lo que va a la izquierda del botón. */
  readonly children?: ReactNode;
}): ReactNode {
  return (
    <>
      {local !== null && (
        <p role="alert" className={styles.error} data-part="local_failure">
          {text(local === 'invalid_input' ? 'scr09.classify.invalid' : 'scr13_steps.offline')}
        </p>
      )}
      {failed && (
        <p role="alert" className={styles.warning} data-part="send_failed">
          {text(`scr13_steps.failed.${what}`)}
        </p>
      )}
      <div className={styles.send}>
        <div>
          {children}
          {/* Siempre presente: así se anuncia al empezar. */}
          <p role="status" className={metrics.muted} data-part="sending">
            {sending ? text('scr13_review.sending') : ''}
          </p>
        </div>
        <button type="submit" disabled={locked} data-part="submit">
          {sending ? text('scr13_review.sending.button') : label}
        </button>
      </div>
    </>
  );
}
