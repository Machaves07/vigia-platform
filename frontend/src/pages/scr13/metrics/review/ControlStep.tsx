/**
 * El control temporal de la acción (A-143), dentro del paso 3: qué protege a las personas mientras
 * llega la solución definitiva. No cierra el caso ni cambia su fecha, y el caso puede vencer igual.
 *
 * Solo se registra uno que la persona comprobó en el sitio: con «No, o no lo sé» no hay
 * formulario que enviar, sino qué hacer ahora. Revisarlo es volver a comprobarlo: lo que dijo el
 * anterior viene puesto, menos la comprobación.
 */
import { useId, useState, type ReactNode } from 'react';

import { DateInput } from '@/components/DateFields/DateFields';
import { FieldNotice } from '@/components/NoticeStack/NoticeStack';
import { TextNotice, textFields } from '@/components/ReasonField/TextNotice';
import { localFailure } from '@/pages/scr09/classify/findingReads';
import { closureNotice } from '@/pages/scr09/loop/loopReads';
import { INTERIM_PROTECTIONS, SOLUTION_MISSING } from '@/pages/scr09/loop/loopReads';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { fill, longDay } from '../format';
import metrics from '../metrics.module.css';
import type { ControlDraft } from '../work';
import { dayAfter, reviewDays } from './control';
import { PhotoUpload } from './PhotoUpload';
import styles from './review.module.css';
import { Submit } from './Submit';

const DETAIL = { least: 5, most: 200 } as const;

/** Lo que falta, por pregunta; vacío si se puede enviar. */
function controlIssues(draft: ControlDraft, today: string, most: number): ReadonlySet<string> {
  const said = (value: string) =>
    value.trim().length >= DETAIL.least && value.trim().length <= DETAIL.most;
  return new Set([
    ...(draft.protection === '' ? ['protection'] : []),
    ...(draft.protection === 'other' && !said(draft.protectionDetail) ? ['protection_detail'] : []),
    ...(draft.works === 'yes' ? [] : ['works']),
    ...(draft.missing === '' ? ['missing'] : []),
    ...(draft.missing === 'other' && !said(draft.missingDetail) ? ['missing_detail'] : []),
    ...(reviewDays(draft, today, most) === null ? ['review'] : []),
  ]);
}

/** Una pregunta de un toque: los botones dicen cuál está elegido. */
function Choice({
  name,
  question,
  options,
  value,
  error,
  onChoose,
  children,
}: {
  readonly name: string;
  readonly question: string;
  readonly options: readonly (readonly [value: string, label: string])[];
  readonly value: string;
  readonly error: string | null;
  readonly onChoose: (value: string) => void;
  readonly children?: ReactNode;
}): ReactNode {
  const id = useId();
  return (
    <div>
      <div
        className={styles.jobs}
        role="group"
        aria-labelledby={id}
        aria-describedby={error === null ? undefined : `${id}-error`}
        data-part={name}
      >
        <span id={id} className={styles.label}>
          {question}
        </span>
        {options.map(([option, name_]) => (
          <button
            key={option}
            type="button"
            aria-pressed={value === option}
            data-option={option}
            onClick={() => {
              onChoose(option);
            }}
          >
            {name_}
          </button>
        ))}
      </div>
      {children}
      {error !== null && (
        <p id={`${id}-error`} role="alert" className={styles.error} data-part={`missing_${name}`}>
          {error}
        </p>
      )}
    </div>
  );
}

export interface ControlStepProps {
  readonly actionId: string;
  /** Qué se comprometió. */
  readonly action: string;
  /** Hoy en la planta, `aaaa-mm-dd`. */
  readonly today: string;
  /** En cuántos días se revisa si no se dice otra cosa, y como máximo. */
  readonly days: { readonly usual: number; readonly most: number };
  /** Se vuelve a comprobar uno que ya había. */
  readonly again: boolean;
  readonly draft: ControlDraft;
  readonly onDraft: (change: (now: ControlDraft) => ControlDraft) => void;
  readonly error: Error | null;
  readonly reset: () => void;
  readonly locked: boolean;
  readonly sending: boolean;
  readonly failed: boolean;
  readonly onSubmit: (draft: ControlDraft) => void;
  readonly children?: ReactNode;
}

export function ControlStep({
  actionId,
  action,
  today,
  days,
  again,
  draft,
  onDraft,
  error,
  reset,
  locked,
  sending,
  failed,
  onSubmit,
  children,
}: ControlStepProps): ReactNode {
  const id = useId();
  const [showErrors, setShowErrors] = useState(false);
  const [photoOpen, setPhotoOpen] = useState(false);
  const notice = closureNotice(error, {
    loop_interim_control_review_out_of_range: 'review',
    ...textFields({
      protection_detail: draft.protection === 'other' ? draft.protectionDetail : null,
      missing_detail: draft.missing === 'other' ? draft.missingDetail : null,
    }),
  });
  const now = controlIssues(draft, today, days.most);
  const issue = (field: string, key = field) =>
    showErrors && now.has(field) ? text(`scr13_control.missing.${key}`) : null;
  const change = (next: Partial<ControlDraft>) => {
    reset();
    onDraft((last) => ({ ...last, ...next }));
  };
  const unsafe = draft.works === 'no';
  const detail = (field: 'protection' | 'missing') => {
    const key = `${field}Detail` as const;
    const failedText = issue(`${field}_detail`);
    const rejected = notice?.field === `${field}_detail` ? notice : undefined;
    return (
      draft[field] === 'other' && (
        <label className={styles.when}>
          <span className={styles.label}>{text(`scr13_control.${field}_detail`)}</span>
          <input
            name={`${field}_detail`}
            value={draft[key]}
            maxLength={DETAIL.most}
            required
            aria-invalid={failedText !== null || rejected !== undefined}
            aria-describedby={`${id}-${field}`}
            onChange={(event) => {
              change({ [key]: event.currentTarget.value });
            }}
          />
          <span id={`${id}-${field}`}>
            {failedText !== null && (
              <span role="alert" className={styles.error}>
                {failedText}
              </span>
            )}
            {rejected !== undefined && (
              <TextNotice
                id={`${id}-${field}-notice`}
                notice={rejected}
                written={draft[key]}
                loopText
              />
            )}
          </span>
        </label>
      )
    );
  };
  return (
    <form
      className={styles.form}
      noValidate
      data-part="control_form"
      onSubmit={(event) => {
        event.preventDefault();
        setShowErrors(true);
        if (now.size === 0 && draft.photo === null) onSubmit(draft);
      }}
    >
      <p className={styles.warning} role="note" data-part="if_serious">
        {text('scr13_control.if_serious')}
      </p>
      <blockquote className={styles.quote}>«{action}»</blockquote>
      <fieldset className={styles.fields} disabled={locked} data-part="fields">
        <Choice
          name="protection"
          question={text('scr13_control.protection')}
          options={INTERIM_PROTECTIONS.map((value) => [value, label('interim_protection', value)])}
          value={draft.protection}
          error={issue('protection')}
          onChoose={(protection) => {
            change({ protection });
          }}
        >
          {detail('protection')}
        </Choice>
        <Choice
          name="works"
          question={text(again ? 'scr13_control.works_again' : 'scr13_control.works')}
          options={[
            ['yes', text('scr13_control.works.yes')],
            ['no', text('scr13_control.works.no')],
          ]}
          value={draft.works}
          error={unsafe ? null : issue('works')}
          onChoose={(works) => {
            change({ works: works === 'yes' ? 'yes' : 'no' });
          }}
        />
        {/* Siempre presente: así se anuncia al elegirlo. */}
        <div role="alert" data-part="unsafe">
          {unsafe && (
            <div className={styles.warning}>
              <p>
                <b>{text('scr13_control.unsafe')}</b>
              </p>
              <p>{text('scr13_control.unsafe_next')}</p>
            </div>
          )}
        </div>
        {!unsafe && (
          <>
            <Choice
              name="missing"
              question={text('scr13_control.missing')}
              options={SOLUTION_MISSING.map((value) => [
                value,
                label('definitive_solution_missing', value),
              ])}
              value={draft.missing}
              error={issue('missing')}
              onChoose={(missing) => {
                change({ missing });
              }}
            >
              {detail('missing')}
            </Choice>
            <Choice
              name="when"
              question={text('scr13_control.review')}
              options={[
                [
                  'usual',
                  fill('scr13_control.review.usual', {
                    days: days.usual,
                    day: longDay(dayAfter(today, days.usual)),
                  }),
                ],
                ['other', fill('scr13_control.review.other', { days: days.most })],
              ]}
              value={draft.reviewDay === null ? 'usual' : 'other'}
              error={
                issue('review') === null
                  ? null
                  : fill('scr13_control.missing.review', { days: days.most })
              }
              onChoose={(chosen) => {
                change({ reviewDay: chosen === 'usual' ? null : (draft.reviewDay ?? '') });
              }}
            >
              {draft.reviewDay !== null && (
                <label className={styles.when}>
                  <span className={styles.label}>{text('scr13_control.review.day')}</span>
                  <DateInput
                    name="review_day"
                    value={draft.reviewDay}
                    required
                    aria-invalid={issue('review') !== null || notice?.field === 'review'}
                    onChange={(reviewDay) => {
                      change({ reviewDay });
                    }}
                  />
                </label>
              )}
              {notice?.field === 'review' && (
                <FieldNotice id={`${id}-review-notice`} notice={notice} />
              )}
            </Choice>
            <details
              open={photoOpen || draft.photo !== null || draft.attachments.length > 0}
              data-part="control_photo"
              onToggle={(event) => {
                setPhotoOpen(event.currentTarget.open);
              }}
            >
              <summary>{text('scr13_control.photo_more')}</summary>
              <p className={metrics.muted}>{text('scr13_control.photo_hint')}</p>
              <PhotoUpload
                actionId={actionId}
                label={text('scr13_control.photo')}
                draft={draft}
                most={1}
                locked={locked}
                showErrors={showErrors}
                notice={undefined}
                onPick={(photo) => {
                  change({ photo });
                }}
                onRemove={(attachmentId) => {
                  change({
                    attachments: draft.attachments.filter(
                      (each) => each.attachment_id !== attachmentId,
                    ),
                  });
                }}
                onFollow={(follow) => {
                  onDraft((last) => {
                    const next = follow(last);
                    return next === null ? last : { ...last, ...next };
                  });
                }}
              />
            </details>
          </>
        )}
        {notice?.field === 'form' && (
          <TextNotice
            id={`${id}-notice`}
            notice={notice}
            written={[draft.protectionDetail, draft.missingDetail].join('\n')}
            loopText
          />
        )}
      </fieldset>
      {unsafe ? (
        children
      ) : (
        <Submit
          what="control"
          label={text(again ? 'scr13_control.submit_again' : 'scr13_control.submit')}
          locked={locked}
          sending={sending}
          failed={failed}
          local={localFailure(error)}
        >
          {children}
        </Submit>
      )}
    </form>
  );
}
