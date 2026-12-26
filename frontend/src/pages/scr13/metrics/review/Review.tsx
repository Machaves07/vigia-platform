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
 * - Una dudosa no está en el día medido (7E): se abre con su detalle por sí solo, `measured` es `null`
 *   y de ella no se dice ninguna exposición ni se suma a la de nadie.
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
import { Link, useLocation, useNavigate } from 'react-router';

import { guardChunkLoad } from '@/app/chunkLoadGuard';
import { optionalText, submittedText } from '@/components/ReasonField/ReasonField';
import { useOpening } from '@/pages/scr09/classify/common';
import { DoubtNotice } from '@/pages/scr09/classify/DoubtNotice';
import { isWaiting, outcomeOf } from '@/pages/scr09/classify/doubtful';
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
  controlIds,
  controlIn,
  closureIn,
  committedIn,
  evidenceIn,
  useActionWrite,
  useClosureWrite,
  useControlWrite,
  useEvidenceWrite,
  useReopeningWrite,
  type Committed,
} from '@/pages/scr09/loop/loopWrites';
import { evidenceOf, type RecordedEvidence } from '@/pages/scr09/loop/solutionEvidence';
import { currentAction } from '@/pages/shared/actionState';
import { protectionText } from '@/pages/shared/controlText';
import { findingAccess } from '@/pages/shared/FindingActions';
import { fixedHelp, helpsFor, type ZoneHelps } from '@/pages/shared/helps';
import { ANSWERS } from '@/pages/shared/NextStepPanel';
import type { InterimControlBody } from '@/pages/scr09/loop/loopReads';
import { opensSteps, stopOf } from '@/pages/shared/observationDoor';
import { readOrigin, type QueueKind, type Stop } from '@/pages/shared/observationOrigin';
import { ScreenState } from '@/pages/shared/ScreenState';
import { allowedOn, TrialNote } from '@/pages/shared/Trial';
import { useUiSession } from '@/state/session';
import { loadScreenTexts, text } from '@/texts';
import { fill, longDay } from '../format';
import { figureOf } from '@/pages/shared/inZone';
import { StateIcon, stateName } from '../marks';
import metrics from '../metrics.module.css';
import type { ZoneDay } from '../phrases';
import {
  isOpen,
  isWritten,
  textOf,
  useWork,
  type ActionDraft,
  type AnswerDraft,
  type ControlDraft,
  type Drafts,
  type Entry,
  type EvidenceDraft,
  type Followed,
  type Landed,
  type Written,
} from '../work';
import { ActionStep, EMPTY_ACTION, EMPTY_REOPENING } from './ActionStep';
import { answered, AnswerStep } from './AnswerStep';
import { ClosureStep } from './ClosureStep';
import { controlDraft, controlsOf, reviewDays } from './control';
import { ControlBox } from './ControlBox';
import { EvidenceStep } from './EvidenceStep';
import { DoubtFacts, hasPhotos, NoPhotos, WhyDoubtful } from './Doubt';
import { Facts } from './Facts';
import { Photos } from './Photos';
import { itemsOf, kindOf, nextIn, pendingOf, queueOf, stateOfOutcome, timeOf } from './queue';
import {
  ActionRead,
  AnswerRead,
  Answers,
  ClosureRead,
  EvidenceRead,
  Owed,
  UnclosableRead,
} from './Read';
import styles from './review.module.css';
import { SameAs } from './SameAs';
import { StepBar } from './StepBar';
import { walkOf, WITH_ACTION, WITH_RECORDS, type Step } from './steps';
import { useEntry } from './useEntry';

const Cause = lazy(() => guardChunkLoad(() => import('./Cause')));
/** El control temporal, con sus palabras: solo hace falta al abrirlo. */
const ControlStep = lazy(() =>
  guardChunkLoad(async () => ({ default: (await import('./ControlStep')).ControlStep })),
);
/** Con las palabras del detalle, que esta pantalla solo necesita aquí. */
const Technical = lazy(() =>
  guardChunkLoad(async () => {
    await loadScreenTexts(['SCR-08']);
    return import('./Technical');
  }),
);

/** Dónde y qué día fue: lo único del día que vale para cualquiera, esté medida o no. */
export interface Place {
  readonly name: string;
  readonly zone: Pick<ZoneDay['zone'], 'zone_id' | 'timezone' | 'standard_es' | 'single_occupancy'>;
  readonly day: Pick<ZoneDay['day'], 'day'>;
}

export interface ReviewProps {
  readonly entry: Place;
  /** El día medido en el que está; `null` en una dudosa, que no está en ninguno. */
  readonly measured: ZoneDay | null;
  readonly id: string;
  /** El código de la zona: de él salen sus ayudas. */
  readonly code: string | null;
  readonly scope: string;
  readonly concession: string | null;
  readonly permissions: readonly string[];
  /** El sitio al que se vuelve, por su nombre. */
  readonly back: string;
  /** La cola que trae quien la abre, en su orden; sin ella, la de ese día de la zona. */
  readonly queue: {
    readonly kind: QueueKind;
    readonly ids: readonly string[];
    /** Con las ya respondidas: de ahí sale cuál sigue. */
    readonly all?: readonly string[];
  } | null;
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
  /** Sin día medido: su detalle dice que es de otra zona o de otro día que la dirección. */
  readonly onMisplaced?: (stop: Stop) => void;
}

/** El servidor rechaza así lo que otra persona ya movió. */
const CLASH: ReadonlySet<string> = new Set([
  'loop_reason_required',
  'loop_transition_not_allowed',
  'loop_closure_requires_assigned_action',
]);

/** Lo terminado tiene su hoja de vida: todo lo que pasó con ella, de principio a fin. */
const FINISHED: ReadonlySet<string> = new Set(['closed', 'discarded', 'controlled_risk']);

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

/** Se viene de «Soluciones en curso» a poner o revisar el control temporal. */
const asksControl = (state: unknown): boolean =>
  typeof state === 'object' && state !== null && 'control' in state && state.control === true;

const NO_ANSWER: AnswerDraft = { ...EMPTY_DRAFT, help: null };

export default function Review(props: ReviewProps): ReactNode {
  const { entry, measured, id, onMove, onClose, onLanded, onStale } = props;
  const { zone, day } = entry;
  const location = useLocation();
  const navigate = useNavigate();
  const { principal } = useUiSession();
  const person = {
    id: principal?.user_id ?? '',
    name: principal?.display_name ?? '',
    license: principal?.professional_license ?? null,
  };
  const organizationId = principal?.organization.organization_id ?? '';
  const index = measured?.day.observations.findIndex((each) => each.finding_state_id === id) ?? -1;
  const observation = measured?.day.observations[index];
  const opening = useOpening(id);
  const context = {
    scope: props.scope,
    concession: props.concession,
    findingId: id,
    organizationId,
    permissions: props.permissions,
  };
  const detail = useFindingDetail(
    context,
    opening,
    // Si no está en el día, o la sesión no puede leerla, no se pide: nada que auditar.
    measured === null || observation !== undefined,
  );
  const found = detail.data;
  /** Del ensayo (A-152): se ve entera y no se le pide nada. */
  const trial = found?.trial === true;
  const permissions = allowedOn(props.permissions, found?.trial);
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
  const [ownKind] = useState(() => kindOf(observation));
  const kind = props.queue?.kind ?? ownKind;
  const [adjusting, setAdjusting] = useState(props.adjusting);
  /** El paso que pidió la persona; sin pedir ninguno, el que toca. */
  const [asked, setAsked] = useState<Step | null>(
    props.adjusting ? 'answer' : asksControl(location.state) ? 'evidence' : null,
  );
  /** Lo que no se pudo registrar porque otra persona se adelantó. */
  const [clash, setClash] = useState<Entry | null>(null);
  /** Dentro del paso. Lo que se dejó a medias se abre donde estaba. */
  const [inside, setInside] = useState<'cause' | 'control' | 'reopening' | 'more_evidence' | null>(
    () =>
      work.draftOf(id, 'cause') !== null
        ? 'cause'
        : work.draftOf(id, 'control') !== null || asksControl(location.state)
          ? 'control'
          : null,
  );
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
  const controls =
    action === null || records.data === undefined
      ? null
      : controlsOf(records.data, action.action_id);
  const control = controls?.at(-1) ?? null;
  const evidences =
    read === null ||
    proven === null ||
    proven.actionId !== action?.action_id ||
    read.some((each) => each.entryId === proven.entryId)
      ? read
      : [...read, proven];

  // --- La cola: la de quien la abrió o la de ese día.
  const all =
    props.queue?.all ??
    props.queue?.ids ??
    (measured === null ? [] : itemsOf(measured).map((item) => item.id));
  const waiting =
    props.queue?.ids ?? (measured === null ? [] : queueOf(measured, kind).map((item) => item.id));
  const others = waiting.filter((each) => each !== id);
  const next = nextIn(waiting, id, all);

  const where = {
    time:
      measured !== null && observation !== undefined
        ? timeOf(measured, observation)
        : found === undefined
          ? ''
          : shownTime(found, zone.timezone),
    zoneId: zone.zone_id,
    day: day.day,
    ...(measured === null ? { doubtful: true as const } : {}),
  };
  /** Espera una respuesta de la cola, y la persona puede darla (7E). */
  const doubtful = isWaiting(found);
  const resolving = doubtful && permissions.includes('review_queue.resolve');
  const landing = { id, ...where, zoneName: entry.name, left: others.length, changed: false };
  const followed = (
    what: Followed['kind'],
    lifecycle: string,
    dueAt: string | null = null,
  ): Followed => ({ ...landing, kind: what, state: 'confirmed', lifecycle, dueAt });

  // --- Lo que se registra.
  const people = { organizationId, userId: person.id };
  const classification = useClassification(id, doubtful ? found.subject_id : null);
  const actionWrite = useActionWrite(id);
  const evidenceWrite = useEvidenceWrite(found, action?.action_id ?? '', people);
  const closureWrite = useClosureWrite(found, people);
  const reopeningWrite = useReopeningWrite(id);
  const controlWrite = useControlWrite(found, action?.action_id ?? '', people);
  const standing = standingOf(found?.lifecycle_state ?? null, found?.classification_count ?? 0);
  const written = work.draftOf(id, 'answer') ?? NO_ANSWER;
  // Si otra persona la movió, la respuesta elegida puede no caber ya: se elige otra vez; la frase queda.
  const draft: AnswerDraft =
    (standing.suspends && written.outcome === 'confirmed') ||
    (standing.resumes && written.outcome !== 'confirmed')
      ? { ...written, outcome: '', category: '', help: null }
      : written;
  const helps =
    measured !== null || found === undefined
      ? helpsFor(props.code)
      : withUnseen(helpsFor(props.code), hasPhotos(found));
  const fixed = fixedHelp(helps, draft);
  /** Lo que se registra: la frase fija de la ayuda elegida o, si no, la de la persona. */
  const said: AnswerDraft = fixed === null ? draft : { ...draft, reason: fixed.sentence };
  const clashed = (what: Entry) => {
    const writes = {
      answer: classification,
      action: actionWrite,
      evidence: evidenceWrite,
      closure: closureWrite,
      reopening: reopeningWrite,
      control: controlWrite,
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
  const confirms = (done: Recorded) => doubtful && done.outcome === 'confirmed';
  const answerEntry = useEntry({
    ...shared,
    entry: 'answer',
    write: classification.write,
    find: (now: FindingDetail, sent) => recordedIn(now, sent, person.id),
    onDone: (done: Recorded, present, changed) => {
      work.remember({ answer: { id, draft: { ...said, outcome: done.outcome } } });
      onLanded(
        {
          ...landing,
          changed,
          left:
            measured === null || (props.queue !== null && kind === 'pending')
              ? others.length
              : pendingOf(measured, id).length,
          kind: 'answer',
          classificationId: done.classification_id,
          sequence: done.sequence_in_subject,
          outcome: done.outcome,
          state: stateOfOutcome(done.current_outcome),
          lifecycle: done.lifecycle_state,
          overtaken: done.overtaken,
        },
        // Al cambiar una respuesta la persona se queda, y ve cómo quedó.
        // Una dudosa confirmada sigue a su acción, aquí mismo.
        !present || standing.reclassification || confirms(done) ? undefined : next,
      );
      if (present && (standing.reclassification || confirms(done))) reload();
      if (present && confirms(done)) focusPanel();
    },
    onRefused: (code) => {
      if (CLASH.has(code) && !(standing.reclassification && code === 'loop_reason_required'))
        clashed('answer');
    },
    onAbsent: (now) => {
      if (now.classification_count !== found?.classification_count || (doubtful && !isWaiting(now)))
        clashed('answer');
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
    onDone: (done: Committed, present, changed) => {
      work.remember({ action: actionDraft });
      onLanded(
        { ...followed('action', done.lifecycle, done.dueAt), changed },
        present ? next : undefined,
      );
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
    onDone: (done, present, changed) => {
      work.remember({ role: done.role });
      onLanded(
        { ...followed('evidence', found?.lifecycle_state ?? 'action_assigned'), changed },
        undefined,
      );
      if (!present) return;
      setProven(done);
      // Cambia el expediente, no el hallazgo: solo se vuelve a pedir lo que cambió.
      void records.refresh();
      setAsked(null);
      setInside(null);
      focusPanel();
    },
  });

  const closureEntry = useEntry({
    ...shared,
    ...moved('closure'),
    entry: 'closure',
    write: closureWrite,
    find: (now, sent) => closureIn(now, sent, person.id),
    onDone: (_done, present, changed) => {
      onLanded({ ...followed('closure', 'closed'), changed }, present ? null : undefined);
    },
  });

  const reopeningDraft = work.draftOf(id, 'reopening') ?? EMPTY_REOPENING;
  const reopeningEntry = useEntry({
    ...shared,
    ...moved('reopening'),
    entry: 'reopening',
    write: reopeningWrite,
    find: committedIn,
    onDone: (done: Committed, present, changed) => {
      const { type, description, days, assigneeId, assigneeName } = reopeningDraft;
      work.remember({ action: { type, description, days, assigneeId, assigneeName } });
      onLanded({ ...followed('reopening', done.lifecycle, done.dueAt), changed }, undefined);
      if (!present) return;
      reload();
      focusPanel();
    },
    onAbsent: changedSince('reopening'),
  });

  const controlEntry = useEntry({
    ...shared,
    ...moved('control'),
    entry: 'control',
    write: controlWrite,
    find: (now, sent) => controlIn(now, sent, action?.action_id ?? '', person.id),
    onDone: (_done, present, changed) => {
      onLanded(
        { ...followed('control', found?.lifecycle_state ?? 'action_assigned'), changed },
        undefined,
      );
      if (!present) return;
      // Ni el estado ni la fecha cambian: solo hay un registro más en el expediente.
      void records.refresh();
      setInside(null);
      focusPanel();
      // Se vino a esto y ya está: al recargar no se vuelve a abrir el formulario.
      if (asksControl(location.state))
        void navigate(
          { pathname: location.pathname, search: location.search },
          { replace: true, state: { ...(location.state as object), control: false } },
        );
    },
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
        controlEntry.solve(records.data);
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

  // Sin el día, la dirección puede traer otra zona u otro día: manda lo que dice su detalle.
  const place = found === undefined || measured !== null ? null : stopOf(found, zone.timezone);
  const misplaced =
    place !== null &&
    (place.zoneId !== zone.zone_id || place.day !== day.day || place.doubtful !== true)
      ? JSON.stringify(place)
      : null;
  const relocate = useRef(props.onMisplaced);
  useLayoutEffect(() => {
    relocate.current = props.onMisplaced;
  });
  useEffect(() => {
    if (misplaced !== null) relocate.current?.(JSON.parse(misplaced) as Stop);
  }, [misplaced]);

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

  // Quien la responde tiene aquí todo lo que había en la pantalla anterior (R-1).
  const steps = opensSteps(new Set(props.permissions));
  const [technical, setTechnical] = useState(false);
  const canAct = permissions.includes('actions.manage');
  const canSign = permissions.includes('findings.close_and_sign');
  const canClassify = permissions.includes('findings.classify');
  const configuration = useLoopConfiguration(
    { ...context, permissions: canAct ? permissions : [] },
    found?.plant_id ?? '',
  );
  const walk = walkOf(
    found ?? { lifecycle_state: listed ?? (measured === null ? 'in_review' : ''), actions: [] },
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

  if (measured !== null && observation === undefined)
    return (
      <div ref={root} className={styles.review} data-part="review">
        <section ref={panel} tabIndex={-1} className={metrics.card} aria-labelledby={titleId}>
          <p id={titleId} role="alert" data-part="not_in_day">
            {text('scr13_review.not_in_day')}
          </p>
          <div className={styles.buttons}>
            <button type="button" className={metrics.secondary} onClick={onClose}>
              ‹ {fill('scr13_steps.back', { place: props.back })}
            </button>
            {permissions.includes('findings.read') && (
              <Link
                className={metrics.secondary}
                to={`/findings/${id}`}
                state={{ whole: true, origin: readOrigin(location.state) }}
                data-part="whole"
              >
                {text('scr13_review.not_in_day.whole')}
              </Link>
            )}
          </div>
        </section>
      </div>
    );

  /** Lo que viaja a sus otras páginas, para volver aquí tal como estaba. */
  const away = {
    observation: {
      id,
      zoneId: zone.zone_id,
      day: day.day,
      ...(measured === null ? { doubtful: true } : {}),
    } satisfies Stop,
    origin: readOrigin(location.state),
  };
  const state =
    found === undefined ? (observation?.state ?? 'pending') : stateOfOutcome(outcomeOf(found));
  const closed =
    found === undefined ? observation?.closed === true : found.lifecycle_state === 'closed';
  /** Recién respondida: su detalle se está volviendo a leer y todavía dice que espera. */
  const settling = doubtful && work.said.has(id);
  const admits = findingAccess(found?.lifecycle_state ?? '');
  const mayAnswer = canClassify && !closed && found !== undefined;
  const changing = mayAnswer && admits.includes('reclassify');
  const asks = mayAnswer && (admits.includes('classify') || resolving || (changing && adjusting));
  const answering = shown === 'answer' && asks;
  const keep = <E extends Written>(
    what: E,
    change: (now: Drafts[E] | null) => Drafts[E] | null,
  ) => {
    if (clash === what) setClash(null);
    work.keep(id, what, change, where);
  };
  /** Cambia lo escrito en `what` a partir de lo que hay ahora; sin nada, de `blank`. */
  const edit =
    <E extends Written>(what: E, blank: Drafts[E]) =>
    (change: (now: Drafts[E]) => Drafts[E]) => {
      keep(what, (now) => {
        const from = now ?? blank;
        const next = change(from);
        return next === from ? now : next;
      });
    };
  /** Lo que el servidor admite desde donde está: una confirmada no se vuelve a confirmar. */
  const offered = !changing
    ? ANSWERS
    : ANSWERS.filter((answer) =>
        standing.suspends ? answer !== 'confirmed' : !standing.resumes || answer === 'confirmed',
      );
  const go = (step: Step | null) => {
    setAsked(step);
    setInside(null);
    setAdjusting(false);
    focusPanel();
  };

  const discard = (what: Written) => {
    keep(what, () => null);
    focusPanel();
  };

  const submitAnswer = () => {
    const body = bodyOf(said);
    if (body !== null) answerEntry.submit(body, found?.classification_count ?? 0);
  };
  const actionBody = (from: ActionDraft) => ({
    action_type: from.type,
    action_description: submittedText(from.description),
    expected_outcome: optionalText(from.expected ?? ''),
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
    // Lo recordado solo si es uno de los cargos de la planta: con lista, no se arrastra lo escrito.
    role:
      (helps.jobTitles?.length ?? 0) === 0 || helps.jobTitles?.includes(work.lastRole) === true
        ? work.lastRole
        : '',
    attachments: [],
    photo: null,
  };
  const now = classifyClock().now();
  const today = formatInTimeZone(now, zone.timezone, 'yyyy-MM-dd');
  const controlDays = {
    usual: configuration.data?.interim_control_review_default_days ?? 15,
    most: configuration.data?.interim_control_review_max_days ?? 30,
  };
  const blankControl = controlDraft(control);
  const controlNow = work.draftOf(id, 'control') ?? blankControl;
  const submitControl = (value: ControlDraft) => {
    if (value.protection === '' || value.missing === '' || value.works !== 'yes') return;
    keep('control', () => value);
    const [attachment] = value.attachments;
    const protection = value.protection as InterimControlBody['protection'];
    controlEntry.submit(
      {
        works_on_site: true,
        protection,
        protection_detail: protection === 'other' ? submittedText(value.protectionDetail) : null,
        missing: value.missing as InterimControlBody['missing'],
        missing_detail: value.missing === 'other' ? submittedText(value.missingDetail) : null,
        review_days: reviewDays(value, today, controlDays.most) ?? null,
        previous_control_id: control?.controlId ?? null,
        photo:
          attachment === undefined
            ? null
            : {
                attachment,
                description: fill('scr13_control.photo_said', {
                  protection: protectionText(value),
                }),
                performed_by_role: text('scr13_control.photo_who'),
              },
      },
      controlIds(records.data ?? []),
    );
  };
  const closureDraft = work.draftOf(id, 'closure') ?? {
    description: evidences?.at(-1)?.description ?? '',
  };
  const happened = [
    `${longDay(day.day)}, ${where.time}`,
    // La cifra de la observación es su tiempo en zona (R-EXP-8); en zona unipersonal, ninguna.
    (() => {
      const said =
        observation === undefined ? null : figureOf(observation, zone.single_occupancy).value;
      return said === null ? null : fill('scr13_review.happened_in_zone', { duration: said });
    })(),
    entry.name,
  ]
    .filter((part) => part !== null)
    .join(' · ');
  const signed = found?.analyses.findLast((each) => each.state === 'signed');
  const permissionNote = trial ? null : (
    <p data-part="not_yours">{text('scr13_steps.not_yours')}</p>
  );

  const controlForm = (): ReactNode => {
    title = text(`scr13_control.title_${control === null ? 'new' : 'again'}`);
    hint = text('scr13_control.hint');
    return (
      <Suspense fallback={<ScreenState state="loading" />}>
        <ControlStep
          actionId={action?.action_id ?? ''}
          action={action?.action_description ?? ''}
          today={today}
          days={controlDays}
          again={control !== null}
          draft={controlNow}
          onDraft={edit('control', blankControl)}
          error={controlWrite.error}
          reset={controlWrite.reset}
          locked={controlEntry.locked}
          sending={controlEntry.sending}
          failed={controlEntry.failed}
          onSubmit={submitControl}
        >
          <p>
            <button
              type="button"
              className={styles.link}
              data-part="back_to_evidence"
              onClick={() => {
                go('evidence');
              }}
            >
              ‹ {text('scr13_control.back')}
            </button>
          </p>
        </ControlStep>
      </Suspense>
    );
  };

  /** Otra evidencia, además de la registrada. */
  const adding = status === 'recorded' && inside === 'more_evidence' && canAct;

  let title = stateName(state);
  let hint: string | null = null;
  let body: ReactNode = null;
  if (found !== undefined && shown === 'answer') {
    if (settling) body = detail.error === null ? <ScreenState state="loading" /> : null;
    else if (asks) {
      title = text(changing ? 'scr13_review.adjust.title' : 'scr13_review.ask.title');
      hint = changing
        ? fill('scr13_review.adjust.hint', { state: stateName(state).toLocaleLowerCase('es-CO') })
        : // Sin fotos no se le pide que las mire, sea dudosa u observación normal.
          hasPhotos(found)
          ? helps.hint
          : null;
      body = (
        <>
          {measured === null && <WhyDoubtful detail={found} waiting={doubtful} />}
          <AnswerStep
            standing={standing}
            pausesAction={action !== null}
            helps={helps}
            offered={offered}
            draft={draft}
            onDraft={edit('answer', NO_ANSWER)}
            write={classification}
            locked={answerEntry.locked}
            sending={answerEntry.sending}
            failed={answerEntry.failed}
            offer={
              changing || measured === null ? null : (
                <SameAs
                  entry={measured}
                  id={id}
                  said={work.said}
                  helps={helps}
                  photos={hasPhotos(found)}
                  onUse={(value) => {
                    keep('answer', () => value);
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
                keep('answer', () => null);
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
            kept={work.draftOf(id, 'cause')}
            onDraft={(value) => {
              keep('cause', () => value);
            }}
            onBack={() => {
              go('action');
            }}
            onSigned={(category) => {
              // Lo escrito en la acción puede haber cambiado mientras se firmaba.
              edit(
                'action',
                EMPTY_ACTION,
              )((now) => ({
                ...now,
                type: category === 'engineering' ? 'engineering' : 'process',
              }));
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
            onDraft={edit('action', EMPTY_ACTION)}
            error={actionWrite.error}
            reset={actionWrite.reset}
            locked={actionEntry.locked}
            sending={actionEntry.sending}
            failed={actionEntry.failed}
            last={work.lastAction ?? lastOfZone.data ?? null}
            looking={
              work.lastAction === null && lastOfZone.data === undefined && lastOfZone.isFetching
            }
            submitText={text(
              (kind === 'no_action' || kind === 'doubtful') && others.length > 0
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
                  {text(
                    `scr13_steps.cause.${work.draftOf(id, 'cause') === null ? 'open' : 'resume'}`,
                  )}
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
      body = (
        <UnclosableRead
          findingId={id}
          commitment={commitment}
          timeZone={zone.timezone}
          canReopen={canAct}
          away={away}
        />
      );
    else if (status === 'recorded' && !adding && inside !== 'control')
      body = (
        <EvidenceRead
          evidences={evidences ?? []}
          timeZone={zone.timezone}
          more={
            canAct && action !== null && WITH_ACTION.has(found.lifecycle_state)
              ? {
                  resumes: work.draftOf(id, 'evidence') !== null,
                  onOpen: () => {
                    setInside('more_evidence');
                    focusPanel();
                  },
                }
              : null
          }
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
    else if (inside === 'control' && action !== null) body = controlForm();
    else if (action !== null) {
      if (adding) title = text('scr13_steps.evidence.title_more');
      body = (
        <EvidenceStep
          actionId={action.action_id}
          action={action.action_description}
          timeZone={zone.timezone}
          draft={evidenceDraft}
          onDraft={edit('evidence', evidenceDraft)}
          error={evidenceWrite.error}
          reset={evidenceWrite.reset}
          locked={evidenceEntry.locked}
          sending={evidenceEntry.sending}
          failed={evidenceEntry.failed}
          onSubmit={(value) => {
            keep('evidence', () => value);
            evidenceEntry.submit(
              {
                description: submittedText(value.description),
                performed_at: executionInstant(value.performedAt, zone.timezone) ?? '',
                performed_by_role: value.role.trim(),
                verification_note: optionalText(value.note ?? ''),
                attachments: [...value.attachments],
              },
              // Las que ya tenía: cualquier otra que aparezca es posterior.
              (evidences ?? []).map((each) => each.entryId),
            );
          }}
          {...(helps.jobTitles === undefined ? {} : { jobTitles: helps.jobTitles })}
          repeats={(value) => {
            const last = evidences?.at(-1);
            return (
              last?.description.trim() === submittedText(value.description) &&
              last.role.trim() === value.role.trim() &&
              Date.parse(last.performedAt) ===
                Date.parse(executionInstant(value.performedAt, zone.timezone) ?? '')
            );
          }}
        >
          {adding && (
            <p>
              <button
                type="button"
                className={styles.link}
                data-part="back_to_evidence"
                onClick={() => {
                  go('evidence');
                }}
              >
                ‹ {text('scr13_steps.evidence.back')}
              </button>
            </p>
          )}
        </EvidenceStep>
      );
    }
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
            onDraft={edit('reopening', EMPTY_REOPENING)}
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
          onDraft={edit('closure', closureDraft)}
          error={closureWrite.error}
          reset={closureWrite.reset}
          locked={closureEntry.locked}
          sending={closureEntry.sending}
          failed={closureEntry.failed}
          onSubmit={(value) => {
            // Aunque nadie tocara lo que venía escrito: si se va con el envío en duda, queda dónde estaba.
            keep('closure', () => value);
            closureEntry.submit(
              {
                closure_description: submittedText(value.description),
                verification_note: optionalText(value.note ?? ''),
                professional_license: person.license,
              },
              closureIds(records.data ?? []),
            );
          }}
        />
      );
  }

  /** Qué formularios se pueden abrir todavía, según el servidor. */
  const todo = (step: Step) =>
    walk.steps.some((each) => each.step === step && each.status === 'todo');
  const open: Readonly<Record<Written, boolean>> = {
    answer: mayAnswer && (admits.includes('classify') || resolving || changing),
    action: todo('action') && canAct,
    cause: todo('action') && canAct,
    // Con una registrada se puede añadir otra mientras no se firme.
    evidence: canAct && WITH_ACTION.has(found?.lifecycle_state ?? ''),
    control: canAct && WITH_ACTION.has(found?.lifecycle_state ?? ''),
    closure: todo('closure') && canSign,
    reopening: closed && canAct,
  };
  /**
   * Lo escrito que ya no tiene dónde registrarse: otra persona se adelantó, o quedó otro envío. Se
   * enseña para que no se pierda ni quede pendiente para siempre. Sin el expediente no se sabe.
   */
  const unknown = walk.steps.some((each) => each.status === 'unknown');
  const stranded =
    found === undefined || unknown
      ? []
      : (Object.keys(open) as Written[]).filter((what) => {
          const written = work.draftOf(id, what);
          return (
            !open[what] &&
            written !== null &&
            isWritten({ entry: what, draft: written }) &&
            !isOpen(work.sendingOf(id, what))
          );
        });
  const own = found?.classifications.at(-1)?.classified_by.user_id === person.id;
  return (
    <div ref={root} className={styles.review} data-part="review">
      <div className={styles.top} data-part="queue">
        <button type="button" className={metrics.secondary} data-part="back" onClick={onClose}>
          ‹ {fill('scr13_steps.back', { place: props.back })}
        </button>
        <h2 id={titleId} className={styles.title}>
          {where.time === ''
            ? `${entry.name}, ${longDay(day.day)}`
            : fill('scr13_review.title', {
                zone: entry.name,
                day: longDay(day.day),
                time: where.time,
              })}
        </h2>
        {kind !== null && !trial && waiting.length > 0 && (
          <span className={metrics.muted} data-part="left" data-value={waiting.length}>
            {fill(kind === 'doubtful' ? 'scr13_doubt.queue' : `scr13_steps.queue.${kind}`, {
              count: waiting.length,
            })}
          </span>
        )}
        {next !== null && kind !== null && !trial && (
          <button
            type="button"
            className={metrics.secondary}
            data-part="skip"
            onClick={() => {
              onMove(next);
            }}
          >
            {text(kind === 'doubtful' ? 'scr13_doubt.next' : 'scr13_steps.queue.skip')} ›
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
              <b>
                {closed
                  ? text('scr13_day.state.closed')
                  : doubtful
                    ? text('scr13_doubt.state')
                    : stateName(state)}
              </b>
            </span>
          </div>
          {detail.error !== null ? (
            <Failure error={detail.error} onRetry={detail.request} />
          ) : found === undefined ? (
            <ScreenState state="loading" />
          ) : measured === null && !hasPhotos(found) ? (
            <NoPhotos detail={found} timeZone={zone.timezone} onAgain={detail.request} />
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
            if (!offered.includes(answer)) return;
            if (!plainKey(event) || busy(event.target)) return;
            event.preventDefault();
            classification.reset();
            edit('answer', NO_ANSWER)((now) => answered(now, answer, helps));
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
          {trial && <TrialNote />}
          {clash !== null && !detail.isFetching && (
            <div role="alert" className={styles.warning} data-part="clash">
              <p>{text(clash === 'answer' ? 'scr13_review.clash' : 'scr13_steps.clash')}</p>
              {work.draftOf(id, clash) !== null && !stranded.includes(clash) && (
                <p>{text('scr13_review.clash.kept')}</p>
              )}
            </div>
          )}
          {!detail.isFetching &&
            stranded.map((what) => (
              <Stranded
                key={what}
                written={textOf({ entry: what, draft: work.draftOf(id, what) ?? NO_ANSWER })}
                what={what}
                onDiscard={discard}
              />
            ))}
          {[
            { what: 'answer' as const, entry: answerEntry },
            { what: 'entry' as const, entry: actionEntry },
            { what: 'entry' as const, entry: evidenceEntry },
            { what: 'entry' as const, entry: closureEntry },
            { what: 'entry' as const, entry: reopeningEntry },
            { what: 'entry' as const, entry: controlEntry },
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
          {kind === 'doubtful' &&
            clash === null &&
            found?.doubt?.resolution != null &&
            found.doubt.resolution.resolved_by_user_id !== person.id && (
              <p role="status" className={styles.warning} data-part="already">
                {text('scr13_doubt.already')}
              </p>
            )}
          {clash === null &&
            !own &&
            differs &&
            observation?.state === 'pending' &&
            state !== 'pending' && (
              <p role="status" className={styles.warning} data-part="already">
                {text('scr13_review.already')}
              </p>
            )}
          {found !== undefined &&
            action !== null &&
            !trial &&
            shown === 'evidence' &&
            WITH_ACTION.has(found.lifecycle_state) && (
              <Owed
                action={action}
                state={found.lifecycle_state}
                overdueDays={found.overdue_days}
                timeZone={zone.timezone}
              />
            )}
          {/* El control temporal, antes que el formulario de la evidencia: es lo que protege ya. */}
          {found !== undefined &&
            controls !== null &&
            !(trial && control === null) &&
            shown === 'evidence' &&
            inside !== 'control' &&
            WITH_ACTION.has(found.lifecycle_state) && (
              <ControlBox
                control={control}
                now={now}
                timeZone={zone.timezone}
                resumes={work.draftOf(id, 'control') !== null}
                onOpen={
                  canAct
                    ? () => {
                        setInside('control');
                        focusPanel();
                      }
                    : null
                }
              />
            )}
          {found === undefined && detail.error === null ? <ScreenState state="loading" /> : body}
          {found !== undefined && FINISHED.has(found.lifecycle_state) && (
            <p>
              <Link to={`/findings/${id}/timeline`} state={away} data-part="life_sheet">
                {text('scr13_review.life_sheet')} ›
              </Link>
            </p>
          )}
        </section>
        <section className={`${metrics.card ?? ''} ${styles.around ?? ''}`} data-part="facts">
          {measured !== null ? (
            <Facts entry={measured} index={index} />
          ) : (
            found !== undefined && <DoubtFacts detail={found} timeZone={zone.timezone} />
          )}
          <details data-part="rule">
            <summary>{text('scr13_steps.rule')}</summary>
            {zone.standard_es !== null && <p>{zone.standard_es}</p>}
            {found !== undefined && <Answers detail={found} timeZone={zone.timezone} />}
            <p className={metrics.muted}>
              {!steps && (
                <>
                  <Link to={`/findings/${id}`} data-part="full_detail">
                    {text('scr13_review.full_detail')} ›
                  </Link>{' '}
                </>
              )}
              {text('scr13_review.audited')}
            </p>
          </details>
          {steps && found !== undefined && (
            <details
              data-part="technical"
              onToggle={(event) => {
                if (event.currentTarget.open) setTechnical(true);
              }}
            >
              <summary>{text('scr13_review.technical')}</summary>
              <p className={metrics.muted}>{text('scr13_review.technical.hint')}</p>
              {technical && (
                <Suspense fallback={<ScreenState state="loading" />}>
                  <Technical
                    context={context}
                    detail={found}
                    zone={entry.name}
                    timeZone={zone.timezone}
                    opening={opening}
                    away={away}
                  />
                </Suspense>
              )}
            </details>
          )}
        </section>
      </div>
    </div>
  );
}

/** La hora de la que se abre sin el día: en una zona unipersonal, su ventana (BR-LAZ-06). */
function shownTime(detail: FindingDetail, timeZone: string): string {
  const at = Date.parse(detail.occurred_at);
  const clock = (instant: number) => formatInTimeZone(instant, timeZone, 'HH:mm');
  return detail.time_aggregated
    ? `${clock(at)}–${clock(at + (detail.aggregation_window_minutes ?? 0) * 60_000)}`
    : clock(at);
}

/**
 * Por qué se descarta una dudosa que no se puede comprobar: no se alcanza a ver en sus fotos o no las
 * tiene. Cuenta como falsa alarma (decisión del dueño), así que la frase es lo único que dice que no
 * fue porque no hubiera nadie: es fija, una sola en el código (`scr13_doubt.json`), y después se
 * apartará por ella al medir. Nunca habla de unas fotos que no hay.
 */
function withUnseen(helps: ZoneHelps, photos: boolean): ZoneHelps {
  const key = photos ? 'scr13_doubt.unseen' : 'scr13_doubt.unproven';
  return {
    ...helps,
    false_positive: [
      ...helps.false_positive,
      {
        name: text(key),
        sentence: text(`${key}_sentence`),
        category: 'other_false_positive',
        fixed: true,
      },
    ],
  };
}

/** Lo escrito que ya no tiene dónde registrarse: se puede copiar, y descartarlo es cosa de la persona. */
function Stranded({
  what,
  written,
  onDiscard,
}: {
  readonly what: Written;
  readonly written: string;
  readonly onDiscard: (what: Written) => void;
}): ReactNode {
  return (
    <div role="note" className={styles.warning} data-part="stranded">
      <p>
        {written === ''
          ? text('scr13_steps.stranded.unnamed')
          : fill('scr13_steps.stranded', { written })}
      </p>
      <button
        type="button"
        className={styles.link}
        data-part="discard"
        onClick={() => {
          onDiscard(what);
        }}
      >
        {text('scr13_steps.stranded.discard')}
      </button>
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
