/**
 * Paso 3, la evidencia (A-141): qué se hizo y cómo se comprobó, cuándo y quién, por su cargo. La foto
 * es opcional, pero si hay una hay que declarar que en ella no se reconoce a nadie. Es la misma
 * evidencia de SCR-09: sus límites, su subida directa y su aviso si ya hay otra igual (O-17).
 */
import { useId, useState, type ReactNode } from 'react';

import { DateTimeInput } from '@/components/DateFields/DateFields';
import { DirectUploadField } from '@/components/DirectUploadField/DirectUploadField';
import { FieldNotice } from '@/components/NoticeStack/NoticeStack';
import { ReasonField, reasonIssueKey } from '@/components/ReasonField/ReasonField';
import { TextNotice, textFields } from '@/components/ReasonField/TextNotice';
import { localFailure } from '@/pages/scr09/classify/findingReads';
import { executionInstant } from '@/pages/scr09/loop/closure/dates';
import { EVIDENCE_LIMITS, inFuture, repeatNotice } from '@/pages/scr09/loop/closure/Evidence';
import { closureNotice } from '@/pages/scr09/loop/loopReads';
import type { RecordedEvidence } from '@/pages/scr09/loop/loopWrites';
import { text } from '@/texts';
import metrics from '../metrics.module.css';
import type { EvidenceDraft } from '../work';
import { Submit } from './Submit';
import styles from './review.module.css';

const ROLE_MOST = 64;
const MOST_PHOTOS = 5;

/** Lo que falta, por campo; vacío si se puede enviar. */
function evidenceIssues(draft: EvidenceDraft, timeZone: string): ReadonlySet<string> {
  const instant = executionInstant(draft.performedAt, timeZone);
  return new Set([
    ...(reasonIssueKey(draft.description, EVIDENCE_LIMITS(), { loopText: true }) === null
      ? []
      : ['description']),
    ...(instant === null ? ['performed_at'] : inFuture(instant) ? ['future'] : []),
    ...(draft.role.trim() === '' || draft.role.length > ROLE_MOST ? ['role'] : []),
  ]);
}

/** La que ya está igual en el expediente: los adjuntos no cuentan (O-17). */
function repeated(
  draft: EvidenceDraft,
  recorded: readonly RecordedEvidence[],
  timeZone: string,
): RecordedEvidence | null {
  const at = Date.parse(executionInstant(draft.performedAt, timeZone) ?? '');
  const last = recorded.at(-1);
  return last?.description.trim() === draft.description.trim() &&
    last.role.trim() === draft.role.trim() &&
    Date.parse(last.performedAt) === at
    ? last
    : null;
}

export interface EvidenceStepProps {
  readonly actionId: string;
  /** Qué se comprometió. */
  readonly action: string;
  readonly timeZone: string;
  readonly recorded: readonly RecordedEvidence[];
  readonly draft: EvidenceDraft;
  readonly onDraft: (draft: EvidenceDraft) => void;
  readonly error: Error | null;
  readonly reset: () => void;
  readonly locked: boolean;
  readonly sending: boolean;
  readonly failed: boolean;
  readonly onSubmit: (draft: EvidenceDraft) => void;
  /** «No se puede cerrar todavía». */
  readonly children?: ReactNode;
}

export function EvidenceStep({
  actionId,
  action,
  timeZone,
  recorded,
  draft,
  onDraft,
  error,
  reset,
  locked,
  sending,
  failed,
  onSubmit,
  children,
}: EvidenceStepProps): ReactNode {
  const id = useId();
  const [showErrors, setShowErrors] = useState(false);
  /** Una foto elegida y aún sin declarar ni subir. */
  const [waiting, setWaiting] = useState(false);
  /** Quitar la elegida es volver a empezar el campo. */
  const [emptied, setEmptied] = useState(0);
  const [same, setSame] = useState<RecordedEvidence | null>(null);
  const notice = closureNotice(error, {
    loop_attachment_metadata_not_allowed: 'attachments',
    loop_attachment_declaration_missing: 'attachments',
    loop_attachment_hash_mismatch: 'attachments',
    loop_attachment_too_large: 'attachments',
    loop_attachment_type_not_allowed: 'attachments',
    loop_performed_at_in_future: 'performed_at',
    ...textFields({ description: draft.description }),
  });
  const at = (field: string) => (notice?.field === field ? notice : undefined);
  const now = evidenceIssues(draft, timeZone);
  const issues = showErrors ? now : new Set<string>();
  const change = (next: Partial<EvidenceDraft>) => {
    reset();
    setSame(null);
    onDraft({ ...draft, ...next });
  };
  const submit = (again: boolean) => {
    setShowErrors(true);
    if (now.size > 0 || waiting) return;
    const last = again ? null : repeated(draft, recorded, timeZone);
    setSame(last);
    if (last === null) onSubmit(draft);
  };
  // Una fecha futura se dice en vivo: no hay nada que esperar para corregirla.
  const future = now.has('future');
  return (
    <form
      className={styles.form}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        submit(false);
      }}
    >
      <blockquote className={styles.quote}>«{action}»</blockquote>
      <fieldset className={styles.fields} disabled={locked} data-part="fields">
        <ReasonField
          name="description"
          label={text('scr13_steps.evidence.what')}
          value={draft.description}
          limits={EVIDENCE_LIMITS()}
          loopText
          showErrors={showErrors}
          notice={at('description')}
          onChange={(description) => {
            change({ description });
          }}
        />
        <div className={styles.two}>
          <div>
            <label className={styles.when}>
              <span className={styles.label}>{text('scr13_steps.evidence.when')}</span>
              <DateTimeInput
                name="performed_at"
                value={draft.performedAt}
                required
                aria-invalid={
                  future || issues.has('performed_at') || at('performed_at') !== undefined
                }
                aria-describedby={`${id}-when`}
                onChange={(performedAt) => {
                  change({ performedAt });
                }}
              />
            </label>
            <div id={`${id}-when`}>
              {future ? (
                <p role="alert" className={styles.error} data-part="future">
                  {text('scr09.closure.performed_at_future')}
                </p>
              ) : issues.has('performed_at') ? (
                <p role="alert" className={styles.error}>
                  {text('scr13_steps.evidence.missing_when')}
                </p>
              ) : at('performed_at') !== undefined && notice !== null ? (
                <FieldNotice
                  id={`${id}-when-notice`}
                  notice={notice}
                  textKey="scr09.closure.performed_at_future"
                />
              ) : null}
            </div>
          </div>
          <div>
            <label>
              <span className={styles.label}>{text('scr13_steps.evidence.who')}</span>
              <input
                name="performed_by_role"
                value={draft.role}
                maxLength={ROLE_MOST}
                required
                placeholder={text('scr13_steps.evidence.who_example')}
                aria-invalid={issues.has('role')}
                aria-describedby={issues.has('role') ? `${id}-role` : undefined}
                onChange={(event) => {
                  change({ role: event.currentTarget.value });
                }}
              />
            </label>
            {issues.has('role') && (
              <p id={`${id}-role`} role="alert" className={styles.error} data-part="missing_role">
                {text('scr13_steps.evidence.missing_who')}
              </p>
            )}
          </div>
        </div>
        {draft.attachments.length > 0 && (
          <ul className={styles.files} data-part="attachments">
            {draft.attachments.map((item) => (
              <li key={item.attachment_id}>
                <span aria-hidden="true">✓</span> {item.filename}{' '}
                <button
                  type="button"
                  className={styles.link}
                  onClick={() => {
                    change({
                      attachments: draft.attachments.filter(
                        (each) => each.attachment_id !== item.attachment_id,
                      ),
                    });
                  }}
                >
                  {text('scr13_steps.evidence.remove_photo')}
                </button>
              </li>
            ))}
          </ul>
        )}
        {draft.attachments.length < MOST_PHOTOS && (
          <div className={styles.photo}>
            <DirectUploadField
              key={`${String(draft.attachments.length)}:${String(emptied)}`}
              label={text('scr13_steps.evidence.photo')}
              target={{ unit: 'loop_attachment', actionId }}
              uploadOnDeclare
              disabled={locked}
              notice={at('attachments')}
              onWaiting={setWaiting}
              onUploaded={(result) => {
                if (result.unit === 'loop_attachment')
                  change({ attachments: [...draft.attachments, result.attachment] });
              }}
            />
            {waiting && (
              <button
                type="button"
                className={styles.link}
                data-part="remove_chosen"
                onClick={() => {
                  setWaiting(false);
                  setEmptied((times) => times + 1);
                }}
              >
                {text('scr13_steps.evidence.remove_photo')}
              </button>
            )}
            {showErrors && waiting && (
              <p role="alert" className={styles.error} data-part="undeclared_photo">
                {text('scr13_steps.evidence.undeclared')}
              </p>
            )}
          </div>
        )}
        {notice?.field === 'form' && (
          <TextNotice id={`${id}-notice`} notice={notice} written={draft.description} loopText />
        )}
        {same !== null && (
          <div role="alert" className={styles.warning} data-part="repeat_confirmation">
            <p>{repeatNotice(same.addedAt, timeZone)}</p>
            <button
              type="button"
              className={metrics.secondary}
              onClick={() => {
                submit(true);
              }}
            >
              {text('scr09.closure.repeat_confirm')}
            </button>
          </div>
        )}
      </fieldset>
      <Submit
        label={text('scr13_steps.evidence.submit')}
        locked={locked}
        sending={sending}
        failed={failed}
        local={localFailure(error)}
      >
        {children}
      </Submit>
    </form>
  );
}
