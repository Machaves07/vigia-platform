/**
 * La hoja de vida de una observación, para leerla (A-141, R-6; prototipo `AngeLIA-hoja-de-vida-v1`):
 * la misma cabecera de cuatro pasos que la observación, cada uno con su tiempo; una frase con el
 * resultado; lo que pasó y lo que se mejoró, lado a lado; lo confirmado desde que se firmó; la
 * historia paso a paso (`TimelineView`) y, plegado, todo lo de auditoría.
 *
 * Todo sale de la ficha (`GET /loop/findings/{id}/timeline`), salvo lo visto en marcha y lo posterior
 * a la firma, que dan las listas sin auditoría de consulta (BR-LAZ-09). Nunca dice que la mejora funcionó
 * ni que la zona es segura (P2): lo posterior a la firma es un dato para volver a mirar.
 *
 * En una zona unipersonal (BR-LAZ-06) las horas son las de su ventana y no se cuentan tiempos entre
 * pasos: el minuto señalaría a una persona.
 */
import { formatInTimeZone } from 'date-fns-tz';
import { useState, type ReactNode } from 'react';
import { Link } from 'react-router';

import { AttachmentPreview } from '@/components/DirectUploadField/AttachmentPreview';
import { FindingPhoto } from '@/components/EpisodePhotoPanel/FindingPhoto';
import { figureOf, type Figure } from '@/pages/shared/inZone';
import { observationPath } from '@/pages/shared/observationOrigin';
import { localDay } from '@/pages/shared/observationDoor';
import { readInbox } from '@/ports/scr08Findings';
import { readClosedPage } from '@/ports/scr08History';
import type { FindingTimeline, MilestoneKind, TimelineMilestone } from '@/ports/scr08Timeline';
import type { Clock } from '@/state/clock';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { text } from '@/texts';
import { duration, formatDuration } from '@/texts/duration';
import { hasLabel, label } from '@/texts/labels';

import styles from './timeline.module.css';

type Milestone = TimelineMilestone;
const MINUTE = 60_000;
const at = (milestone: Milestone | undefined) =>
  milestone === undefined ? Number.NaN : Date.parse(milestone.at);
const lasted = (from: number, to: number) =>
  Number.isFinite(from) && Number.isFinite(to) && to >= from ? formatDuration(to - from) : null;
const of = (milestones: readonly Milestone[], ...kinds: MilestoneKind[]) =>
  milestones.filter((each) => kinds.includes(each.kind));

/** El id del hito en la página, para bajar a él desde su paso. */
export const milestoneAnchor = (recordId: string) => `hito-${recordId}`;

interface StepView {
  readonly step: 'answer' | 'action' | 'evidence' | 'closure';
  readonly said: string;
  /** Desde el paso anterior; `null` si no se dice. */
  readonly took: string | null;
  /** Lo mismo en milisegundos; `NaN` si no se cuenta. */
  readonly ms: number;
  readonly to: Milestone | undefined;
}

/**
 * Los cuatro pasos, con su tiempo desde el anterior y el primer hito de cada uno. La foto de un control
 * temporal tiene su propio hito (`interim_control_photo`): no es evidencia de la solución (A-143).
 */
function stepsOf(timeline: FindingTimeline): readonly StepView[] {
  const list = timeline.milestones;
  const counts = !timeline.time_aggregated;
  const received = of(list, 'finding_received')[0];
  const answers = of(list, 'classification', 'review_resolution', 'controlled_risk_classification');
  const actions = of(list, 'action_assigned');
  const evidences = of(list, 'action_evidence_added');
  const closures = of(list, 'closure');
  const times = (n: number) => (n > 1 ? ` · ${fill('scr08_life.times', n)}` : '');
  const step = (
    name: StepView['step'],
    first: Milestone | undefined,
    before: Milestone | undefined,
    count: number,
  ): StepView => ({
    step: name,
    said:
      first === undefined
        ? text('scr08_life.step.missing')
        : `${text(`scr08_life.step.${name}_done`)}${times(count)}`,
    took: first === undefined || !counts ? null : lasted(at(before), at(first)),
    ms: first === undefined || !counts ? Number.NaN : at(first) - at(before),
    to: first,
  });
  return [
    step('answer', answers[0], received, answers.length),
    step('action', actions[0], answers[0], actions.length),
    step('evidence', evidences[0], actions[0], evidences.length),
    step('closure', closures[0], evidences[0], closures.length),
  ];
}

function fill(key: string, count: number): string {
  return text(`${key}_${count === 1 ? 'one' : 'other'}`).replace('{count}', String(count));
}

/** Los cuatro pasos de la observación; al tocar uno, baja a su detalle. */
export function LifeSteps({ timeline }: { readonly timeline: FindingTimeline }): ReactNode {
  return (
    <ol className={styles.route} aria-label={text('scr08_life.steps')} data-part="life_steps">
      {stepsOf(timeline).map(({ step, said, took, to }, index) => (
        <li key={step}>
          <button
            type="button"
            data-step={step}
            data-done={to !== undefined}
            disabled={to === undefined}
            onClick={() => {
              if (to === undefined) return;
              const target = document.getElementById(milestoneAnchor(to.record_id));
              target?.scrollIntoView({ block: 'center' });
              target?.focus({ preventScroll: true });
            }}
          >
            <b>
              {index + 1}. {text(`scr13_steps.step.${step}`)}
            </b>
            <small>
              {to !== undefined && <span aria-hidden="true">✓ </span>}
              {said}
              {took !== null && ` · ${took}`}
            </small>
          </button>
        </li>
      ))}
    </ol>
  );
}

/** La frase del resultado, y debajo, en qué se fue el tiempo. */
export function Result({ timeline }: { readonly timeline: FindingTimeline }): ReactNode {
  const { summary, milestones } = timeline;
  const closed = summary.closed_at !== null;
  const reopened = of(milestones, 'reopening').length;
  const corrected = of(milestones, 'classification').length > 1;
  const late = summary.classification_met === false || summary.action_met === false;
  let said: string;
  if (closed) {
    const took =
      timeline.time_aggregated || summary.received_at === null
        ? null
        : lasted(Date.parse(summary.received_at), Date.parse(summary.closed_at ?? ''));
    said = [
      took === null
        ? text('scr08_life.closed')
        : text('scr08_life.closed_in').replace('{took}', took),
      [
        corrected ? text('scr08_life.after_correcting') : null,
        reopened > 0
          ? fill(corrected ? 'scr08_life.and_reopening' : 'scr08_life.after_reopening', reopened)
          : null,
      ]
        .filter((part) => part !== null)
        .join(' ') || null,
    ]
      .filter((part) => part !== null)
      .join(', ');
    said += `. ${text(late ? 'scr08_life.some_late' : 'scr08_life.all_in_time')}`;
  } else {
    said = `${text('scr08_life.open')} ${
      hasLabel('finding_lifecycle_state', timeline.lifecycle_state)
        ? label('finding_lifecycle_state', timeline.lifecycle_state).toLocaleLowerCase('es-CO')
        : text('common.unknown')
    }.`;
  }
  // El paso que más tardó, con el mismo tiempo que dice su paso; nada si no se cuentan tiempos.
  const longest = stepsOf(timeline)
    .filter(({ ms }) => Number.isFinite(ms) && ms >= MINUTE)
    .sort((a, b) => b.ms - a.ms)[0];
  return (
    <section className={styles.say} aria-label={text('scr08_life.result')} data-part="result">
      <p>
        <span data-part="result_said">{said}</span>
        {longest !== undefined && (
          <small data-part="result_longest">
            {text('scr08_life.longest')} {text(`scr08_life.longest.${longest.step}`)}:{' '}
            {formatDuration(longest.ms)}.
          </small>
        )}
      </p>
    </section>
  );
}

type Attachment = Milestone['attachments'][number];
const PHOTO_TYPES: ReadonlySet<string> = new Set(['image/jpeg', 'image/png']);

/** Lo que pasó y lo que se mejoró, lado a lado. */
export function Pair({
  timeline,
  timeZone,
  canViewPhoto,
  canReadAttachments,
  listed,
  clock,
}: {
  readonly timeline: FindingTimeline;
  readonly timeZone: string;
  readonly canViewPhoto: boolean;
  readonly canReadAttachments: boolean;
  /**
   * La fila de la observación en las listas (A-154, E6): su tiempo en zona y lo visto en marcha
   * (A-139, dato secundario); `null` si no se sabe.
   */
  readonly listed: ListedFigure | null;
  readonly clock: Clock;
}): ReactNode {
  const list = timeline.milestones;
  const episode = of(list, 'finding_received', 'late_segment_attached').map((each) => ({
    recordId: each.record_id,
    segment: each.photos[0] === undefined ? null : each.photos[0].segment_index + 1,
    photos: each.photos,
  }));
  const action = of(list, 'action_assigned').at(-1);
  const evidences = of(list, 'action_evidence_added');
  const evidence = evidences.at(-1);
  // Quién la hizo: el cargo de la última evidencia que lo dice.
  const doer = evidences.findLast((each) => each.details.performed_by_role !== null);
  const closure = of(list, 'closure').at(-1);
  const photo: Attachment | undefined = evidence?.attachments.find((each) =>
    PHOTO_TYPES.has(each.content_type),
  );
  return (
    <div className={styles.pair} data-part="pair">
      <section className={styles.card} aria-labelledby="hoja-paso" data-part="what_happened">
        <h2 id="hoja-paso">{text('scr08_life.happened')}</h2>
        {episode[0] === undefined ? (
          <p>{text('scr08_life.no_photo')}</p>
        ) : (
          <FindingPhoto
            findingStateId={timeline.finding_state_id}
            recordId={episode[0].recordId}
            photos={episode[0].photos}
            episode={episode}
            segment={episode[0].segment}
            canView={canViewPhoto}
            // Como en los cuatro pasos: la secuencia llega al abrir la hoja, con sus controles; la
            // historia de abajo la deja a petición para no pedir dos veces las mismas fotos.
            request="on_mount"
            facts="folded"
            layout="stage"
            timeZone={timeZone}
            aggregated={timeline.time_aggregated}
            clock={clock}
            headingLevel={3}
          />
        )}
        {listed !== null && !timeline.time_aggregated && listed.figure.value !== null && (
          <dl className={styles.facts}>
            <div data-part="in_zone">
              <dt>{text('common.in_zone.title')}</dt>
              <dd>
                {listed.figure.value}
                {listed.figure.notes.map((note) => (
                  <small key={note} data-part="in_zone_note">
                    {' · '}
                    {note}
                  </small>
                ))}
              </dd>
            </div>
            {listed.seenMs !== null && (
              <div data-part="exposure">
                <dt>{text('scr08_life.exposure')}</dt>
                <dd>{duration(listed.seenMs)}</dd>
              </div>
            )}
          </dl>
        )}
      </section>
      <section className={styles.card} aria-labelledby="hoja-mejora" data-part="what_improved">
        <h2 id="hoja-mejora">{text('scr08_life.improved')}</h2>
        {action === undefined ? (
          <p>{text('scr08_life.no_action')}</p>
        ) : (
          <>
            {photo !== undefined && canReadAttachments && (
              <AttachmentPreview
                attachmentId={photo.attachment_id}
                alt={text('scr08.timeline.attachment_photo')}
                clock={clock}
              />
            )}
            <p className={styles.quote} data-part="improved_action">
              {action.details.description}
            </p>
            <dl className={styles.facts}>
              {action.details.action_type !== null && (
                <div>
                  <dt>{text('scr08_life.kind')}</dt>
                  <dd>
                    {hasLabel('action_type', action.details.action_type)
                      ? label('action_type', action.details.action_type)
                      : text('common.unknown')}
                  </dd>
                </div>
              )}
              {doer?.details.performed_by_role != null && (
                <div>
                  <dt>{text('scr08_life.did')}</dt>
                  <dd data-part="improved_by">{doer.details.performed_by_role}</dd>
                </div>
              )}
              {closure?.actor != null && (
                <div>
                  <dt>{text('scr08_life.signed')}</dt>
                  <dd data-part="signed_by">{closure.actor.display_name}</dd>
                </div>
              )}
            </dl>
          </>
        )}
      </section>
    </div>
  );
}

/**
 * Los estados de una confirmada que sigue viva: lo que cuenta como «otra confirmada». Una
 * suspendida por reclasificación ya no es confirmada.
 */
const CONFIRMED_LIVE = ['open', 'action_assigned', 'overdue', 'unclosable'];
const MOST = 200;

/**
 * Desde que se firmó: cuántas confirmadas más hubo en la zona. Es un dato para volver a mirar la
 * mejora, nunca una conclusión (P2). Lo dan las listas, sin auditoría de consulta. No se ofrece
 * «Verlas»: la cuenta junta la bandeja y lo cerrado, y ninguna lista enseña exactamente eso.
 */
export function SinceSigned({
  timeline,
  scope,
  concession,
  now,
  reopen,
}: {
  readonly timeline: FindingTimeline;
  readonly scope: string;
  readonly concession: string | null;
  readonly now: number;
  /** Sus pasos, donde se reabre; `null` si la sesión no puede. */
  readonly reopen: string | null;
}): ReactNode {
  const since = timeline.summary.closed_at;
  const zone = timeline.zone_id;
  const query = useScreenQuery({
    key: screenKey({
      screen: 'scr08',
      operation: 'GET /loop/findings',
      scope,
      concession,
      params: { since_signed: since ?? '', zone_id: [zone] },
    }),
    policy: policyFor('GET /loop/findings'),
    enabled: since !== null,
    read: async ({ signal }) => {
      const from = since ?? '';
      const live = await readInbox(
        { zone_id: [zone], lifecycle_state: CONFIRMED_LIVE, from },
        1,
        signal,
        MOST,
      );
      const closed = await readClosedPage(
        { zone_id: [zone], lifecycle_state: ['closed'], from },
        null,
        MOST,
        signal,
      );
      const others = [...live.items, ...closed.items].filter(
        (each) => each.finding_state_id !== timeline.finding_state_id,
      );
      return {
        count: others.length,
        more: live.next_cursor !== null || closed.next_cursor !== null,
      };
    },
  });
  if (since === null || query.data === undefined) return null;
  const { count, more } = query.data;
  const took = lasted(Date.parse(since), now);
  return (
    <section className={styles.since} aria-label={text('scr08_life.since')} data-part="since">
      <p>
        <span data-part="since_count">
          {`${more ? `${text('scr08_life.more_than')} ` : ''}${fill('scr08_life.since_count', count)}`}
          {took !== null && ` ${text('scr08_life.in')} ${took}`}.
        </span>
        <br />
        <small>{text('scr08_life.since_note')}</small>
      </p>
      {reopen !== null && (
        <Link className={styles.go} to={reopen} data-part="reopen_case">
          {text('scr08_life.reopen')}
        </Link>
      )}
    </section>
  );
}

/** Para auditoría: los sellos de todos los pasos, juntos y copiables. */
export function Audit({
  timeline,
  findingId,
}: {
  readonly timeline: FindingTimeline;
  readonly findingId: string;
}): ReactNode {
  const [copied, setCopied] = useState(false);
  const seals = timeline.milestones.map(
    (each) => `${label('milestone_kind', each.kind)}: ${each.record_id}`,
  );
  return (
    <details className={styles.card} data-part="audit">
      <summary>{text('scr08_life.audit')}</summary>
      <h2>{text('scr08_life.seals')}</h2>
      <table className={styles.seals}>
        <tbody>
          {timeline.milestones.map((each) => (
            <tr key={each.record_id} data-part="seal">
              <th scope="row">{label('milestone_kind', each.kind)}</th>
              <td>
                <code data-part="record_id">{each.record_id}</code>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>
        <button
          type="button"
          className={styles.copy}
          data-part="copy_seals"
          onClick={() => {
            void navigator.clipboard.writeText(seals.join('\n')).then(() => {
              setCopied(true);
            });
          }}
        >
          {text('scr08_life.copy_seals')}
        </button>{' '}
        <span role="status" data-part="copied">
          {copied ? text('scr08.timeline.copied') : ''}
        </span>
      </p>
      <p>
        <Link to={`/findings/${findingId}`} data-part="technical_data">
          {text('scr08_life.technical')} ›
        </Link>
      </p>
    </details>
  );
}

/** Los estados que da la lista de lo terminado; los demás, la bandeja. */
const FINISHED: ReadonlySet<string> = new Set(['closed', 'discarded', 'controlled_risk']);

/** Lo visto en marcha de la observación, de su fila en la lista; `null` si no lo tiene. */
/** La cifra de la observación tal como la dan las listas: su tiempo en zona y lo visto en marcha. */
export interface ListedFigure {
  readonly figure: Figure;
  readonly seenMs: number | null;
}

export async function readExposure(
  timeline: FindingTimeline,
  signal: AbortSignal,
): Promise<ListedFigure | null> {
  const from = timeline.occurred_at;
  if (from === null) return null;
  // Su instante exacto: el periodo de la lista compara la marca que se enseña.
  const to = new Date(Date.parse(from) + 1).toISOString();
  const zone = [timeline.zone_id];
  const rows = FINISHED.has(timeline.lifecycle_state)
    ? (
        await readClosedPage(
          { zone_id: zone, lifecycle_state: [timeline.lifecycle_state], from, to },
          null,
          MOST,
          signal,
        )
      ).items
    : (await readInbox({ zone_id: zone, from, to }, 1, signal, MOST)).items;
  const row = rows.find((each) => each.finding_state_id === timeline.finding_state_id);
  // Como en las filas (`observations/rows.ts`), sin importar la porción de las listas: en una zona
  // unipersonal (`time_aggregated`) no hay cifra por observación (R-EXP-9).
  if (row === undefined) return null;
  return {
    figure: figureOf(row, row.time_aggregated),
    seenMs: row.time_aggregated ? null : row.exposure_ms,
  };
}

/** El título: la zona, el día y la hora en que pasó (la ventana, en zona unipersonal). */
export function sheetTitle(
  timeline: FindingTimeline,
  zone: string | null,
  timeZone: string,
): string | null {
  const instant = timeline.occurred_at;
  if (instant === null || localDay(instant, timeZone) === null) return null;
  // «jueves 1 de enero», en la zona de la planta.
  const day = new Intl.DateTimeFormat('es-CO', {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
    timeZone,
  })
    .format(Date.parse(instant))
    .replace(',', '');
  const time = formatInTimeZone(instant, timeZone, 'HH:mm');
  const window = timeline.aggregation_window_minutes;
  const end =
    timeline.time_aggregated && window !== null
      ? `–${formatInTimeZone(Date.parse(instant) + window * MINUTE, timeZone, 'HH:mm')}`
      : '';
  return `${zone ?? text('scr08.inbox.unknown')}, ${day}, ${time}${end}`;
}

/** Ir a la observación: en sus pasos, la reapertura está en el último. */
export function stepsLink(timeline: FindingTimeline, timeZone: string): string | null {
  const day = timeline.occurred_at === null ? null : localDay(timeline.occurred_at, timeZone);
  return day === null
    ? null
    : observationPath({
        id: timeline.finding_state_id,
        zoneId: timeline.zone_id,
        day,
        ...(timeline.subject_kind === 'detection' ? { doubtful: true } : {}),
      });
}
