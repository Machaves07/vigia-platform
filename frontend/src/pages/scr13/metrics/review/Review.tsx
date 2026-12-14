/**
 * Una observación del día (A-139): lo que pasó a la izquierda y «¿Pasó de verdad?» a la derecha.
 *
 * - Abrirla es una lectura auditada y hay **una** por apertura (`GET /loop/findings/{id}`), con las
 *   respuestas anteriores dentro. Nunca se pide la siguiente por adelantado.
 * - Manda el estado del servidor, no el del día descargado: la de riesgo controlado y la cerrada con
 *   firma solo se consultan, la que está en revisión se resuelve en su cola y una ya respondida se
 *   cambia a propósito, con el aviso de lo que le pasa al lazo antes de registrar.
 * - Lo escrito vive fuera (`draft`): pasar a otra, volver o un rechazo no lo pierden.
 * - Las teclas 1, 2 y 3 solo responden con el foco en el panel (WCAG 2.1.4), que lo recibe al abrir.
 *   Las flechas y Escape no son letras: valen en toda la observación, salvo al escribir y en los
 *   controles que ya las usan.
 */
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react';
import { Link } from 'react-router';

import { Angelia } from '@/components/Angelia/Angelia';
import { FindingPhoto } from '@/components/EpisodePhotoPanel/FindingPhoto';
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { useOpening } from '@/pages/scr09/classify/common';
import { DoubtNotice } from '@/pages/scr09/classify/DoubtNotice';
import {
  classifyClock,
  loopFailure,
  useFindingDetail,
  type FindingDetail,
} from '@/pages/scr09/classify/findingReads';
import {
  EMPTY_DRAFT,
  recordedIn,
  standingOf,
  useClassification,
  type ClassificationEnd,
  type Draft,
  type Recorded,
} from '@/pages/scr09/classify/useClassification';
import { ANSWERS, canTake } from '@/pages/shared/NextStepPanel';
import { findingAccess } from '@/pages/shared/FindingActions';
import { ScreenState } from '@/pages/shared/ScreenState';
import type { MinuteState } from '@/ports/scr13Measured';
import { text } from '@/texts';
import { fill, longDay } from '../format';
import { StateIcon, stateName } from '../marks';
import metrics from '../metrics.module.css';
import type { ZoneDay } from '../phrases';
import { isOpen, type Sending } from '../work';
import { Facts } from './Facts';
import { answered, Question } from './Question';
import { Queue } from './Queue';
import { itemsOf, nextPending, pendingOf, stateOfOutcome, timeOf } from './queue';
import styles from './review.module.css';

/** Lo que se acaba de registrar. */
export interface Answered {
  readonly id: string;
  readonly classificationId: string;
  readonly sequence: number;
  readonly outcome: string;
  readonly state: MinuteState;
  readonly lifecycle: string;
  /** Entre que se abrió y se registró entró otra respuesta. */
  readonly overtaken: boolean;
  readonly time: string;
  /** Su sitio: la persona puede estar ya en otra zona o en otro día. */
  readonly zoneId: string;
  readonly zoneName: string;
  readonly day: string;
  readonly left: number;
}

export interface ReviewProps {
  readonly entry: ZoneDay;
  readonly id: string;
  readonly scope: string;
  readonly concession: string | null;
  readonly permissions: readonly string[];
  /** La persona en sesión. */
  readonly userId: string;
  /** Lo escrito antes en ella y sin registrar, o `null`. */
  readonly draft: Draft | null;
  /** Su envío, aunque saliera antes de volver a abrirla. */
  readonly sending: Sending | null;
  /** Se abre ya para cambiar la respuesta. */
  readonly adjusting: boolean;
  readonly onDraft: (draft: Draft, time: string) => void;
  readonly onSending: (sending: Sending) => void;
  /** Se sabe que no se registró; `tell` si la persona aún no lo ha visto. */
  readonly onRejected: (tell: boolean) => void;
  readonly onMove: (id: string) => void;
  readonly onClose: () => void;
  /**
   * Registrada: `next` es la siguiente por revisar, `null` para volver al día, o `undefined` si la
   * persona ya se fue a otro sitio mientras se enviaba: allí se queda.
   */
  readonly onAnswered: (answer: Answered, next: string | null | undefined) => void;
  /** El día descargado ya no dice lo mismo que el servidor. */
  readonly onStale: () => void;
}

/** El servidor rechaza así una primera respuesta si alguien respondió antes. */
const CLASH: ReadonlySet<string> = new Set(['loop_reason_required', 'loop_transition_not_allowed']);

/** Donde se escribe, o lo que ya usa las flechas: el reproductor y las cajas que se desplazan. */
const BUSY =
  'input, textarea, select, [contenteditable], [role="toolbar"], [role="group"][tabindex="0"]';

const plainKey = (event: {
  readonly ctrlKey: boolean;
  readonly metaKey: boolean;
  readonly altKey: boolean;
  readonly shiftKey: boolean;
  readonly repeat: boolean;
}) => !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey && !event.repeat;

const busy = (target: EventTarget | null) =>
  target instanceof Element && target.closest(BUSY) !== null;

export default function Review(props: ReviewProps): ReactNode {
  const { entry, id, permissions, onMove, onClose } = props;
  const draft = props.draft ?? EMPTY_DRAFT;
  const { zone, day } = entry;
  const index = day.observations.findIndex((each) => each.finding_state_id === id);
  const observation = day.observations[index];
  const opening = useOpening();
  const detail = useFindingDetail(
    { scope: props.scope, concession: props.concession, findingId: id },
    opening,
    // Si no está en el día, o la sesión no puede leerla, no se pide: nada que auditar.
    observation !== undefined,
  );
  const write = useClassification(id);
  /** El envío salió de esta apertura, que al registrarse se cierra. */
  const sent = useRef(false);
  const [adjusting, setAdjusting] = useState(props.adjusting);
  const [clash, setClash] = useState(false);
  const titleId = useId();
  const root = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLElement>(null);

  const found = detail.data;
  const listed = observation?.lifecycle_state;
  const differs = found !== undefined && listed !== undefined && found.lifecycle_state !== listed;

  const locked = isOpen(props.sending);
  const doubt =
    props.sending?.step === 'checking' || props.sending?.step === 'unsure' ? props.sending : null;
  const onItsWay = locked && doubt?.step !== 'unsure';
  // La registró un envío de una apertura anterior: se vuelve a pedir, que ya dice otra cosa.
  const wasOnItsWay = useRef(onItsWay);
  const reload = useRef(detail.request);
  useLayoutEffect(() => {
    reload.current = detail.request;
  });
  useEffect(() => {
    if (wasOnItsWay.current && props.sending === null && !sent.current) {
      reload.current();
      setAdjusting(false);
    }
    wasOnItsWay.current = onItsWay;
  }, [onItsWay, props.sending]);

  const { onStale } = props;
  const stale = useRef(onStale);
  useLayoutEffect(() => {
    stale.current = onStale;
  });
  useEffect(() => {
    if (differs) stale.current();
  }, [differs]);

  const here = useRef(true);
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false;
    };
  }, []);

  // Al abrirla, arriba y con el foco en el panel: las teclas ya responden.
  useEffect(() => {
    root.current?.scrollIntoView({ block: 'start' });
    panel.current?.focus({ preventScroll: true });
  }, []);

  const left = pendingOf(entry, id).length;
  const answerOf = (written: Recorded): Answered => ({
    id,
    classificationId: written.classification_id,
    sequence: written.sequence_in_subject,
    outcome: written.outcome,
    state: stateOfOutcome(written.current_outcome),
    lifecycle: written.lifecycle_state,
    overtaken: written.overtaken,
    time: observation === undefined ? '' : timeOf(entry, observation),
    zoneId: zone.zone_id,
    zoneName: entry.name,
    day: day.day,
    left,
  });
  // Abierta con el envío en duda: lo que lee esta apertura es posterior y ya lo resuelve.
  const [openedInDoubt] = useState(doubt?.step === 'unsure');
  const solve = useRef<() => void>(() => undefined);
  useLayoutEffect(() => {
    solve.current = () => {
      if (!openedInDoubt || found === undefined || doubt?.step !== 'unsure') return;
      const written = recordedIn(found, doubt.sent, props.userId);
      if (written === null) props.onRejected(true);
      else props.onAnswered(answerOf(written), undefined);
    };
  });
  useEffect(() => {
    solve.current();
  }, [found]);

  const items = itemsOf(entry);
  const position = items.findIndex((item) => item.id === id);
  const onKey = useRef<(event: KeyboardEvent) => void>(() => undefined);
  useLayoutEffect(() => {
    onKey.current = (event) => {
      const { target } = event;
      const inside =
        target === document.body || (target instanceof Node && root.current?.contains(target));
      if (event.defaultPrevented || !plainKey(event) || inside !== true || busy(target)) return;
      if (event.key === 'Escape') onClose();
      const delta = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0;
      const next = delta === 0 ? undefined : items[position === -1 ? 0 : position + delta];
      if (next !== undefined) onMove(next.id);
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

  if (observation === undefined)
    return (
      <div ref={root} className={styles.review} data-part="review">
        <section ref={panel} tabIndex={-1} className={metrics.card} aria-labelledby={titleId}>
          <p id={titleId} role="alert" data-part="not_in_day">
            {text('scr13_review.not_in_day')}
          </p>
          <button type="button" className={metrics.secondary} onClick={onClose}>
            ‹ {text('scr13_review.back')}
          </button>
        </section>
      </div>
    );

  const time = timeOf(entry, observation);
  const onDraft = (next: Draft) => {
    props.onDraft(next, time);
  };
  const state =
    found === undefined ? observation.state : stateOfOutcome(found.classification_outcome);
  const closed = found === undefined ? observation.closed : found.lifecycle_state === 'closed';
  const standing = standingOf(found?.lifecycle_state ?? null, found?.classification_count ?? 0);
  const canClassify = permissions.includes('findings.classify');
  const admits = findingAccess(found?.lifecycle_state ?? '');
  const open = canClassify && !closed && found !== undefined;
  const changing = open && admits.includes('reclassify');
  const asks = open && (admits.includes('classify') || (changing && (adjusting || clash)));
  /** El botón se bloquea al enviar y suelta el foco. */
  const refocus = () => {
    if (here.current && document.activeElement === document.body)
      panel.current?.focus({ preventScroll: true });
  };
  /** Alguien respondió antes: se vuelve a pedir y lo escrito se queda. */
  const clashed = () => {
    write.reset();
    setClash(true);
    detail.request();
  };
  const end: ClassificationEnd = {
    recorded: (written) => {
      props.onAnswered(
        answerOf(written),
        !here.current ? undefined : standing.reclassification ? null : nextPending(entry, id),
      );
    },
    rejected: (code) => {
      props.onRejected(!here.current);
      refocus();
      if (!here.current || !CLASH.has(code)) return;
      if (!standing.reclassification || code !== 'loop_reason_required') clashed();
    },
    doubted: (doubtful) => {
      props.onSending({ step: 'checking', sent: doubtful });
      refocus();
    },
    unchecked: (doubtful) => {
      props.onSending({ step: 'unsure', sent: doubtful });
      refocus();
    },
    absent: (now) => {
      props.onRejected(true);
      refocus();
      // Se puede registrar otra vez, pero sobre lo que el servidor dice ahora.
      if (here.current && now.classification_count !== found?.classification_count) clashed();
    },
  };
  const submit = () => {
    if (locked || !write.submit(draft, found?.classification_count ?? 0, end)) return;
    sent.current = true;
    props.onSending({ step: 'sending' });
  };

  /** La última respuesta es de quien mira: nadie se le adelantó. */
  const own = found?.classifications.at(-1)?.classified_by.user_id === props.userId;
  const title = asks
    ? text(changing ? 'scr13_review.adjust.title' : 'scr13_review.ask.title')
    : stateName(state);
  return (
    <div ref={root} className={styles.review} data-part="review">
      <Queue entry={entry} id={id} onMove={onMove} onClose={onClose} />
      <div className={styles.columns}>
        <section className={`${metrics.card ?? ''} ${styles.what ?? ''}`} aria-labelledby={titleId}>
          <div className={metrics.head}>
            <div>
              <h2 id={titleId} className={styles.title}>
                {fill('scr13_review.title', { zone: entry.name, day: longDay(day.day), time })}
              </h2>
              <p className={metrics.muted} data-part="condition">
                {found?.standard.declared_text ?? found?.standard.title_es ?? zone.standard_es}
              </p>
            </div>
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
          <Facts entry={entry} index={index} />
          <p className={metrics.muted}>
            <Link to={`/findings/${id}`} data-part="full_detail">
              {text('scr13_review.full_detail')} ›
            </Link>{' '}
            {text('scr13_review.audited')}
          </p>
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
          onKeyDown={(event: ReactKeyboardEvent) => {
            const answer = ANSWERS[['1', '2', '3'].indexOf(event.key)];
            if (!asks || locked || answer === undefined || !plainKey(event) || busy(event.target))
              return;
            event.preventDefault();
            write.reset();
            onDraft(answered(draft, answer));
          }}
        >
          <div className={styles.asks}>
            <Angelia gesture={asks ? 'accompanies' : 'observes'} />
            <div>
              <h2 id={`${titleId}-panel`}>{title}</h2>
              {asks && (
                <p className={metrics.muted}>
                  {changing
                    ? fill('scr13_review.adjust.hint', {
                        state: stateName(state).toLocaleLowerCase('es-CO'),
                      })
                    : text('scr13_review.ask.hint')}
                </p>
              )}
            </div>
          </div>
          {clash && found !== undefined && !detail.isFetching && (
            <div role="alert" className={styles.warning} data-part="clash">
              <p>{text('scr13_review.clash')}</p>
              <p>
                {asks
                  ? text('scr13_review.clash.kept')
                  : fill('scr13_review.clash.written', { reason: draft.reason })}
              </p>
            </div>
          )}
          {doubt !== null && (
            <DoubtNotice
              className={styles.warning}
              sent={doubt.sent}
              checking={doubt.step === 'checking'}
              onCheck={(doubtful) => {
                write.check(doubtful, end);
              }}
            />
          )}
          {!clash && !own && differs && observation.state === 'pending' && state !== 'pending' && (
            <p role="status" className={styles.warning} data-part="already">
              {text('scr13_review.already')}
            </p>
          )}
          {asks ? (
            <>
              <Question
                standing={standing}
                draft={draft}
                onDraft={onDraft}
                write={write}
                locked={locked}
                sending={props.sending?.step === 'sending'}
                failed={props.sending?.step === 'failed'}
                submitText={text(
                  `scr13_review.submit.${changing ? 'change' : left > 0 ? 'next' : 'last'}`,
                )}
                onSubmit={submit}
              />
              {changing && !locked && (
                <button
                  type="button"
                  className={styles.link}
                  data-part="cancel_change"
                  onClick={() => {
                    setAdjusting(false);
                    setClash(false);
                    onDraft(EMPTY_DRAFT);
                    // El botón desaparece: el foco no se queda sin sitio.
                    panel.current?.focus({ preventScroll: true });
                  }}
                >
                  {text('scr13_review.adjust.cancel')}
                </button>
              )}
            </>
          ) : (
            found !== undefined && (
              <Read
                detail={found}
                canClassify={canClassify}
                permissions={new Set(permissions)}
                onChange={
                  changing
                    ? () => {
                        setAdjusting(true);
                        panel.current?.focus({ preventScroll: true });
                      }
                    : null
                }
                onNext={
                  left === 0
                    ? null
                    : () => {
                        const next = nextPending(entry, id);
                        if (next !== null) onMove(next);
                      }
                }
              />
            )
          )}
          {found !== undefined && <Answers detail={found} timeZone={zone.timezone} />}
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

/** La secuencia de fotos de siempre, con sus datos plegados. */
function Photos({
  detail,
  timeZone,
  permissions,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
  readonly permissions: readonly string[];
}): ReactNode {
  const last = Number.POSITIVE_INFINITY;
  const ordered = [...detail.records].sort(
    (a, b) => (a.segment_index ?? last) - (b.segment_index ?? last) || 0,
  );
  const episode = ordered.map((record) => ({
    recordId: record.record_id,
    segment: record.segment_index === null ? null : record.segment_index + 1,
    photos: record.photos,
  }));
  return (
    <FindingPhoto
      findingStateId={detail.finding_state_id}
      recordId={episode[0]?.recordId ?? ''}
      photos={episode[0]?.photos ?? []}
      episode={episode}
      segment={episode[0]?.segment ?? null}
      canView={permissions.includes('evidence.read')}
      request="on_mount"
      facts="folded"
      timeZone={timeZone}
      aggregated={detail.time_aggregated}
      clock={classifyClock()}
      headingLevel={3}
    />
  );
}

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

/** Una observación que no se está respondiendo: en qué quedó y qué sigue. */
function Read({
  detail,
  canClassify,
  permissions,
  onChange,
  onNext,
}: {
  readonly detail: FindingDetail;
  readonly canClassify: boolean;
  readonly permissions: ReadonlySet<string>;
  readonly onChange: (() => void) | null;
  readonly onNext: (() => void) | null;
}): ReactNode {
  const state: string = detail.lifecycle_state;
  const standing = standingText(detail, canClassify);
  return (
    <div className={styles.read} data-part="read" data-standing={standing ?? ''}>
      {standing !== null && <p>{text(`scr13_review.read.${standing}`)}</p>}
      {state === 'open' && canTake('action', permissions) && (
        <Link
          className={metrics.secondary}
          to={`/findings/${detail.finding_state_id}/loop`}
          state={{ action: true }}
          data-part="action"
        >
          {text('scr13_review.read.action')}
        </Link>
      )}
      {state === 'in_review' && canTake('review_queue', permissions) && (
        <Link
          className={metrics.primary}
          to="/review-queue"
          state={detail.subject_kind === 'detection' ? { detection: detail.subject_id } : undefined}
          data-part="review_queue"
        >
          {text('scr13_review.read.queue')}
        </Link>
      )}
      {onChange !== null && (
        <button type="button" className={metrics.secondary} data-part="change" onClick={onChange}>
          {text('scr13_review.read.change')}
        </button>
      )}
      {onNext !== null && (
        <button type="button" className={metrics.primary} data-part="next_pending" onClick={onNext}>
          {text('scr13_review.read.next_pending')} ›
        </button>
      )}
    </div>
  );
}

/** Las respuestas anteriores, con su porqué y su frase; quién las dio está en el detalle. */
function Answers({
  detail,
  timeZone,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
}): ReactNode {
  if (detail.classifications.length === 0) return null;
  return (
    <div className={styles.history} data-part="history">
      <h3>{text('scr13_review.history')}</h3>
      <ol>
        {detail.classifications.map((item) => {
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
