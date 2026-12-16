/**
 * El aviso al salir de una pantalla con algo sin guardar (BR-APP-20): quedarse o salir y perderlo.
 * `useLeaveGuard` detiene la navegación y avisa también al recargar o cerrar la pestaña.
 *
 * `LeaveWarning` lo reúne para un formulario suelto; el asistente por pasos usa el diálogo con su
 * propio estado.
 */
import { useEffect, useId, useRef, type ReactNode } from 'react';

import { useLeaveGuard } from '@/state/reducers/useLeaveGuard';
import { text } from '@/texts';

import styles from './LeaveDialog.module.css';

export function LeaveDialog({ onStay, onLeave }: { onStay: () => void; onLeave: () => void }) {
  const titleId = useId();
  const bodyId = useId();
  const stayRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    stayRef.current?.focus();
  }, []);
  return (
    <div
      className={styles.dialog}
      role="alertdialog"
      aria-modal="true"
      aria-labelledby={titleId}
      aria-describedby={bodyId}
    >
      <h3 id={titleId}>{text('components_structure.wizard.leave_title')}</h3>
      <p id={bodyId}>{text('components_structure.wizard.leave_body')}</p>
      <div className={styles.actions}>
        <button ref={stayRef} type="button" className={styles.button} onClick={onStay}>
          {text('components_structure.wizard.stay')}
        </button>
        <button type="button" className={styles.button} onClick={onLeave}>
          {text('components_structure.wizard.leave')}
        </button>
      </div>
    </div>
  );
}

/** Con `dirty`, pregunta antes de ir a otra pantalla. */
export function LeaveWarning({ dirty }: { readonly dirty: boolean }): ReactNode {
  const guard = useLeaveGuard(dirty);
  return guard.confirming ? <LeaveDialog onStay={guard.stay} onLeave={guard.leave} /> : null;
}
