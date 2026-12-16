/** Lo que ya está registrado en cada paso (A-141): se lee, y se dice qué sigue. */
import { formatInTimeZone } from 'date-fns-tz';
import type { ReactNode } from 'react';
import { Link } from 'react-router';

import { DueDay } from '@/components/DueDay/DueDay';
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { StatusChip } from '@/components/StatusChip/StatusChip';
import { answerOf } from '@/pages/scr09/classify/doubtful';
import { classifyClock, type FindingDetail } from '@/pages/scr09/classify/findingReads';
import { closureSignature, type UnclosableCommitment } from '@/pages/scr09/loop/loopAccess';
import type { LedgerRecord } from '@/pages/scr09/loop/loopReads';
import type { RecordedEvidence } from '@/pages/scr09/loop/loopWrites';
import { assigneeName } from '@/pages/shared/actionState';
import { personName } from '@/texts/labels';
import type { Origin, Stop } from '@/pages/shared/observationOrigin';
import { text } from '@/texts';
import { counted, fill, longDay } from '../format';
import { StateIcon, stateName } from '../marks';
import metrics from '../metrics.module.css';
import { stateOfOutcome } from './queue';
import styles from './review.module.css';

const IN_PROGRESS: ReadonlySet<string> = new Set(['action_assigned', 'overdue', 'unclosable']);

function standingText(detail: FindingDetail, canClassify: boolean): string | null {
  const state: string = detail.lifecycle_state;
  if (state === 'controlled_risk') return 'controlled';
  if (state === 'closed') return 'closed';
  if (state === 'in_review') return 'in_review';
  if (state === 'discarded') return 'excluded';
  if (state === 'suspended_by_reclassification') return 'suspended';
  if (state === 'open') return 'open';
  if (IN_PROGRESS.has(state)) return 'in_progress';
  return canClassify ? null : 'no_permission';
}

type Said = Pick<
  FindingDetail['classifications'][number],
  | 'classification_id'
  | 'outcome'
  | 'reason_category'
  | 'reason_text'
  | 'reinforced_reason'
  | 'classified_at'
>;

/** Todas las respuestas; la de una dudosa no es una clasificación, pero es la primera que tuvo (7E). */
function answersOf({ classifications, doubt }: FindingDetail): readonly Said[] {
  const resolution = doubt?.resolution;
  if (resolution == null) return classifications;
  return [
    {
      classification_id: resolution.resolution_id,
      outcome: answerOf(resolution),
      reason_category: resolution.reason_category,
      reason_text: resolution.reason_text,
      reinforced_reason: false,
      classified_at: resolution.resolved_at,
    },
    ...classifications,
  ];
}

/** Paso 1: en qué quedó, con su frase, y qué sigue. */
export function AnswerRead({
  detail,
  timeZone,
  canClassify,
  onAction,
  onChange,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
  readonly canClassify: boolean;
  readonly onAction: (() => void) | null;
  readonly onChange: (() => void) | null;
}): ReactNode {
  const standing = standingText(detail, canClassify);
  const last = answersOf(detail).at(-1);
  return (
    <div className={styles.read} data-part="read" data-standing={standing ?? ''}>
      {standing !== null && <p>{text(`scr13_review.read.${standing}`)}</p>}
      {last !== undefined && (
        <blockquote className={styles.quote} data-part="last_answer">
          «{last.reason_text}»
          <small>
            {text(`scr13_review.why.${last.reason_category}`)} ·{' '}
            <TimestampWithOffset instant={last.classified_at} timeZone={timeZone} zone="header" />
          </small>
        </blockquote>
      )}
      <div className={styles.buttons}>
        {onAction !== null && (
          <button type="button" className={metrics.primary} data-part="action" onClick={onAction}>
            {text('scr13_steps.to_action')} ›
          </button>
        )}
        {onChange !== null && (
          <button type="button" className={metrics.secondary} data-part="change" onClick={onChange}>
            {text('scr13_steps.answer.change')}
          </button>
        )}
      </div>
    </div>
  );
}

/** Todas las respuestas, con su porqué y su frase; quién las dio está en el detalle. */
export function Answers({
  detail,
  timeZone,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
}): ReactNode {
  const answers = answersOf(detail);
  if (answers.length === 0) return null;
  return (
    <div className={styles.history} data-part="history">
      <h3>{text('scr13_review.history')}</h3>
      <ol>
        {answers.map((item) => {
          const state = stateOfOutcome(item.outcome);
          return (
            <li key={item.classification_id}>
              <p>
                <StateIcon state={state} /> <b>{stateName(state)}</b>
                {' · '}
                {text(`scr13_review.why.${item.reason_category}`)}
              </p>
              <p data-part="reason_text">{item.reason_text}</p>
              <p className={metrics.muted}>
                <TimestampWithOffset instant={item.classified_at} timeZone={timeZone} />
                {item.reinforced_reason && ` · ${text('scr13_review.history.reinforced')}`}
              </p>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

type Action = FindingDetail['actions'][number];

/** Paso 2: la acción comprometida, con quien responde y su último día. */
export function ActionRead({
  action,
  paused,
  overdue,
  timeZone,
  onNext,
  nextText,
}: {
  readonly action: Action | null;
  readonly paused: boolean;
  readonly overdue: boolean;
  readonly timeZone: string;
  readonly onNext: (() => void) | null;
  readonly nextText: string;
}): ReactNode {
  if (action === null) return <p>{text('scr13_steps.action.none')}</p>;
  return (
    <div className={styles.read} data-part="action_read">
      {paused && (
        <p className={styles.warning} role="note" data-part="paused">
          {text('scr13_steps.action.paused')}
        </p>
      )}
      <dl className={styles.summary}>
        <dt>{text('scr13_steps.action.what')}</dt>
        <dd>{action.action_description}</dd>
        {action.expected_outcome !== null && (
          <>
            <dt>{text('scr13_steps.action.expected')}</dt>
            <dd>{action.expected_outcome}</dd>
          </>
        )}
        <dt>{text('scr13_steps.action.kind')}</dt>
        <dd>{text(`scr13_steps.action.${action.action_type}`)}</dd>
        <dt>{text('scr13_steps.action.answers')}</dt>
        <dd data-part="assignee">{assigneeName(action.assignee_display_name)}</dd>
        <dt>{text(overdue ? 'scr13_steps.action.was_due' : 'scr13_steps.action.is_due')}</dt>
        <dd data-part="action_due">
          <DueDay dueAt={action.due_at} timeZone={timeZone} zone="header" />
          {!overdue && `, ${text('scr13_steps.action.end_of_day')}`}
        </dd>
      </dl>
      {onNext !== null && (
        <div className={styles.buttons}>
          <button type="button" className={metrics.primary} data-part="next_step" onClick={onNext}>
            {nextText} ›
          </button>
        </div>
      )}
    </div>
  );
}

/** Paso 3, a la vista: quién responde de la acción, su último día y si ya está encima (R-4). */
export function Owed({
  action,
  state,
  overdueDays,
  timeZone,
}: {
  readonly action: Action;
  readonly state: string;
  readonly overdueDays: number;
  readonly timeZone: string;
}): ReactNode {
  const name = action.assignee_display_name?.trim() ?? '';
  return (
    <div className={styles.owed} data-part="owed">
      <p>
        <b data-part="owed_by">
          {name === ''
            ? text('scr13_steps.action.owed_unknown')
            : fill('scr13_steps.action.owed', { name: personName(name) })}
        </b>
        {' · '}
        <span data-part="owed_day">
          {fill(
            state === 'overdue' ? 'scr13_steps.action.owed_was' : 'scr13_steps.action.owed_is',
            // El plazo es el fin exclusivo: el último día es el de antes (`DueDay`).
            {
              day: longDay(formatInTimeZone(Date.parse(action.due_at) - 1, timeZone, 'yyyy-MM-dd')),
            },
          )}
        </span>
      </p>
      <StatusChip
        state={state}
        overdueDays={overdueDays}
        dueAt={action.due_at}
        now={classifyClock().now()}
      />
    </div>
  );
}

/** Paso 3: las evidencias, como están en el expediente. */
export function EvidenceRead({
  evidences,
  timeZone,
  onNext,
  more,
}: {
  /** Añadir otra, o seguir con la que se dejó escrita. */
  readonly more: { readonly resumes: boolean; readonly onOpen: () => void } | null;
  readonly evidences: readonly RecordedEvidence[];
  readonly timeZone: string;
  readonly onNext: (() => void) | null;
}): ReactNode {
  return (
    <div className={styles.read} data-part="evidence_read">
      {evidences.map((each) => (
        <blockquote key={each.entryId} className={styles.quote}>
          «{each.description}»
          <small>
            {each.role} ·{' '}
            <TimestampWithOffset instant={each.performedAt} timeZone={timeZone} zone="header" />
            {each.attachments > 0 &&
              ` · ${counted('scr13_steps.evidence.photos', each.attachments)}`}
          </small>
        </blockquote>
      ))}
      <div className={styles.buttons}>
        {onNext !== null && (
          <button type="button" className={metrics.primary} data-part="next_step" onClick={onNext}>
            {text('scr13_steps.to_closure')} ›
          </button>
        )}
        {more !== null && (
          <button
            type="button"
            className={metrics.secondary}
            data-part="more_evidence"
            onClick={more.onOpen}
          >
            {text(`scr13_steps.evidence.${more.resumes ? 'resume' : 'add'}`)}
          </button>
        )}
      </div>
    </div>
  );
}

/** Paso 3 de lo que se declaró que no se puede cerrar: su medida y cuándo se vuelve a mirar. */
export function UnclosableRead({
  findingId,
  commitment,
  timeZone,
  canReopen,
  away,
}: {
  readonly canReopen: boolean;
  /** Lo que viaja a sus otras páginas, para volver aquí. */
  readonly away: { readonly observation: Stop; readonly origin: Origin | null };
  readonly findingId: string;
  readonly commitment: UnclosableCommitment | null;
  readonly timeZone: string;
}): ReactNode {
  return (
    <div className={styles.read} data-part="unclosable_read">
      {commitment === null ? (
        <p>{text('scr13_steps.unclosable.unread')}</p>
      ) : (
        <dl className={styles.summary}>
          <dt>{text('scr13_steps.unclosable.measure')}</dt>
          <dd>{commitment.compensatoryMeasure}</dd>
          <dt>{text('scr13_steps.unclosable.review')}</dt>
          {/* La fecha la eligió una persona y es el inicio de ese día: no es un plazo. */}
          <dd>
            <TimestampWithOffset
              instant={commitment.reviewDueAt}
              timeZone={timeZone}
              zone="header"
              dateOnly
            />
          </dd>
        </dl>
      )}
      <div className={styles.buttons}>
        <Link
          className={metrics.secondary}
          to={`/findings/${findingId}/loop/unclosable`}
          state={{ review: true, ...away }}
          data-part="unclosable_review"
        >
          {text('scr13_steps.unclosable.open')}
        </Link>
        {canReopen && (
          <Link
            className={metrics.secondary}
            to={`/findings/${findingId}/loop/reopening`}
            state={away}
            data-part="unclosable_reopen"
          >
            {text('scr13_steps.unclosable.reopen')}
          </Link>
        )}
      </div>
    </div>
  );
}

/** Paso 4: cuándo se hizo cada cosa y quién firmó. */
export function ClosureRead({
  detail,
  evidences,
  records,
  happened,
  timeZone,
  onReopen,
}: {
  readonly detail: FindingDetail;
  readonly evidences: readonly RecordedEvidence[];
  readonly records: readonly LedgerRecord[];
  readonly happened: string;
  readonly timeZone: string;
  readonly onReopen: (() => void) | null;
}): ReactNode {
  const signature = closureSignature(records);
  const at = (instant: string | null | undefined) =>
    instant == null ? (
      '—'
    ) : (
      <TimestampWithOffset instant={instant} timeZone={timeZone} zone="header" />
    );
  return (
    <div className={styles.read} data-part="closure_read">
      <dl className={styles.summary}>
        <dt>{text('scr13_steps.closure.happened')}</dt>
        <dd>{happened}</dd>
        <dt>{text('scr13_steps.step.action')}</dt>
        <dd>{at(detail.actions.at(-1)?.assigned_at)}</dd>
        <dt>{text('scr13_steps.step.evidence')}</dt>
        <dd>{at(evidences.at(-1)?.addedAt)}</dd>
        <dt>{text('scr13_steps.closure.signature')}</dt>
        <dd data-part="signature">
          {at(signature?.signedAt)}
          {signature?.signer != null && ` · ${signature.signer}`}
          {signature?.license != null && ` · ${signature.license}`}
        </dd>
      </dl>
      {onReopen !== null && (
        <p className={styles.aside}>
          {text('scr13_steps.reopening.ask')}{' '}
          <button type="button" className={styles.link} data-part="reopen" onClick={onReopen}>
            {text('scr13_steps.reopening.title')}
          </button>
        </p>
      )}
    </div>
  );
}
