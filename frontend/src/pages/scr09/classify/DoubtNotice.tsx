/**
 * Un envío del que no se sabe si quedó registrado: se dice por qué y se comprueba antes de dejar
 * enviar otra vez, porque lo que se registra no se borra y podría quedar dos veces.
 */
import type { ReactNode } from 'react';

import { text } from '@/texts';
import type { Doubt } from '@/pages/shared/safeWrite';

export function DoubtNotice<S extends { readonly why: Doubt }>({
  sent,
  what = 'answer',
  checking,
  className,
  onCheck,
}: {
  readonly sent: S;
  /** Una respuesta, o cualquier otro registro. */
  readonly what?: 'answer' | 'entry';
  /** Se está comprobando; si no, la comprobación tampoco llegó. */
  readonly checking: boolean;
  readonly className?: string | undefined;
  readonly onCheck: (sent: S) => void;
}): ReactNode {
  return (
    <div className={className} role="alert" data-part="doubt" data-why={sent.why}>
      <p>{text(`scr09.classify.doubt.${what === 'answer' ? '' : 'entry_'}${sent.why}`)}</p>
      <p>{text(`scr09.classify.doubt.${checking ? 'checking' : 'unchecked'}`)}</p>
      {!checking && (
        <button
          type="button"
          data-part="check_again"
          onClick={() => {
            onCheck(sent);
          }}
        >
          {text('scr09.classify.doubt.check')}
        </button>
      )}
    </div>
  );
}
