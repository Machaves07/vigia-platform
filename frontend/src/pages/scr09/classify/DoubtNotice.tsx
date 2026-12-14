/**
 * Un envío del que no se sabe si quedó registrado: se dice por qué y se comprueba antes de dejar
 * enviar otra vez, porque el servidor admite dos cambios iguales seguidos.
 */
import type { ReactNode } from 'react';

import { text } from '@/texts';
import type { Sent } from './useClassification';

export function DoubtNotice({
  sent,
  checking,
  className,
  onCheck,
}: {
  readonly sent: Sent;
  /** Se está comprobando; si no, la comprobación tampoco llegó. */
  readonly checking: boolean;
  readonly className?: string | undefined;
  readonly onCheck: (sent: Sent) => void;
}): ReactNode {
  return (
    <div className={className} role="alert" data-part="doubt" data-why={sent.why}>
      <p>{text(`scr09.classify.doubt.${sent.why}`)}</p>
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
