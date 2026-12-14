/**
 * «¿Pasó de verdad?» (A-139): tres respuestas, el porqué en palabras sencillas y una frase. Son la
 * misma salida, las mismas categorías y los mismos límites de SCR-09 (`useClassification`): aquí
 * solo cambia cómo se dicen. Una frase sugerida se añade al pulsarla; ninguna se rellena sola.
 */
import { useId, useState, type ReactNode } from 'react';

import { ReasonField } from '@/components/ReasonField/ReasonField';
import { TextNotice } from '@/components/ReasonField/TextNotice';
import {
  CLASSIFICATION_REASON_LIMITS,
  reasonCategories,
} from '@/pages/scr09/classify/findingReads';
import type {
  ClassificationWrite,
  Draft,
  Standing,
} from '@/pages/scr09/classify/useClassification';
import { ANSWERS, type Answer } from '@/pages/shared/NextStepPanel';
import { hasText, text } from '@/texts';
import metrics from '../metrics.module.css';
import styles from './review.module.css';

/** Las frases genéricas de una respuesta. */
export function suggestionsOf(outcome: string): readonly string[] {
  return [1, 2, 3]
    .map((number) => `scr13_review.suggestion.${outcome}_${String(number)}`)
    .filter(hasText)
    .map(text);
}

/** `reason` con la frase al final; si ya la tiene, igual. */
function withSuggestion(reason: string, suggestion: string): string {
  if (reason.includes(suggestion)) return reason;
  return reason.trim() === '' ? suggestion : `${reason.trimEnd()} ${suggestion}`;
}

/** Cambiar de respuesta: el porqué se vuelve a elegir y lo escrito se queda, salvo si eran solo
 * frases sugeridas, que dirían lo contrario. */
export function answered(draft: Draft, outcome: Answer): Draft {
  if (draft.outcome === outcome) return draft;
  const own = suggestionsOf(draft.outcome).reduce(
    (rest, suggestion) => rest.replace(suggestion, ''),
    draft.reason,
  );
  return { ...draft, outcome, category: '', reason: own.trim() === '' ? '' : draft.reason };
}

export interface QuestionProps {
  readonly standing: Standing;
  readonly draft: Draft;
  readonly onDraft: (draft: Draft) => void;
  readonly write: ClassificationWrite;
  /** Su respuesta va de camino, o en duda: hasta saber cómo acabó, aquí no se toca nada. */
  readonly locked: boolean;
  readonly sending: boolean;
  /** Se envió mientras la persona estaba en otro sitio y no quedó registrada. */
  readonly failed: boolean;
  readonly submitText: string;
  readonly onSubmit: () => void;
}

export function Question({
  standing,
  draft,
  onDraft,
  write,
  locked,
  sending,
  failed,
  submitText,
  onSubmit,
}: QuestionProps): ReactNode {
  const id = useId();
  const [showErrors, setShowErrors] = useState(false);
  const { notice, local } = write;
  const change = (next: Draft) => {
    write.reset();
    onDraft(next);
  };
  const missing = showErrors && draft.category === '';
  const formNotice = notice !== null && notice.field !== 'reason_text' ? notice : null;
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
            <span aria-hidden="true">⚠</span> {text('scr09.classify.suspends')}
          </p>
        )}
        {standing.resumes && (
          <p role="note" className={styles.warning} data-part="resumes">
            {text('scr13_review.adjust.resumes')}
          </p>
        )}
        <div className={styles.answers} role="group" aria-label={text('scr13_review.ask.answers')}>
          {ANSWERS.map((answer, index) => (
            <button
              key={answer}
              type="button"
              aria-pressed={draft.outcome === answer}
              aria-keyshortcuts={String(index + 1)}
              data-answer={answer}
              onClick={() => {
                change(answered(draft, answer));
              }}
            >
              <kbd aria-hidden="true">{index + 1}</kbd>
              {text(`scr13_review.answer.${answer}`)}
            </button>
          ))}
        </div>
        {draft.outcome === '' ? (
          <p className={metrics.muted}>{text('scr13_review.ask.keys')}</p>
        ) : (
          <>
            <div role="group" aria-labelledby={`${id}-why`}>
              <span id={`${id}-why`} className={styles.label}>
                {text('scr13_review.why')}
              </span>
              <div className={metrics.chips}>
                {reasonCategories(draft.outcome).values.map((category) => (
                  <button
                    key={category}
                    type="button"
                    aria-pressed={draft.category === category}
                    data-category={category}
                    onClick={() => {
                      change({ ...draft, category });
                    }}
                  >
                    {text(`scr13_review.why.${category}`)}
                  </button>
                ))}
              </div>
              {missing && (
                <p role="alert" data-part="missing_why">
                  {text('scr13_review.why.missing')}
                </p>
              )}
            </div>
            <ReasonField
              label={text('scr13_review.sentence')}
              name="reason_text"
              value={draft.reason}
              limits={CLASSIFICATION_REASON_LIMITS}
              loopText
              showErrors={showErrors}
              notice={notice?.field === 'reason_text' ? notice : undefined}
              onChange={(reason) => {
                change({ ...draft, reason });
              }}
            />
            <div
              className={styles.suggestions}
              role="group"
              aria-label={text('scr13_review.sentence.suggestions')}
            >
              {suggestionsOf(draft.outcome).map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  data-part="suggestion"
                  onClick={() => {
                    change({ ...draft, reason: withSuggestion(draft.reason, suggestion) });
                  }}
                >
                  + {suggestion}
                </button>
              ))}
            </div>
            {standing.reclassification && (
              <div>
                <label>
                  <input
                    type="checkbox"
                    name="reinforced_reason"
                    checked={draft.reinforced}
                    aria-describedby={`${id}-reinforced`}
                    onChange={(event) => {
                      change({ ...draft, reinforced: event.currentTarget.checked });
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
            {local !== null && (
              <p role="alert" data-part="local_failure">
                {text(
                  local === 'invalid_input' ? 'scr09.classify.invalid' : 'screen_state.unavailable',
                )}
              </p>
            )}
            <button type="submit">
              {sending ? text('scr13_review.sending.button') : submitText}
            </button>
          </>
        )}
      </fieldset>
      {/* Siempre presente: así se anuncia al empezar. */}
      <p role="status" className={metrics.muted} data-part="sending">
        {sending ? text('scr13_review.sending') : ''}
      </p>
      {failed && (
        <p role="alert" className={styles.warning} data-part="send_failed">
          {text('scr13_review.send_failed')}
        </p>
      )}
    </form>
  );
}
