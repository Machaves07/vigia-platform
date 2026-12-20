/**
 * Paso 2, la acción (A-141): sobre la zona o sobre la forma de trabajar, nunca sobre una persona. Qué
 * se hará, para cuándo y quién responde; los dos últimos se eligen siempre, nadie los elige solo. El
 * plazo son días hábiles de la planta (o días, si cuenta todos: R-2) y se enseña el último día antes de
 * comprometerlo.
 *
 * Es la misma acción de SCR-09: sus tipos, sus límites, sus responsables posibles y sus rechazos. La
 * reapertura es la misma acción con su motivo.
 */
import { formatInTimeZone } from 'date-fns-tz';
import { useId, useState, type ReactNode } from 'react';

import { FieldNotice } from '@/components/NoticeStack/NoticeStack';
import { ReasonField, reasonIssueKey } from '@/components/ReasonField/ReasonField';
import { TextNotice, textFields } from '@/components/ReasonField/TextNotice';
import { localFailure } from '@/pages/scr09/classify/findingReads';
import { AssigneePicker } from '@/pages/scr09/loop/AssigneePicker';
import { LONG_TEXT } from '@/pages/scr09/loop/closure/Evidence';
import {
  ACTION_TYPES,
  closureClock,
  closureNotice,
  type LoopConfiguration,
  type ReusableAction,
} from '@/pages/scr09/loop/loopReads';
import { ACTION_LIMITS } from '@/pages/scr09/loop/reopening/ActionFields';
import { countsEveryDay, lastBusinessDay } from '@/pages/shared/businessDays';
import { text } from '@/texts';
import { fill, longDay } from '../format';
import metrics from '../metrics.module.css';
import type { ActionDraft, ReopeningDraft } from '../work';
import { More, moreReady } from './More';
import { Submit } from './Submit';
import styles from './review.module.css';

export const EMPTY_ACTION: ActionDraft = {
  type: '',
  description: '',
  days: null,
  assigneeId: '',
  assigneeName: '',
};
export const EMPTY_REOPENING: ReopeningDraft = { ...EMPTY_ACTION, reason: '' };

const CHOICES = [7, 15, 30, 60];

/** Los plazos que se ofrecen: los de siempre dentro de los límites de la planta, y el copiado. */
function dayChoices(
  configuration: LoopConfiguration | undefined,
  own: number | null,
): readonly number[] {
  const least = configuration?.action_deadline_min_days ?? 1;
  const most = configuration?.action_deadline_max_days ?? Number.POSITIVE_INFINITY;
  const inside = (days: number) => days >= least && days <= most;
  const usual = CHOICES.filter(inside);
  const fallback = configuration?.action_deadline_default_days;
  const all = new Set([
    ...(usual.length === 0 && fallback !== undefined ? [fallback] : usual),
    ...(own !== null && inside(own) ? [own] : []),
  ]);
  return [...all].sort((a, b) => a - b);
}

/** «15 días hábiles: vence el martes 22 de diciembre, al final del día.» */
function dueText(days: number, configuration: LoopConfiguration | undefined): string {
  const unit = countsEveryDay(configuration?.business_calendar) ? 'calendar_days' : 'days';
  const amount = fill(`scr13_steps.${unit}_${days === 1 ? 'one' : 'other'}`, { count: days });
  const last =
    configuration === undefined
      ? null
      : lastBusinessDay(
          formatInTimeZone(closureClock().now(), configuration.timezone, 'yyyy-MM-dd'),
          days,
          configuration.business_calendar,
        );
  return last === null
    ? fill('scr13_steps.action.due_later', { amount })
    : fill('scr13_steps.action.due', { amount, day: longDay(last) });
}

/** Lo que falta, por campo; vacío si se puede enviar. */
function actionIssues(draft: ActionDraft, reason: string | null): ReadonlySet<string> {
  const limits = ACTION_LIMITS();
  return new Set([
    ...(draft.type === '' ? ['type'] : []),
    ...(reasonIssueKey(draft.description, limits.description, { loopText: true }) === null
      ? []
      : ['description']),
    ...(moreReady(draft.expected, limits.expected) ? [] : ['expected']),
    ...(draft.days === null ? ['days'] : []),
    ...(draft.assigneeId === '' ? ['assignee'] : []),
    ...(reason === null || reasonIssueKey(reason, LONG_TEXT, { loopText: true }) === null
      ? []
      : ['reason']),
  ]);
}

const FIELDS: Readonly<Record<string, string>> = {
  loop_action_type_not_allowed: 'type',
  loop_action_on_person_forbidden: 'description',
  loop_deadline_out_of_range: 'days',
  loop_reopening_reason_required: 'reason',
};

export interface ActionStepProps<D extends ActionDraft> {
  readonly context: {
    readonly findingId: string;
    readonly scope: string;
    readonly concession: string | null;
    readonly permissions: readonly string[];
  };
  readonly person: { readonly id: string; readonly name: string };
  readonly configuration: LoopConfiguration | undefined;
  readonly draft: D;
  /** Cambia lo escrito a partir de lo que hay ahora. */
  readonly onDraft: (change: (now: D) => D) => void;
  readonly error: Error | null;
  readonly reset: () => void;
  readonly locked: boolean;
  readonly sending: boolean;
  readonly failed: boolean;
  /** La última comprometida, para copiarla: se revisa y se registra aparte. */
  readonly last: ReusableAction | null;
  /** Todavía se busca la última de la zona: se le guarda el sitio para que no empuje los botones. */
  readonly looking?: boolean;
  readonly submitText: string;
  readonly onSubmit: (draft: D) => void;
  /** Lo que va debajo: la causa raíz. */
  readonly children?: ReactNode;
}

const reasonOf = (draft: ActionDraft): string | null =>
  'reason' in draft && typeof draft.reason === 'string' ? draft.reason : null;

export function ActionStep<D extends ActionDraft>({
  context,
  person,
  configuration,
  draft,
  onDraft,
  error,
  reset,
  locked,
  sending,
  failed,
  last,
  looking = false,
  submitText,
  onSubmit,
  children,
}: ActionStepProps<D>): ReactNode {
  const id = useId();
  const [showErrors, setShowErrors] = useState(false);
  const limits = ACTION_LIMITS();
  const reason = reasonOf(draft);
  const notice = closureNotice(error, {
    ...textFields({
      description: draft.description,
      expected_outcome: draft.expected ?? '',
      reason,
    }),
    ...FIELDS,
  });
  const at = (field: string) => (notice?.field === field ? notice : undefined);
  // Si se guardó el sitio, se queda aunque no haya ninguna: quitarlo movería lo de debajo.
  const [placed, setPlaced] = useState(false);
  if (looking && last === null && !placed) setPlaced(true);
  const issues = showErrors ? actionIssues(draft, reason) : new Set<string>();
  const change = (next: Partial<ActionDraft & { readonly reason: string }>) => {
    reset();
    onDraft((now) => ({ ...now, ...next }));
  };
  return (
    <>
      <form
        className={styles.form}
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          setShowErrors(true);
          if (actionIssues(draft, reason).size === 0) onSubmit(draft);
        }}
      >
        <fieldset className={styles.fields} disabled={locked} data-part="fields">
          {reason !== null && (
            <ReasonField
              name="reason_text"
              label={text('scr13_steps.reopening.reason')}
              value={reason}
              limits={LONG_TEXT}
              loopText
              showErrors={showErrors}
              notice={at('reason')}
              onChange={(value) => {
                change({ reason: value });
              }}
            />
          )}
          {last === null && draft.type === '' && (looking || placed) && (
            <div className={styles.offer} data-part="last_action_place" role="status">
              <p className={metrics.muted}>
                {text(looking ? 'scr13_steps.action.looking' : 'scr13_steps.action.no_other')}
              </p>
              <button
                type="button"
                className={`${metrics.secondary ?? ''} ${styles.kept ?? ''}`}
                aria-hidden="true"
                tabIndex={-1}
              >
                {text('scr13_steps.action.use')}
              </button>
            </div>
          )}
          {last !== null && draft.type === '' && (
            <div className={styles.offer} data-part="last_action">
              <p>
                <b>{text('scr13_steps.action.same')}</b> «{last.description}»
              </p>
              <button
                type="button"
                className={metrics.secondary}
                data-part="use_last_action"
                onClick={() => {
                  change(last);
                }}
              >
                {text('scr13_steps.action.use')}
              </button>
            </div>
          )}
          <div
            className={styles.kinds}
            role="group"
            aria-label={text('scr13_steps.action.kind')}
            aria-describedby={issues.has('type') ? `${id}-type` : undefined}
          >
            {ACTION_TYPES.map((type) => (
              <button
                key={type}
                type="button"
                aria-pressed={draft.type === type}
                data-action-type={type}
                onClick={() => {
                  change({ type });
                }}
              >
                {text(`scr13_steps.action.${type}`)}
                <small>{text(`scr13_steps.action.${type}_hint`)}</small>
              </button>
            ))}
          </div>
          {issues.has('type') && (
            <p id={`${id}-type`} role="alert" className={styles.error}>
              {text('scr13_steps.action.missing_type')}
            </p>
          )}
          {at('type') !== undefined && notice !== null && (
            <FieldNotice id={`${id}-type-notice`} notice={notice} />
          )}
          {draft.type !== '' && (
            <>
              <ReasonField
                name="action_description"
                label={text('scr13_steps.action.what')}
                value={draft.description}
                limits={limits.description}
                loopText
                showErrors={showErrors}
                notice={at('description')}
                onChange={(description) => {
                  change({ description });
                }}
              />
              {draft.description.trim() === '' && (
                <div className={styles.suggestions}>
                  <button
                    type="button"
                    data-part="suggestion"
                    onClick={() => {
                      change({ description: text(`scr13_steps.action.${draft.type}_suggestion`) });
                    }}
                  >
                    + {text(`scr13_steps.action.${draft.type}_suggestion`)}
                  </button>
                </div>
              )}
              <More
                name="expected_outcome"
                ask="scr13_steps.action.more"
                label="scr13_steps.action.expected_optional"
                value={draft.expected}
                limits={limits.expected}
                showErrors={showErrors}
                notice={at('expected_outcome')}
                onChange={(expected) => {
                  change({ expected });
                }}
              />
              <div className={styles.two}>
                <div role="group" aria-labelledby={`${id}-when`}>
                  <span id={`${id}-when`} className={styles.label}>
                    {text(
                      countsEveryDay(configuration?.business_calendar)
                        ? 'scr13_steps.action.when_calendar'
                        : 'scr13_steps.action.when',
                    )}
                  </span>
                  <div className={metrics.chips}>
                    {dayChoices(configuration, draft.days).map((days) => (
                      <button
                        key={days}
                        type="button"
                        aria-pressed={draft.days === days}
                        aria-describedby={issues.has('days') ? `${id}-days` : undefined}
                        data-days={days}
                        onClick={() => {
                          change({ days });
                        }}
                      >
                        {days}
                      </button>
                    ))}
                  </div>
                  {issues.has('days') && (
                    <p
                      id={`${id}-days`}
                      role="alert"
                      className={styles.error}
                      data-part="missing_days"
                    >
                      {text('scr13_steps.action.missing_days')}
                    </p>
                  )}
                  {at('days') !== undefined && notice !== null && (
                    <FieldNotice id={`${id}-days-notice`} notice={notice} />
                  )}
                </div>
                <div className={styles.who}>
                  <AssigneePicker
                    context={context}
                    sessionUser={person}
                    caption={text('scr13_steps.action.who')}
                    value={draft.assigneeId}
                    explicit
                    invalid={issues.has('assignee')}
                    onChange={(assigneeId, assigneeName) => {
                      change({ assigneeId, assigneeName });
                    }}
                  />
                  {issues.has('assignee') && (
                    <p role="alert" className={styles.error} data-part="missing_assignee">
                      {text('scr13_steps.action.missing_assignee')}
                    </p>
                  )}
                </div>
              </div>
              {draft.days !== null && (
                <p className={styles.due} role="status" data-part="due">
                  {dueText(draft.days, configuration)}
                </p>
              )}
            </>
          )}
          {notice?.field === 'form' && (
            <TextNotice
              id={`${id}-notice`}
              notice={notice}
              written={[draft.description, draft.expected ?? '', reason ?? ''].join('\n')}
              loopText
            />
          )}
        </fieldset>
        {(draft.type !== '' || reason !== null) && (
          <Submit
            what={reason === null ? 'action' : 'reopening'}
            label={submitText}
            locked={locked}
            sending={sending}
            failed={failed}
            local={localFailure(error)}
          />
        )}
      </form>
      {children}
    </>
  );
}
