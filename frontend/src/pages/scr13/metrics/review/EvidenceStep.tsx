/**
 * Paso 3, la evidencia (A-141): qué se hizo y cómo se comprobó, cuándo y quién, por su cargo. La foto
 * es opcional, pero si hay una hay que declarar que en ella no se reconoce a nadie. Es la misma
 * evidencia de SCR-09: sus límites y su subida directa. Con una ya registrada se puede añadir otra; si
 * es igual a la última, se dice antes (`repeats`).
 */
import { useId, useState, type ReactNode } from 'react';

import { DateTimeInput } from '@/components/DateFields/DateFields';
import type { Notice } from '@/components/NoticeStack/notice';
import { FieldNotice } from '@/components/NoticeStack/NoticeStack';
import { ReasonField, reasonIssueKey } from '@/components/ReasonField/ReasonField';
import { TextNotice, textFields } from '@/components/ReasonField/TextNotice';
import { localFailure } from '@/pages/scr09/classify/findingReads';
import { executionInstant } from '@/pages/scr09/loop/closure/dates';
import { EVIDENCE_LIMITS, inFuture, NOTE_LIMITS } from '@/pages/scr09/loop/closure/Evidence';
import { closureNotice } from '@/pages/scr09/loop/loopReads';
import { text } from '@/texts';
import type { EvidenceDraft } from '../work';
import { More, moreReady } from './More';
import { PhotoUpload } from './PhotoUpload';
import { Submit } from './Submit';
import styles from './review.module.css';

const ROLE_MOST = 64;
const MOST_PHOTOS = 5;

/** El servidor rechaza así, sin más detalle, un adjunto que ya está en otra evidencia. */
const untyped = ({ error }: Notice) =>
  error.code === 'invalid_request' && error.detail_code === null;

/** Lo que falta, por campo; vacío si se puede enviar. */
function evidenceIssues(draft: EvidenceDraft, timeZone: string): ReadonlySet<string> {
  const instant = executionInstant(draft.performedAt, timeZone);
  return new Set([
    ...(reasonIssueKey(draft.description, EVIDENCE_LIMITS(), { loopText: true }) === null
      ? []
      : ['description']),
    ...(instant === null ? ['performed_at'] : inFuture(instant) ? ['future'] : []),
    ...(moreReady(draft.note, NOTE_LIMITS()) ? [] : ['note']),
    ...(draft.role.trim() === '' || draft.role.length > ROLE_MOST ? ['role'] : []),
  ]);
}

export interface EvidenceStepProps {
  readonly actionId: string;
  /** Qué se comprometió. */
  readonly action: string;
  readonly timeZone: string;
  readonly draft: EvidenceDraft;
  /** Cambia lo escrito a partir de lo que hay ahora; devolver lo mismo no cambia nada. */
  readonly onDraft: (change: (now: EvidenceDraft) => EvidenceDraft) => void;
  readonly error: Error | null;
  readonly reset: () => void;
  readonly locked: boolean;
  readonly sending: boolean;
  readonly failed: boolean;
  readonly onSubmit: (draft: EvidenceDraft) => void;
  /** Los cargos de la planta para «¿Quién lo hizo?»; sin ellos, el campo de texto de siempre. */
  readonly jobTitles?: readonly string[];
  /** ¿Es igual a la última registrada? La primera vez se avisa en vez de registrarla. */
  readonly repeats: (draft: EvidenceDraft) => boolean;
  /** Lo que va a la izquierda del botón. */
  readonly children?: ReactNode;
}

export function EvidenceStep({
  actionId,
  action,
  timeZone,
  draft,
  onDraft,
  error,
  reset,
  locked,
  sending,
  failed,
  onSubmit,
  repeats,
  jobTitles = [],
  children,
}: EvidenceStepProps): ReactNode {
  const listed = jobTitles.length > 0;
  /** «Otro, ¿cuál?»: el cargo se escribe. Lo es lo escrito que no está en la lista. */
  const [other, setOther] = useState(() => draft.role !== '' && !jobTitles.includes(draft.role));
  /** Avisada de que es igual: si la vuelve a enviar, es que la quiere. */
  const [warned, setWarned] = useState(false);
  const id = useId();
  const [showErrors, setShowErrors] = useState(false);
  const { photo } = draft;
  const notice = closureNotice(error, {
    loop_attachment_metadata_not_allowed: 'attachments',
    loop_attachment_declaration_missing: 'attachments',
    loop_attachment_hash_mismatch: 'attachments',
    loop_attachment_too_large: 'attachments',
    loop_attachment_type_not_allowed: 'attachments',
    loop_performed_at_in_future: 'performed_at',
    ...textFields({ description: draft.description, verification_note: draft.note ?? '' }),
  });
  const at = (field: string) => (notice?.field === field ? notice : undefined);
  const now = evidenceIssues(draft, timeZone);
  const issues = showErrors ? now : new Set<string>();
  const change = (next: Partial<EvidenceDraft>) => {
    reset();
    setWarned(false);
    onDraft((now) => ({ ...now, ...next }));
  };
  // Una fecha futura se dice en vivo: no hay nada que esperar para corregirla.
  const future = now.has('future');
  return (
    <form
      className={styles.form}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        setShowErrors(true);
        if (now.size > 0 || photo !== null) return;
        if (!warned && repeats(draft)) setWarned(true);
        else onSubmit(draft);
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
            {listed && (
              <div
                className={styles.jobs}
                role="group"
                aria-labelledby={`${id}-who`}
                aria-describedby={issues.has('role') ? `${id}-role` : undefined}
                data-part="job_titles"
              >
                <span id={`${id}-who`} className={styles.label}>
                  {text('scr13_steps.evidence.who')}
                </span>
                {jobTitles.map((job) => (
                  <button
                    key={job}
                    type="button"
                    aria-pressed={!other && draft.role === job}
                    data-job={job}
                    onClick={() => {
                      setOther(false);
                      change({ role: job });
                    }}
                  >
                    {job}
                  </button>
                ))}
                <button
                  type="button"
                  aria-pressed={other}
                  data-job=""
                  onClick={() => {
                    setOther(true);
                    // Lo que diga «Otro» lo escribe la persona: no se arrastra la opción elegida.
                    if (jobTitles.includes(draft.role)) change({ role: '' });
                  }}
                >
                  {text('scr13_steps.evidence.other_job')}
                </button>
              </div>
            )}
            {(!listed || other) && (
              <label>
                <span className={listed ? styles.hidden : styles.label}>
                  {text(listed ? 'scr13_steps.evidence.other_job' : 'scr13_steps.evidence.who')}
                </span>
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
            )}
            {issues.has('role') && (
              <p id={`${id}-role`} role="alert" className={styles.error} data-part="missing_role">
                {text(
                  listed && !other
                    ? 'scr13_steps.evidence.missing_job'
                    : 'scr13_steps.evidence.missing_who',
                )}
              </p>
            )}
          </div>
        </div>
        <More
          name="verification_note"
          ask="scr13_steps.evidence.note_more"
          label="scr13_steps.evidence.note"
          value={draft.note}
          limits={NOTE_LIMITS()}
          showErrors={showErrors}
          notice={at('verification_note')}
          onChange={(note) => {
            change({ note });
          }}
        />
        <PhotoUpload
          actionId={actionId}
          label={text('scr13_steps.evidence.photo')}
          draft={draft}
          most={MOST_PHOTOS}
          locked={locked}
          showErrors={showErrors}
          notice={at('attachments')}
          onPick={(photo) => {
            change({ photo });
          }}
          onRemove={(attachmentId) => {
            reset();
            onDraft((now) => ({
              ...now,
              attachments: now.attachments.filter((each) => each.attachment_id !== attachmentId),
            }));
          }}
          onFollow={(follow) => {
            onDraft((now) => {
              const next = follow(now);
              return next === null ? now : { ...now, ...next };
            });
          }}
        />
        {notice?.field === 'form' &&
          (draft.attachments.length > 0 && untyped(notice) ? (
            <p role="alert" className={styles.error} data-part="photo_used">
              {text('scr13_steps.evidence.photo_used')}
            </p>
          ) : (
            <TextNotice
              id={`${id}-notice`}
              notice={notice}
              written={[draft.description, draft.note ?? ''].join('\n')}
              loopText
            />
          ))}
      </fieldset>
      {warned && (
        <p role="alert" className={styles.warning} data-part="repeated">
          {text('scr13_steps.evidence.repeated')}
        </p>
      )}
      <Submit
        what="evidence"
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
