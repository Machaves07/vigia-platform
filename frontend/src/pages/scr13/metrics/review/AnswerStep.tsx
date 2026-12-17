/**
 * Paso 1, «¿Pasó de verdad?» (A-141): la respuesta, el porqué en un toque y la frase que arma, que se
 * ve y se puede cambiar. Son la misma salida, las mismas categorías y los mismos límites de SCR-09
 * (`useClassification`): aquí solo cambia cómo se dicen. Sin elegir el porqué no se registra.
 */
import { useId, useState, type ReactNode } from 'react';

import { ReasonField } from '@/components/ReasonField/ReasonField';
import { TextNotice } from '@/components/ReasonField/TextNotice';
import { CLASSIFICATION_REASON_LIMITS } from '@/pages/scr09/classify/findingReads';
import type { ClassificationWrite, Standing } from '@/pages/scr09/classify/useClassification';
import { fixedHelp, helpsOf, OTHER_CATEGORY, type ZoneHelps } from '@/pages/shared/helps';
import { ANSWERS, type Answer } from '@/pages/shared/NextStepPanel';
import { text } from '@/texts';
import { fill } from '../format';
import metrics from '../metrics.module.css';
import type { AnswerDraft } from '../work';
import { Submit } from './Submit';
import styles from './review.module.css';

/** El botón «Otro»: la persona cuenta el porqué. */
const OTHER = 'other';

/** ¿Es una frase que armó una ayuda, y no algo escrito por la persona? */
const isHelp = (helps: ZoneHelps, reason: string) =>
  ANSWERS.some((outcome) => helpsOf(helps, outcome).some((help) => help.sentence === reason));

/** Cambiar de respuesta: el porqué se vuelve a elegir. Lo escrito se queda, salvo si lo armó una
 * ayuda, que diría lo contrario. */
export function answered(draft: AnswerDraft, outcome: Answer, helps: ZoneHelps): AnswerDraft {
  if (draft.outcome === outcome) return draft;
  return {
    ...draft,
    outcome,
    category: '',
    help: null,
    reason: isHelp(helps, draft.reason) ? '' : draft.reason,
  };
}

/** Elegir una ayuda (o «Otro»): arma la frase si no hay ya una propia. */
function chosen(draft: AnswerDraft, name: string, helps: ZoneHelps): AnswerDraft {
  const help = helpsOf(helps, draft.outcome).find((each) => each.name === name);
  const mine = draft.reason.trim() !== '' && !isHelp(helps, draft.reason);
  return {
    ...draft,
    help: name,
    category: help?.category ?? OTHER_CATEGORY[draft.outcome] ?? '',
    // Una frase fija no toca lo que la persona llevaba escrito: se enseña aparte.
    reason: mine || help?.fixed === true ? draft.reason : (help?.sentence ?? ''),
  };
}

/** La respuesta de otra observación, como borrador de esta: se revisa y se registra aparte. */
export function sameAnswer(
  from: Pick<AnswerDraft, 'outcome' | 'category' | 'reason'>,
  helps: ZoneHelps,
): AnswerDraft {
  const help = helpsOf(helps, from.outcome).find((each) => each.sentence === from.reason);
  return {
    outcome: from.outcome,
    category: from.category,
    reason: from.reason,
    reinforced: false,
    help: help?.name ?? OTHER,
  };
}

export interface AnswerStepProps {
  readonly standing: Standing;
  /** Cambiarla deja en pausa una acción ya comprometida. */
  readonly pausesAction: boolean;
  readonly helps: ZoneHelps;
  /** Las que el servidor admite desde donde está; las demás no se ofrecen. */
  readonly offered: readonly Answer[];
  readonly draft: AnswerDraft;
  /** Cambia lo escrito a partir de lo que hay ahora. */
  readonly onDraft: (change: (now: AnswerDraft) => AnswerDraft) => void;
  readonly write: ClassificationWrite;
  readonly locked: boolean;
  readonly sending: boolean;
  readonly failed: boolean;
  /** «Es lo mismo», antes de elegir. */
  readonly offer: ReactNode;
  readonly submitText: string;
  readonly onSubmit: () => void;
}

export function AnswerStep({
  standing,
  pausesAction,
  helps,
  offered,
  draft,
  onDraft,
  write,
  locked,
  sending,
  failed,
  offer,
  submitText,
  onSubmit,
}: AnswerStepProps): ReactNode {
  const id = useId();
  const [showErrors, setShowErrors] = useState(false);
  const { notice, local } = write;
  const change = (next: (now: AnswerDraft) => AnswerDraft) => {
    write.reset();
    onDraft(next);
  };
  const fixed = fixedHelp(helps, draft);
  const missing = showErrors && draft.help === null;
  const formNotice = notice !== null && notice.field !== 'reason_text' ? notice : null;
  const why = text(
    draft.outcome === 'confirmed' ? 'scr13_steps.answer.doing' : 'scr13_steps.answer.why',
  );
  return (
    <form
      className={styles.form}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        setShowErrors(true);
        onSubmit();
      }}
    >
      <fieldset className={styles.fields} disabled={locked} data-part="fields">
        {standing.suspends && (
          <p role="note" className={styles.warning} data-part="suspends">
            {text(pausesAction ? 'scr13_steps.answer.pauses' : 'scr09.classify.suspends')}
          </p>
        )}
        {standing.resumes && (
          <p role="note" className={styles.warning} data-part="resumes">
            {text('scr13_steps.answer.resumes')}
          </p>
        )}
        {offered.length < ANSWERS.length && (
          <p className={metrics.muted} data-part="only">
            {text(`scr13_steps.answer.only_${standing.resumes ? 'resume' : 'change'}`)}
          </p>
        )}
        {/* La respuesta elegida ya no cabe: lo escrito sigue, y entra en la que se elija. */}
        {draft.outcome === '' && draft.reason.trim() !== '' && (
          <p className={styles.quote} data-part="kept_reason">
            {fill('scr13_review.clash.written', { reason: draft.reason })}
          </p>
        )}
        {draft.outcome === '' && offer}
        <div className={styles.answers} role="group" aria-label={text('scr13_review.ask.answers')}>
          {offered.map((answer) => (
            <button
              key={answer}
              type="button"
              aria-pressed={draft.outcome === answer}
              aria-keyshortcuts={String(ANSWERS.indexOf(answer) + 1)}
              data-answer={answer}
              onClick={() => {
                change((now) => answered(now, answer, helps));
              }}
            >
              {text(`scr13_review.answer.${answer}`)}
            </button>
          ))}
        </div>
        {draft.outcome === '' ? (
          <p className={`${metrics.muted ?? ''} ${styles.keys ?? ''}`}>
            {text('scr13_review.ask.keys')}
          </p>
        ) : (
          <>
            <div role="group" aria-labelledby={`${id}-why`}>
              <span id={`${id}-why`} className={styles.label}>
                {why}
              </span>
              <div className={metrics.chips}>
                {[...helpsOf(helps, draft.outcome).map(({ name }) => name), OTHER].map((name) => (
                  <button
                    key={name}
                    type="button"
                    aria-pressed={draft.help === name}
                    aria-describedby={missing ? `${id}-missing` : undefined}
                    data-help={name}
                    onClick={() => {
                      change((now) => chosen(now, name, helps));
                    }}
                  >
                    {name === OTHER ? text('scr13_steps.answer.other') : name}
                  </button>
                ))}
              </div>
              {missing && (
                <p
                  id={`${id}-missing`}
                  role="alert"
                  className={styles.error}
                  data-part="missing_why"
                >
                  {text(
                    draft.outcome === 'confirmed'
                      ? 'scr13_steps.answer.missing_doing'
                      : 'scr13_steps.answer.missing_why',
                  )}
                </p>
              )}
            </div>
            {fixed !== null ? (
              <blockquote className={styles.quote} data-part="fixed_reason">
                «{fixed.sentence}»<small>{text('scr13_doubt.fixed')}</small>
              </blockquote>
            ) : draft.help === null && draft.reason.trim() === '' ? (
              <p className={metrics.muted}>{text('scr13_steps.answer.one_touch')}</p>
            ) : (
              <ReasonField
                label={text(
                  draft.help === OTHER || draft.help === null
                    ? 'scr13_review.sentence'
                    : 'scr13_steps.answer.written',
                )}
                name="reason_text"
                value={draft.reason}
                limits={CLASSIFICATION_REASON_LIMITS}
                loopText
                showErrors={showErrors && draft.help !== null}
                notice={notice?.field === 'reason_text' ? notice : undefined}
                onChange={(reason) => {
                  change((now) => ({ ...now, reason }));
                }}
              />
            )}
            {standing.reclassification && (
              <div>
                <label>
                  <input
                    type="checkbox"
                    name="reinforced_reason"
                    checked={draft.reinforced}
                    aria-describedby={`${id}-reinforced`}
                    onChange={(event) => {
                      const { checked } = event.currentTarget;
                      change((now) => ({ ...now, reinforced: checked }));
                    }}
                  />
                  {text('scr09.classify.reinforced')}
                </label>
                <p id={`${id}-reinforced`} className={metrics.muted}>
                  {text('scr09.classify.reinforced_help')}
                </p>
              </div>
            )}
            {formNotice !== null && (
              <TextNotice id={`${id}-notice`} notice={formNotice} written={draft.reason} loopText />
            )}
          </>
        )}
      </fieldset>
      {draft.outcome !== '' && (
        <Submit
          what="answer"
          label={submitText}
          locked={locked}
          sending={sending}
          failed={failed}
          local={local}
        />
      )}
    </form>
  );
}
