/**
 * «Buscar la causa raíz», dentro del paso de la acción (A-141): el análisis de SCR-11 entero, con los
 * datos de la zona a la vista. Es opcional. Al firmarlo se vuelve a la acción; los dos quedan en el
 * expediente de la misma observación, y no se promete más enlace que ese.
 */
import type { ReactNode } from 'react';

import { RootCause } from '@/pages/scr11/root_cause';
import type { RootCauseDraft } from '@/pages/scr11/root_cause/whySteps';
import { text } from '@/texts';
import styles from './review.module.css';

export default function Cause({
  findingId,
  kept,
  onDraft,
  onSigned,
  onBack,
}: {
  readonly findingId: string;
  readonly kept: RootCauseDraft | null;
  readonly onDraft: (draft: RootCauseDraft | null) => void;
  /** Con la categoría de la causa firmada. */
  readonly onSigned: (category: string | null) => void;
  readonly onBack: () => void;
}): ReactNode {
  return (
    <div className={styles.inside} data-part="cause">
      <RootCause
        findingId={findingId}
        kept={kept}
        onDraft={onDraft}
        onSigned={(analysis) => {
          onSigned(analysis.root_cause_category);
        }}
      />
      <p>
        <button type="button" className={styles.link} data-part="back_to_action" onClick={onBack}>
          ‹ {text('scr13_steps.cause.back')}
        </button>
      </p>
    </div>
  );
}
