/**
 * «No se puede cerrar todavía» (A-141): para cuando la mejora no es posible ahora y hace falta una
 * medida que compense. Es la declaración de SCR-09, con su firma y su fecha de revisión; solo se
 * ofrece si la planta tiene cargada su política. Sin ella se dice por qué, y no hay formulario.
 */
import type { ReactNode } from 'react';

import type { FindingDetail } from '@/pages/scr09/classify/findingReads';
import { Failure, type ClosureContext } from '@/pages/scr09/loop/closure/common';
import { loopAccess } from '@/pages/scr09/loop/loopAccess';
import { usePlantPolicy, type LedgerRecord } from '@/pages/scr09/loop/loopReads';
import { Declaration, type DeclarationDraft } from '@/pages/scr09/loop/unclosable/Declaration';
import { ScreenState } from '@/pages/shared/ScreenState';
import { text } from '@/texts';
import styles from './review.module.css';

export default function CannotClose({
  context,
  detail,
  timeZone,
  records,
  kept,
  onDraft,
  onBack,
  onWritten,
}: {
  readonly context: ClosureContext;
  readonly detail: FindingDetail;
  readonly timeZone: string;
  readonly records: readonly LedgerRecord[];
  readonly kept: DeclarationDraft | null;
  readonly onDraft: (draft: DeclarationDraft | null) => void;
  readonly onBack: () => void;
  readonly onWritten: () => void;
}): ReactNode {
  const policy = usePlantPolicy(context, detail.plant_id);
  const may =
    context.permissions.includes('findings.close_and_sign') &&
    loopAccess(detail.lifecycle_state).includes('unclosable');
  let body: ReactNode;
  if (!may) body = <p data-part="cannot_declare">{text('scr13_steps.cannot_close.not_yours')}</p>;
  else if (policy.error !== null) body = <Failure error={policy.error} />;
  else if (policy.data === undefined)
    body = context.permissions.includes('hierarchy.read') ? (
      <ScreenState state="loading" />
    ) : (
      <p data-part="policy_unknown">{text('scr13_steps.cannot_close.unknown')}</p>
    );
  else if (!policy.data.loaded)
    body = (
      <div className={styles.warning} role="note" data-part="no_policy">
        <p>{text('scr13_steps.cannot_close.no_policy')}</p>
        <p>{text('scr13_steps.cannot_close.no_policy_next')}</p>
      </div>
    );
  else
    body = (
      <Declaration
        context={context}
        detail={detail}
        timeZone={timeZone}
        records={records}
        kept={kept}
        onDraft={onDraft}
        onWritten={onWritten}
      />
    );
  return (
    <div className={styles.inside} data-part="cannot_close">
      {body}
      <p>
        <button type="button" className={styles.link} data-part="back_to_evidence" onClick={onBack}>
          ‹ {text('scr13_steps.cannot_close.back')}
        </button>
      </p>
    </div>
  );
}
