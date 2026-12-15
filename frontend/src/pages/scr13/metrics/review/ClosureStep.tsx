/**
 * Paso 4, cerrar y firmar (A-141): el resumen, la descripción del cierre y la firma. La descripción
 * viene con lo que ya dice la evidencia, a la vista y editable. La firma lleva el nombre y la licencia
 * del **perfil** (BR-APP-47): aquí no se escribe ninguna licencia; sin ella, se dice cómo tenerla.
 */
import { useId, useState, type ReactNode } from 'react';

import { FieldNotice } from '@/components/NoticeStack/NoticeStack';
import { ReasonField, reasonIssueKey } from '@/components/ReasonField/ReasonField';
import { TextNotice, textFields } from '@/components/ReasonField/TextNotice';
import { localFailure } from '@/pages/scr09/classify/findingReads';
import { closureLimits } from '@/pages/scr09/loop/closure/Close';
import { closureNotice } from '@/pages/scr09/loop/loopReads';
import { text } from '@/texts';
import metrics from '../metrics.module.css';
import type { ClosureDraft } from '../work';
import { More, moreReady } from './More';
import { Submit } from './Submit';
import styles from './review.module.css';

export interface ClosureStepProps {
  readonly happened: string;
  readonly decided: string;
  readonly done: string;
  readonly signer: { readonly name: string; readonly license: string | null };
  readonly draft: ClosureDraft;
  /** Cambia lo escrito a partir de lo que hay ahora. */
  readonly onDraft: (change: (now: ClosureDraft) => ClosureDraft) => void;
  readonly error: Error | null;
  readonly reset: () => void;
  readonly locked: boolean;
  readonly sending: boolean;
  readonly failed: boolean;
  readonly onSubmit: (draft: ClosureDraft) => void;
}

/** ¿La descripción cumple lo que el servidor pide? */
const closureReady = ({ description, note }: ClosureDraft): boolean =>
  reasonIssueKey(description, closureLimits().description, { loopText: true }) === null &&
  moreReady(note, closureLimits().verification);

export function ClosureStep({
  happened,
  decided,
  done,
  signer,
  draft,
  onDraft,
  error,
  reset,
  locked,
  sending,
  failed,
  onSubmit,
}: ClosureStepProps): ReactNode {
  const id = useId();
  const [showErrors, setShowErrors] = useState(false);
  const licensed = signer.license !== null && signer.license.trim() !== '';
  const notice = closureNotice(error, {
    loop_signer_license_missing: 'signature',
    loop_closure_evidence_missing: 'form',
    loop_closure_requires_assigned_action: 'form',
    ...textFields({
      closure_description: draft.description,
      verification_note: draft.note ?? '',
    }),
  });
  return (
    <form
      className={styles.form}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        setShowErrors(true);
        if (licensed && closureReady(draft)) onSubmit(draft);
      }}
    >
      <dl className={styles.summary} data-part="closure_summary">
        <dt>{text('scr13_steps.closure.happened')}</dt>
        <dd>{happened}</dd>
        <dt>{text('scr13_steps.closure.decided')}</dt>
        <dd>{decided}</dd>
        <dt>{text('scr13_steps.closure.done')}</dt>
        <dd>{done}</dd>
      </dl>
      <fieldset className={styles.fields} disabled={locked} data-part="fields">
        <ReasonField
          name="closure_description"
          label={text('scr13_steps.closure.written')}
          value={draft.description}
          limits={closureLimits().description}
          loopText
          showErrors={showErrors}
          notice={notice?.field === 'closure_description' ? notice : undefined}
          onChange={(description) => {
            reset();
            onDraft((now) => ({ ...now, description }));
          }}
        />
        <More
          name="verification_note"
          ask="scr13_steps.evidence.note_more"
          label="scr13_steps.evidence.note"
          value={draft.note}
          limits={closureLimits().verification}
          showErrors={showErrors}
          notice={notice?.field === 'verification_note' ? notice : undefined}
          onChange={(note) => {
            reset();
            onDraft((now) => ({ ...now, note }));
          }}
        />
        <dl className={styles.summary} data-part="signer">
          <dt>{text('scr13_steps.closure.signs')}</dt>
          <dd>{signer.name}</dd>
          <dt>{text('components_forms.signature.license')}</dt>
          <dd data-part="license">
            {licensed ? signer.license : text('components_forms.signature.license_absent')}
          </dd>
        </dl>
        {!licensed && (
          <p
            id={`${id}-license`}
            role={showErrors ? 'alert' : 'note'}
            className={styles.warning}
            data-part="no_license"
          >
            {text('components_forms.signature.guide_license_missing')}
          </p>
        )}
        {notice?.field === 'signature' && <FieldNotice id={`${id}-signature`} notice={notice} />}
        {notice?.field === 'form' && (
          <TextNotice
            id={`${id}-notice`}
            notice={notice}
            written={[draft.description, draft.note ?? ''].join('\n')}
            loopText
          />
        )}
      </fieldset>
      <Submit
        what="closure"
        label={text('scr13_steps.closure.submit')}
        locked={locked}
        sending={sending}
        failed={failed}
        local={localFailure(error)}
      >
        <p className={metrics.muted}>{text('scr09.closure.sign_text')}</p>
      </Submit>
    </form>
  );
}
