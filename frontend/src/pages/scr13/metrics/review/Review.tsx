/**
 * Una observación en cuatro pasos (A-141): ¿pasó de verdad?, acción, evidencia, y cierre y firma. La
 * foto manda a la izquierda; el paso, a la derecha, con un solo botón principal.
 *
 * - Abrirla es una lectura auditada y hay **una** por apertura (`GET /loop/findings/{id}`), más la del
 *   expediente si su estado tiene algo en él. Nunca se pide la siguiente por adelantado.
 * - Manda el estado del servidor, no el del día descargado: de él salen los pasos (`steps.ts`) y solo
 *   se abre el que toca o uno ya hecho.
 * - Nada de lo que se registra se deshace: cada envío sale una vez y, si no se sabe si quedó, se
 *   comprueba antes de dejar repetirlo (`useEntry`). Lo escrito vive en la memoria de la sesión.
 * - No sabe de dónde se abrió: a qué sitio se vuelve y qué cola se recorre se lo dice quien la abre.
 * - Las teclas 1, 2 y 3 solo responden con el foco en el panel (WCAG 2.1.4), que lo recibe al abrir.
 */
import { formatInTimeZone } from 'date-fns-tz';
import {
  lazy,
  Suspense,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react';
import { Link } from 'react-router';

import { optionalText, submittedText } from '@/components/ReasonField/ReasonField';
import { useOpening } from '@/pages/scr09/classify/common';
import { DoubtNotice } from '@/pages/scr09/classify/DoubtNotice';
import {
  classifyClock,
  loopFailure,
  useFindingDetail,
  type FindingDetail,
} from '@/pages/scr09/classify/findingReads';
import {
  bodyOf,
  EMPTY_DRAFT,
  recordedIn,
  standingOf,
  useClassification,
  type Recorded,
} from '@/pages/scr09/classify/useClassification';
import { executionInstant } from '@/pages/scr09/loop/closure/dates';
import { unclosableCommitment } from '@/pages/scr09/loop/loopAccess';
import { useLastAction, useLoopConfiguration, useLoopRecords } from '@/pages/scr09/loop/loopReads';
import {
  closureIds,
  closureIn,
  committedIn,
  evidenceIn,
  evidenceOf,
  useActionWrite,
  useClosureWrite,
  useEvidenceWrite,
  useReopeningWrite,
  type Committed,
  type RecordedEvidence,
} from '@/pages/scr09/loop/loopWrites';
import { currentAction } from '@/pages/shared/actionState';
import { findingAccess } from '@/pages/shared/FindingActions';
import { helpsFor } from '@/pages/shared/helps';
import { ANSWERS } from '@/pages/shared/NextStepPanel';
import type { QueueKind } from '@/pages/shared/observationOrigin';
import { ScreenState } from '@/pages/shared/ScreenState';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import { duration, fill, longDay } from '../format';
import { StateIcon, stateName } from '../marks';
import metrics from '../metrics.module.css';
import type { ZoneDay } from '../phrases';
import {
  useWork,
  type ActionDraft,
  type AnswerDraft,
  type Entry,
  type EvidenceDraft,
  type Followed,
  type Landed,
} from '../work';
import { ActionStep, EMPTY_ACTION, EMPTY_REOPENING } from './ActionStep';
import { answered, AnswerStep } from './AnswerStep';
import { ClosureStep } from './ClosureStep';
import { EvidenceStep } from './EvidenceStep';
import { Facts } from './Facts';
import { Photos } from './Photos';
import { itemsOf, kindOf, nextIn, pendingOf, queueOf, stateOfOutcome, timeOf } from './queue';
import { ActionRead, AnswerRead, Answers, ClosureRead, EvidenceRead, UnclosableRead } from './Read';
import styles from './review.module.css';
import { SameAs } from './SameAs';
import { StepBar } from './StepBar';
import { walkOf, WITH_RECORDS, type Step } from './steps';
import { useEntry } from './useEntry';

const Cause = lazy(() => import('./Cause'));
const CannotClose = lazy(() => import('./CannotClose'));

export interface ReviewProps {
  readonly entry: ZoneDay;
  readonly id: string;
  /** El código de la zona: de él salen sus ayudas. */
  readonly code: string | null;
  readonly scope: string;
  readonly concession: string | null;
  readonly permissions: readonly string[];
  /** El sitio al que se vuelve, por su nombre. */
  readonly back: string;
  /** La cola que trae quien la abre, en su orden; sin ella, la de ese día de la zona. */
  readonly queue: { readonly kind: QueueKind; readonly ids: readonly string[] } | null;
  /** Se abre ya para cambiar la respuesta. */
  readonly adjusting: boolean;
  readonly onMove: (id: string) => void;
  readonly onClose: () => void;
  /**
   * Registrado: `next` es la siguiente de la cola, `null` para volver, o `undefined` si la persona se
   * queda donde está (aquí mismo, o en otro sitio si ya se fue).
   */
  readonly onLanded: (landed: Landed, next: string | null | undefined) => void;
  /** El día descargado ya no dice lo mismo que el servidor. */
  readonly onStale: () => void;
}

/** El servidor rechaza así lo que otra persona ya movió. */
const CLASH: ReadonlySet<string> = new Set([
  'loop_reason_required',
  'loop_transition_not_allowed',
  'loop_closure_requires_assigned_action',
]);

/** Donde se escribe, o lo que ya usa las flechas: el reproductor y las cajas que se desplazan. */
const BUSY =
  'input, textarea, select, [contenteditable], [role="toolbar"], [role="group"][tabindex="0"], [role="dialog"]';

const plainKey = (event: {
  readonly ctrlKey: boolean;
  readonly metaKey: boolean;
  readonly altKey: boolean;
  readonly shiftKey: boolean;
  readonly repeat: boolean;
}) => !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey && !event.repeat;

const busy = (target: EventTarget | null) =>
  target instanceof Element && target.closest(BUSY) !== null;

const NO_ANSWER: AnswerDraft = { ...EMPTY_DRAFT, help: null };

export default function Review(props: ReviewProps): ReactNode {
  const { entry, id, permissions, onMove, onClose, onLanded, onStale } = props;
  const { zone, day } = entry;
  const { principal } = useUiSession();
  const person = {
    id: principal?.user_id ?? '',
    name: principal?.display_name ?? '',
    license: principal?.professional_license ?? null,
  };
  const organizationId = principal?.organization.organization_id ?? '';
  const index = day.observations.findIndex((each) => each.finding_state_id === id);
  const observation = day.observations[index];
  const opening = useOpening();
  const context = {
    scope: props.scope,
    concession: props.concession,
    findingId: id,
    organizationId,
    permissions,
  };
  const detail = useFindingDetail(
    context,
    opening,
    // Si no está en el día, o la sesión no puede leerla, no se pide: nada que auditar.
    observation !== undefined,
  );
  const found = detail.data;
  const records = useLoopRecords(
    context,
    found,
    opening,
    found !== undefined && WITH_RECORDS.has(found.lifecycle_state),
  );
  const work = useWork();
  const titleId = useId();
  const root = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLElement>(null);
  const [kind] = useState(() => props.queue?.kind ?? kindOf(observation));
  const [adjusting, setAdjusting] = useState(props.adjusting);
  /** El paso que pidió la persona; sin pedir ninguno, el que toca. */
  const [asked, setAsked] = useState<Step | null>(props.adjusting ? 'answer' : null);
  /** Lo que no se pudo registrar porque otra persona se adelantó. */
  const [clash, setClash] = useState<Entry | null>(null);
  const [inside, setInside] = useState<'cause' | 'cannot_close' | 'reopening' | null>(null);
  /** El momento en que se abrió, para no pedir la hora de algo que se acaba de hacer. */
  const [openedAt] = useState(() =>
    formatInTimeZone(classifyClock().now(), zone.timezone, "yyyy-MM-dd'T'HH:mm"),
  );

  const here = useRef(true);
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false;
    };
  }, []);
  const focusPanel = () => {
    panel.current?.focus({ preventScroll: true });
  };
  /** El botón se bloquea al enviar y suelta el foco. */
  const refocus = () => {
    if (here.current && document.activeElement === document.body) focusPanel();
  };
  const reload = () => {
    detail.request();
    if (found !== undefined && WITH_RECORDS.has(found.lifecycle_state)) void records.refresh();
    setAdjusting(false);
    setAsked(null);
    setInside(null);
  };

  const action = found === undefined ? null : currentAction(found.actions);
  /** La que se acaba de registrar: cuenta ya, aunque el expediente tarde o no se pueda volver a leer. */
  const [proven, setProven] = useState<RecordedEvidence | null>(null);
  const read =
    action === null || records.data === undefined
      ? null
      : evidenceOf(records.data, action.action_id);
  const evidences =
    read === null ||
    proven === null ||
    proven.actionId !== action?.action_id ||
    read.some((each) => each.entryId === proven.entryId)
      ? read
      : [...read, proven];

  // --- La cola: la de quien la abrió o la de ese día.
  const all = props.queue?.ids ?? itemsOf(entry).map((item) => item.id);
  const waiting = props.queue?.ids ?? queueOf(entry, kind).map((item) => item.id);
  const others = waiting.filter((each) => each !== id);
  const next = nextIn(waiting, id, all);

  const where = {
    time: observation === undefined ? '' : timeOf(entry, observation),
    zoneId: zone.zone_id,
    day: day.day,
  };
  const landing = { id, ...where, zoneName: entry.name, left: others.length };
  const followed = (
    what: Followed['kind'],
    lifecycle: string,
    dueAt: string | null = null,
  ): Followed => ({ ...landing, kind: what, state: 'confirmed', lifecycle, dueAt });

  // --- Lo que se registra.
  const people = { organizationId, userId: person.id };
  const classification = useClassification(id);
  const actionWrite = useActionWrite(id);
  const evidenceWrite = useEvidenceWrite(found, action?.action_id ?? '', people);
  const closureWrite = useClosureWrite(found, people);
  const reopeningWrite = useReopeningWrite(id);
  const draft = work.draftOf(id, 'answer') ?? NO_ANSWER;
  const standing = standingOf(found?.lifecycle_state ?? null, found?.classification_count ?? 0);
  const clashed = (what: Entry) => {
    const writes = {
      answer: classification,
      action: actionWrite,
      evidence: evidenceWrite,
      closure: closureWrite,
      reopening: reopeningWrite,
    };
    // Lo que falló ya lo cuenta el aviso del choque.
    writes[what].reset();
    setClash(what);
    reload();
    if (what !== 'answer') return;
    setAsked('answer');
    setAdjusting(true);
  };
  const shared = { id, work, here, refocus, onElsewhere: reload };
  const answerEntry = useEntry({
    ...shared,
    entry: 'answer',
    write: classification.write,
    find: (now: FindingDetail, sent) => recordedIn(now, sent, person.id),
    onDone: (done: Recorded, present) => {
      work.remember({ answer: { id, draft: { ...draft, outcome: done.outcome } } });
      onLanded(
        {
          ...landing,
          left:
            props.queue !== null && kind === 'pending'
              ? others.length
              : pendingOf(entry, id).length,
          kind: 'answer',
          classificationId: done.classification_id,
          sequence: done.sequence_in_subject,
          outcome: done.outcome,
          state: stateOfOutcome(done.current_outcome),
          lifecycle: done.lifecycle_state,
          overtaken: done.overtaken,
        },
        // Al cambiar una respuesta la persona se queda, y ve cómo quedó.
        !present || standing.reclassification ? undefined : next,
      );
      if (present && standing.reclassification) reload();
    },
    onRefused: (code) => {
      if (CLASH.has(code) && !(standing.reclassification && code === 'loop_reason_required'))
        clashed('answer');
    },
    onAbsent: (now) => {
      if (now.classification_count !== found?.classification_count) clashed('answer');
    },
  });

  const moved = (what: Entry) => ({
    onRefused: (code: string) => {
      if (CLASH.has(code)) clashed(what);
    },
  });
  const changedSince = (what: Entry) => (now: FindingDetail) => {
    if (now.lifecycle_state !== found?.lifecycle_state) clashed(what);
  };
  const actionEntry = useEntry({
    ...shared,
    ...moved('action'),
    entry: 'action',
    write: actionWrite,
    find: committedIn,
    onDone: (done: Committed, present) => {
      work.remember({ action: actionDraft });
      onLanded(followed('action', done.lifecycle, done.dueAt), present ? next : undefined);
    },
    onAbsent: changedSince('action'),
  });
  const actionDraft = work.draftOf(id, 'action') ?? EMPTY_ACTION;

  const evidenceEntry = useEntry({
    ...shared,
    ...moved('evidence'),
    entry: 'evidence',
    write: evidenceWrite,
    find: (now, sent) => evidenceIn(now, sent, action?.action_id ?? '', person.id),
    onDone: (done, present) => {
      work.remember({ role: done.role });
      onLanded(followed('evidence', found?.lifecycle_state ?? 'action_assigned'), undefined);
      if (!present) return;
      setProven(done);
      // Cambia el expediente, no el hallazgo: solo se vuelve a pedir lo que cambió.
      void records.refresh();
      setAsked(null);
      focusPanel();
    },
  });

  const closureEntry = useEntry({
    ...shared,
    ...moved('closure'),
    entry: 'closure',
    write: closureWrite,
    find: (now, sent) => closureIn(now, sent, person.id),
    onDone: (_done, present) => {
      onLanded(followed('closure', 'closed'), present ? null : undefined);
    },
  });

  const reopeningDraft = work.draftOf(id, 'reopening') ?? EMPTY_REOPENING;
  const reopeningEntry = useEntry({
    ...shared,
    ...moved('reopening'),
    entry: 'reopening',
    write: reopeningWrite,
    find: committedIn,
    onDone: (done: Committed, present) => {
      const { type, description, days, assigneeId, assigneeName } = reopeningDraft;
      work.remember({ action: { type, description, days, assigneeId, assigneeName } });
      onLanded(followed('reopening', done.lifecycle, done.dueAt), undefined);
      if (!present) return;
      reload();
      focusPanel();
    },
    onAbsent: changedSince('reopening'),
  });

  // Lo que quedó en duda en una apertura anterior se resuelve con lo que lee esta.
  const solve = useRef<{ readonly detail: () => void; readonly records: () => void }>(undefined);
  useLayoutEffect(() => {
    solve.current = {
      detail: () => {
        answerEntry.solve(found);
        actionEntry.solve(found);
        reopeningEntry.solve(found);
      },
      records: () => {
        evidenceEntry.solve(records.data);
        closureEntry.solve(records.data);
      },
    };
  });
  useEffect(() => {
    solve.current?.detail();
  }, [found]);
  useEffect(() => {
    solve.current?.records();
  }, [records.data]);

  const listed = observation?.lifecycle_state;
  const differs = found !== undefined && listed !== undefined && found.lifecycle_state !== listed;
  const stale = useRef(onStale);
  useLayoutEffect(() => {
    stale.current = onStale;
  });
  useEffect(() => {
    if (differs) stale.current();
  }, [differs]);

  // Al abrirla, arriba y con el foco en el panel: las teclas ya responden.
  useEffect(() => {
    root.current?.scrollIntoView({ block: 'start' });
    panel.current?.focus({ preventScroll: true });
  }, []);

  const onKey = useRef<(event: KeyboardEvent) => void>(() => undefined);
  useLayoutEffect(() => {
    onKey.current = (event) => {
      const { target } = event;
      const within =
        target === document.body || (target instanceof Node && root.current?.contains(target));
      if (event.defaultPrevented || !plainKey(event) || within !== true || busy(target)) return;
      if (event.key === 'Escape') onClose();
      const delta = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
      const at = all.indexOf(id);
      const to = delta === 0 ? undefined : all[at === -1 ? 0 : at + delta];
      if (to !== undefined && to !== id) onMove(to);
    };
  });
  useEffect(() => {
    const listen = (event: KeyboardEvent) => {
      onKey.current(event);
    };
    document.addEventListener('keydown', listen);
    return () => {
      document.removeEventListener('keydown', listen);
    };
  }, []);

  const helps = helpsFor(props.code);
  const canAct = permissions.includes('actions.manage');
  const canSign = permissions.includes('findings.close_and_sign');
  const canClassify = permissions.includes('findings.classify');
  const configuration = useLoopConfiguration(
    { ...context, permissions: canAct ? permissions : [] },
    found?.plant_id ?? '',
  );
  const walk = walkOf(
    found ?? { lifecycle_state: listed ?? '', actions: [] },
    evidences === null ? null : evidences.length,
  );
  const shown = walk.steps.some(({ step, open }) => step === asked && open)
    ? (asked ?? walk.current)
    : walk.current;
  const status = walk.steps.find(({ step }) => step === shown)?.status;
  const actsNow = canAct && found !== undefined && shown === 'action' && status === 'todo';
  const lastOfZone = useLastAction(
    context,
    { plantId: found?.plant_id ?? '', zoneId: zone.zone_id },
    actsNow && work.lastAction === null && actionDraft.type === '',
  );

  if (observation === undefined)
    return (
      <div ref={root} className={styles.review} data-part="review">
        <section ref={panel} tabIndex={-1} className={metrics.card} aria-labelledby={titleId}>
          <p id={titleId} role="alert" data-part="not_in_day">
            {text('scr13_review.not_in_day')}
          </p>
          <button type="button" className={metrics.secondary} onClick={onClose}>
            ‹ {fill('scr13_steps.back', { place: props.back })}
          </button>
        </section>
      </div>
    );

  const state =
    found === undefined ? observation.state : stateOfOutcome(found.classification_outcome);
  const closed = found === undefined ? observation.closed : found.lifecycle_state === 'closed';
  const admits = findingAccess(found?.lifecycle_state ?? '');
  const mayAnswer = canClassify && !closed && found !== undefined;
  const changing = mayAnswer && admits.includes('reclassify');
  const asks = mayAnswer && (admits.includes('classify') || (changing && adjusting));
  const answering = shown === 'answer' && asks;
  const keep = <E extends Entry>(what: E, value: Parameters<typeof work.keep<E>>[2]) => {
    if (clash === what) setClash(null);
    work.keep(id, what, value, where);
  };
  const go = (step: Step | null) => {
    setAsked(step);
    setInside(null);
    setAdjusting(false);
    focusPanel();
  };

  const submitAnswer = () => {
    const body = bodyOf(draft);
    if (body !== null) answerEntry.submit(body, found?.classification_count ?? 0);
  };
  const actionBody = (from: ActionDraft) => ({
    action_type: from.type,
    action_description: submittedText(from.description),
    expected_outcome: null,
    assignee_user_id: from.assigneeId,
    deadline_days: from.days,
  });
  const beforeAction = (from: ActionDraft) => ({
    actionIds: (found?.actions ?? []).map((each) => each.action_id),
    assigneeName: from.assigneeName,
  });

  const evidenceDraft: EvidenceDraft = work.draftOf(id, 'evidence') ?? {
    description: '',
    performedAt: openedAt,
    role: work.lastRole,
    attachments: [],
  };
  const closureDraft = work.draftOf(id, 'closure') ?? {
    description: evidences?.at(-1)?.description ?? '',
  };
  const happened = [
    `${longDay(day.day)}, ${where.time}`,
    (observation.exposure_ms ?? 0) === 0 || zone.single_occupancy
      ? null
      : duration(observation.exposure_ms ?? 0),
    entry.name,
  ]
    .filter((part) => part !== null)
    .join(' · ');
  const signed = found?.analyses.findLast((each) => each.state === 'signed');
  const permissionNote = <p data-part="not_yours">{text('scr13_steps.not_yours')}</p>;

  let title = stateName(state);
  let hint: string | null = null;
  let body: ReactNode = null;
  if (found !== undefined && shown === 'answer') {
    if (asks) {
      title = text(changing ? 'scr13_review.adjust.title' : 'scr13_review.ask.title');
      hint = changing
        ? fill('scr13_review.adjust.hint', { state: stateName(state).toLocaleLowerCase('es-CO') })
        : helps.hint;
      body = (
        <>
          <AnswerStep
            standing={standing}
            pausesAction={action !== null}
            helps={helps}
            draft={draft}
            onDraft={(value) => {
              keep('answer', value.outcome === '' ? null : value);
            }}
            write={classification}
            locked={answerEntry.locked}
            sending={answerEntry.sending}
            failed={answerEntry.failed}
            offer={
              changing ? null : (
                <SameAs
                  entry={entry}
                  id={id}
                  said={work.said}
                  helps={helps}
                  onUse={(value) => {
                    keep('answer', value);
                    focusPanel();
                  }}
                />
              )
            }
            submitText={text(
              changing
                ? 'scr13_review.submit.change'
                : others.length > 0
                  ? 'scr13_steps.answer.next'
                  : 'scr13_review.submit.last',
            )}
            onSubmit={submitAnswer}
          />
          {changing && !answerEntry.locked && (
            <button
              type="button"
              className={styles.link}
              data-part="cancel_change"
              onClick={() => {
                keep('answer', null);
                go(null);
              }}
            >
              {text('scr13_review.adjust.cancel')}
            </button>
          )}
        </>
      );
    } else
      body = (
        <AnswerRead
          detail={found}
          timeZone={zone.timezone}
          canClassify={canClassify}
          permissions={permissions}
          onAction={
            walk.current === 'action' && canAct
              ? () => {
                  go('action');
                }
              : null
          }
          onChange={
            changing
              ? () => {
                  setAsked('answer');
                  setAdjusting(true);
                  focusPanel();
                }
              : null
          }
        />
      );
  } else if (found !== undefined && shown === 'action') {
    title = text(`scr13_steps.action.title_${status === 'todo' ? 'todo' : 'done'}`);
    if (status !== 'todo')
      body = (
        <ActionRead
          action={action ?? found.actions.at(-1) ?? null}
          paused={status === 'paused'}
          overdue={found.lifecycle_state === 'overdue'}
          timeZone={zone.timezone}
          onNext={
            walk.current === 'evidence' || walk.current === 'closure'
              ? () => {
                  go(null);
                }
              : null
          }
          nextText={text(
            walk.current === 'closure' ? 'scr13_steps.to_closure' : 'scr13_steps.to_evidence',
          )}
        />
      );
    else if (!canAct) body = permissionNote;
    else if (inside === 'cause') {
      title = text('scr13_steps.cause.title');
      hint = text('scr13_steps.cause.hint');
      body = (
        <Suspense fallback={<ScreenState state="loading" />}>
          <Cause
            findingId={id}
            onBack={() => {
              go('action');
            }}
            onSigned={(category) => {
              keep('action', {
                ...actionDraft,
                type: category === 'engineering' ? 'engineering' : 'process',
              });
              detail.request();
              go('action');
            }}
          />
        </Suspense>
      );
    } else {
      hint = text('scr13_steps.action.hint');
      body = (
        <>
          {signed?.root_cause_statement != null && (
            <p className={styles.quote} data-part="signed_cause">
              <b>{text('scr13_steps.cause.signed')}</b> «{signed.root_cause_statement}»
            </p>
          )}
          <ActionStep
            context={context}
            person={person}
            configuration={configuration.data}
            draft={actionDraft}
            onDraft={(value) => {
              keep('action', value);
            }}
            error={actionWrite.error}
            reset={actionWrite.reset}
            locked={actionEntry.locked}
            sending={actionEntry.sending}
            failed={actionEntry.failed}
            last={work.lastAction ?? lastOfZone.data ?? null}
            submitText={text(
              kind === 'no_action' && others.length > 0
                ? 'scr13_steps.action.next'
                : 'scr13_steps.action.submit',
            )}
            onSubmit={(value) => {
              actionEntry.submit(actionBody(value), beforeAction(value));
            }}
          >
            {permissions.includes('root_cause.analyze') && signed === undefined && (
              <p className={styles.aside}>
                {text('scr13_steps.cause.ask')}{' '}
                <button
                  type="button"
                  className={styles.link}
                  data-part="cause_open"
                  onClick={() => {
                    setInside('cause');
                    focusPanel();
                  }}
                >
                  {text('scr13_steps.cause.open')}
                </button>{' '}
                {text('scr13_steps.cause.optional')}
              </p>
            )}
          </ActionStep>
        </>
      );
    }
  } else if (found !== undefined && shown === 'evidence') {
    title = text(
      `scr13_steps.evidence.title_${status === 'recorded' ? 'done' : status === 'unclosable' ? 'unclosable' : 'todo'}`,
    );
    const commitment = status === 'unclosable' ? unclosableCommitment(records.data ?? []) : null;
    if (records.error !== null && records.data === undefined)
      body = (
        <Failure
          error={records.error}
          onRetry={() => {
            void records.refresh();
          }}
        />
      );
    else if (records.data === undefined) body = <ScreenState state="loading" />;
    else if (status === 'unclosable')
      body = <UnclosableRead findingId={id} commitment={commitment} timeZone={zone.timezone} />;
    else if (status === 'recorded')
      body = (
        <EvidenceRead
          evidences={evidences ?? []}
          timeZone={zone.timezone}
          onNext={
            walk.current === 'closure' && !closed
              ? () => {
                  go('closure');
                }
              : null
          }
        />
      );
    else if (!canAct) body = permissionNote;
    else if (inside === 'cannot_close') {
      title = text('scr13_steps.cannot_close.title');
      hint = text('scr13_steps.cannot_close.hint');
      body = (
        <Suspense fallback={<ScreenState state="loading" />}>
          <CannotClose
            context={{ ...context, principal, plants: [] }}
            detail={found}
            timeZone={zone.timezone}
            records={records.data}
            onBack={() => {
              go('evidence');
            }}
            onWritten={() => {
              reload();
              focusPanel();
            }}
          />
        </Suspense>
      );
    } else if (action !== null)
      body = (
        <EvidenceStep
          actionId={action.action_id}
          action={action.action_description}
          timeZone={zone.timezone}
          recorded={evidences ?? []}
          draft={evidenceDraft}
          onDraft={(value) => {
            keep('evidence', value);
          }}
          error={evidenceWrite.error}
          reset={evidenceWrite.reset}
          locked={evidenceEntry.locked}
          sending={evidenceEntry.sending}
          failed={evidenceEntry.failed}
          onSubmit={(value) => {
            keep('evidence', value);
            evidenceEntry.submit(
              {
                description: submittedText(value.description),
                performed_at: executionInstant(value.performedAt, zone.timezone) ?? '',
                performed_by_role: value.role.trim(),
                verification_note: optionalText(''),
                attachments: [...value.attachments],
              },
              (evidences ?? []).map((each) => each.entryId),
            );
          }}
        >
          <p className={metrics.muted}>
            {text('scr13_steps.cannot_close.ask')}{' '}
            <button
              type="button"
              className={styles.link}
              data-part="cannot_close_open"
              onClick={() => {
                setInside('cannot_close');
                focusPanel();
              }}
            >
              {text('scr13_steps.cannot_close.title')}
            </button>
          </p>
        </EvidenceStep>
      );
  } else if (found !== undefined && shown === 'closure') {
    title = text(`scr13_steps.closure.title_${closed ? 'done' : 'todo'}`);
    hint = closed ? null : text('scr13_steps.closure.hint');
    if (closed && inside === 'reopening') {
      title = text('scr13_steps.reopening.title');
      hint = text('scr13_steps.reopening.hint');
      body = (
        <>
          <ActionStep
            context={context}
            person={person}
            configuration={configuration.data}
            draft={reopeningDraft}
            onDraft={(value) => {
              keep('reopening', value);
            }}
            error={reopeningWrite.error}
            reset={reopeningWrite.reset}
            locked={reopeningEntry.locked}
            sending={reopeningEntry.sending}
            failed={reopeningEntry.failed}
            last={null}
            submitText={text('scr13_steps.reopening.submit')}
            onSubmit={(value) => {
              reopeningEntry.submit(
                { ...actionBody(value), reason_text: submittedText(value.reason) },
                beforeAction(value),
              );
            }}
          />
          <button
            type="button"
            className={styles.link}
            data-part="back_to_closure"
            onClick={() => {
              go('closure');
            }}
          >
            ‹ {text('scr13_steps.reopening.back')}
          </button>
        </>
      );
    } else if (closed)
      body = (
        <ClosureRead
          detail={found}
          evidences={evidences ?? []}
          records={records.data ?? []}
          happened={happened}
          timeZone={zone.timezone}
          onReopen={
            canAct
              ? () => {
                  setInside('reopening');
                  focusPanel();
                }
              : null
          }
        />
      );
    else if (!canSign) body = permissionNote;
    else
      body = (
        <ClosureStep
          happened={happened}
          decided={action?.action_description ?? ''}
          done={evidences?.at(-1)?.description ?? ''}
          signer={person}
          draft={closureDraft}
          onDraft={(value) => {
            keep('closure', value);
          }}
          error={closureWrite.error}
          reset={closureWrite.reset}
          locked={closureEntry.locked}
          sending={closureEntry.sending}
          failed={closureEntry.failed}
          onSubmit={(value) => {
            // Aunque nadie tocara lo que venía escrito: si se va con el envío en duda, queda dónde estaba.
            keep('closure', value);
            closureEntry.submit(
              {
                closure_description: submittedText(value.description),
                verification_note: null,
                professional_license: person.license,
              },
              closureIds(records.data ?? []),
            );
          }}
        />
      );
  }

  /** El formulario que está abierto: lo escrito en él ya se ve. */
  const writing: Entry | null = answering
    ? 'answer'
    : shown === 'closure' && closed
      ? inside === 'reopening'
        ? 'reopening'
        : null
      : shown !== 'answer' && status === 'todo' && inside === null
        ? shown
        : null;
  /** Lo que se quiso registrar y otra persona se adelantó: si ya no hay dónde, se enseña. */
  const unsent = clash === writing ? null : clash;
  const lost = unsent === null ? null : work.draftOf(id, unsent);
  const lostText = lost === null ? '' : 'reason' in lost ? lost.reason : lost.description;
  const own = found?.classifications.at(-1)?.classified_by.user_id === person.id;
  return (
    <div ref={root} className={styles.review} data-part="review">
      <div className={styles.top} data-part="queue">
        <button type="button" className={metrics.secondary} data-part="back" onClick={onClose}>
          ‹ {fill('scr13_steps.back', { place: props.back })}
        </button>
        <h2 id={titleId} className={styles.title}>
          {fill('scr13_review.title', {
            zone: entry.name,
            day: longDay(day.day),
            time: where.time,
          })}
        </h2>
        {kind !== null && waiting.length > 0 && (
          <span className={metrics.muted} data-part="left" data-value={waiting.length}>
            {fill(`scr13_steps.queue.${kind}`, { count: waiting.length })}
          </span>
        )}
        {next !== null && kind !== null && (
          <button
            type="button"
            className={metrics.secondary}
            data-part="skip"
            onClick={() => {
              onMove(next);
            }}
          >
            {text('scr13_steps.queue.skip')} ›
          </button>
        )}
      </div>
      <StepBar
        steps={
          found === undefined ? walk.steps.map((each) => ({ ...each, open: false })) : walk.steps
        }
        shown={shown}
        answer={stateName(state)}
        onStep={(step) => {
          setAsked(step);
          setInside(null);
          setAdjusting(false);
        }}
      />
      <div className={styles.columns}>
        <section className={`${metrics.card ?? ''} ${styles.what ?? ''}`} aria-labelledby={titleId}>
          <div className={metrics.head}>
            <p className={metrics.muted} data-part="condition">
              {found?.standard.declared_text ?? found?.standard.title_es ?? zone.standard_es}
            </p>
            <span className={styles.chip} data-part="state" data-state={state}>
              <StateIcon state={state} />
              <b>{closed ? text('scr13_day.state.closed') : stateName(state)}</b>
            </span>
          </div>
          {detail.error !== null ? (
            <Failure error={detail.error} onRetry={detail.request} />
          ) : found === undefined ? (
            <ScreenState state="loading" />
          ) : (
            <Photos detail={found} timeZone={zone.timezone} permissions={permissions} />
          )}
        </section>
        {/* El foco en el panel es lo que enciende las teclas de respuesta. */}
        {/* eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions */}
        <section
          ref={panel}
          tabIndex={-1}
          className={styles.panel}
          aria-labelledby={`${titleId}-panel`}
          aria-describedby={titleId}
          data-part="panel"
          data-step={shown}
          onKeyDown={(event: ReactKeyboardEvent) => {
            const answer = ANSWERS[['1', '2', '3'].indexOf(event.key)];
            if (!answering || answerEntry.locked || answer === undefined) return;
            if (!plainKey(event) || busy(event.target)) return;
            event.preventDefault();
            classification.reset();
            keep('answer', answered(draft, answer, helps));
          }}
        >
          <div>
            <h2 id={`${titleId}-panel`}>{title}</h2>
            {hint !== null && (
              <p className={metrics.muted} data-part="hint">
                {hint}
              </p>
            )}
          </div>
          {clash !== null && !detail.isFetching && (
            <div role="alert" className={styles.warning} data-part="clash">
              <p>{text(clash === 'answer' ? 'scr13_review.clash' : 'scr13_steps.clash')}</p>
              <p>
                {lost === null
                  ? text('scr13_review.clash.kept')
                  : fill('scr13_review.clash.written', { reason: lostText })}
              </p>
            </div>
          )}
          {[
            { what: 'answer' as const, entry: answerEntry },
            { what: 'entry' as const, entry: actionEntry },
            { what: 'entry' as const, entry: evidenceEntry },
            { what: 'entry' as const, entry: closureEntry },
            { what: 'entry' as const, entry: reopeningEntry },
          ].map(
            ({ what, entry: each }, position) =>
              each.doubt !== null && (
                <DoubtNotice
                  key={position}
                  className={styles.warning}
                  what={what}
                  sent={each.doubt.sent}
                  checking={each.doubt.checking}
                  onCheck={each.check as never}
                />
              ),
          )}
          {clash === null &&
            !own &&
            differs &&
            observation.state === 'pending' &&
            state !== 'pending' && (
              <p role="status" className={styles.warning} data-part="already">
                {text('scr13_review.already')}
              </p>
            )}
          {found === undefined && detail.error === null ? <ScreenState state="loading" /> : body}
        </section>
        <section className={`${metrics.card ?? ''} ${styles.around ?? ''}`} data-part="facts">
          <Facts entry={entry} index={index} />
          <details data-part="rule">
            <summary>{text('scr13_steps.rule')}</summary>
            {zone.standard_es !== null && <p>{zone.standard_es}</p>}
            {found !== undefined && <Answers detail={found} timeZone={zone.timezone} />}
            <p className={metrics.muted}>
              <Link to={`/findings/${id}`} data-part="full_detail">
                {text('scr13_review.full_detail')} ›
              </Link>{' '}
              {text('scr13_review.audited')}
            </p>
          </details>
        </section>
      </div>
    </div>
  );
}

function Failure({
  error,
  onRetry,
}: {
  readonly error: Error;
  readonly onRetry: () => void;
}): ReactNode {
  const failure = loopFailure(error);
  return failure === 'error' ? (
    <ScreenState state="error" onRetry={onRetry} />
  ) : (
    <ScreenState state={failure} />
  );
}
