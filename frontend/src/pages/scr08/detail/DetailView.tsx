/**
 * RV-12, detalle de hallazgo (SCR-08; BR-APP-36, 40, 58 y 64). Selección explícita de campos:
 * ningún componente serializa el objeto recibido. Cada sección se degrada por separado: el texto
 * del estándar, el estado «ahora», el registro del contrato o un clip pueden faltar sin ocultar el
 * resto del hallazgo.
 *
 * Lo que ya llega y se muestra (O-10 y O-12, TASK-584): las acciones comprometidas y los análisis
 * de causa raíz del propio detalle (LC-LAZ-06), el porqué de la observabilidad del instante con las
 * causas de su cobertura (BR-LAZ-04) y las señales de cada tramo con el componente compartido.
 * Todas las fechas se muestran tal como las da el servidor, agregadas en una zona unipersonal
 * (BR-LAZ-06): la consola no recalcula ninguna hora. Ninguna sección nueva tiene botones de editar
 * ni de borrar (BR-APP-24).
 *
 * Cada tramo lleva la foto del hallazgo con el aspecto de SCR-06 (TASK-590, A-128): la del
 * registro ancla (el primer tramo) se pide al abrir el detalle y la de los demás con «Ver foto».
 * Tras sus señales, los valores de proceso del tramo (TASK-596, A-129), del mismo detalle.
 *
 * El resumen da el tiempo en zona del episodio (A-153): cuándo entró, la última vez que se vio y el
 * tiempo en zona, sin la espera de cierre; la duración hasta el cierre ya no se presenta como
 * duración del episodio.
 */
import { DueDay } from '@/components/DueDay/DueDay';
import type { ReactNode } from 'react';
import { Link, type LinkProps } from 'react-router';
import platform from '../../../../../backend/resources/labels.platform.es.json';
import { ClipGallery } from '@/components/BlurredClipPlayer/ClipGallery';
import { FindingPhoto } from '@/components/EpisodePhotoPanel/FindingPhoto';
import {
  Hinted,
  LastSeenValue,
  timeInZoneOf,
  TimeInZoneValue,
} from '@/components/EpisodePhotoPanel/TimeInZone';
import { causeLabel } from '@/components/ObservabilityBadge/encoding';
import { ObservabilityBadge } from '@/components/ObservabilityBadge/ObservabilityBadge';
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { ACTION_STATES, assigneeName, shownActionState } from '@/pages/shared/actionState';
import { hasProcessValues, ProcessValues } from '@/pages/shared/ProcessValues';
import { ReviewResolutions } from '@/pages/shared/ReviewResolutions';
import { SignalReadings } from '@/pages/shared/SignalReadings';
import type { ReviewResolutionItem } from '@/ports/shared';
import {
  reasonList,
  type ClassificationItem,
  type CoverageNow,
  type DetailClip,
  type FindingDetail,
  type FindingRecord,
} from '@/ports/scr08Detail';
import type { Clock } from '@/state/clock';
import { useWhole } from '@/pages/shared/useWhole';
import { text } from '@/texts';
import { capitalized, capitalizedTable, hasLabel, label } from '@/texts/labels';
import { formatDuration } from '@/texts/duration';

const roles: Readonly<Record<string, string>> = capitalizedTable(platform.role);

function roleLabel(role: string | null): string {
  return role !== null && Object.hasOwn(roles, role)
    ? (roles[role] ?? text('common.unknown'))
    : text('common.unknown');
}

/** Duración en segundos o minutos, nunca en milisegundos (VIG-366, S3-14). */
function duration(ms: number): string {
  return formatDuration(ms) ?? text('common.unknown');
}

export function reasonLabel(outcome: string, category: string): string {
  const list = reasonList(outcome);
  return list === null ? text('common.unknown') : label(list, category);
}

/** Estado de la sección «ahora»: aún sin pedir, pidiéndose, recibido o no disponible. */
export type NowState =
  | { readonly kind: 'hidden' }
  | { readonly kind: 'loading' }
  | { readonly kind: 'ready'; readonly coverage: CoverageNow }
  | { readonly kind: 'unavailable' };

/** Estado del registro del contrato de los tramos. */
export type RecordsState =
  | { readonly kind: 'loading' }
  | { readonly kind: 'ready'; readonly records: readonly FindingRecord[] }
  | { readonly kind: 'unavailable' };

function Field({ name, children }: { readonly name: string; readonly children: ReactNode }) {
  return (
    <>
      <dt>{name}</dt>
      <dd>{children}</dd>
    </>
  );
}

function Instant({
  instant,
  timeZone,
  aggregated,
}: {
  readonly instant: string;
  readonly timeZone: string;
  readonly aggregated: boolean;
}) {
  return (
    <>
      <TimestampWithOffset instant={instant} timeZone={timeZone} />
      {aggregated && <> ({text('scr08.detail.aggregated')})</>}
    </>
  );
}

/** Etiqueta neutral de una causa de cobertura (U-01 o U-02), nunca su valor crudo. */
function coverageCause(cause: string): string {
  const caption = causeLabel(cause);
  return caption === undefined
    ? text('components_status.observability.cause_unknown')
    : capitalized(caption);
}

/**
 * El porqué de la marca del instante (O-12): la plataforma la calcula con la cobertura de la zona
 * en ese instante (BR-LAZ-04), con sus causas etiquetadas. Si la cobertura no respondió, no hay
 * explicación: el aviso `coverage_unavailable` del detalle lo dice.
 */
function AtEventCoverage({ coverage }: { readonly coverage: FindingDetail['coverage_at_event'] }) {
  if (coverage === null) return null;
  return (
    <>
      <p data-part="at_event_explained">{text('scr08.detail.at_event_explained')}</p>
      {coverage.causes.length > 0 && (
        <ul aria-label={text('scr08.detail.at_event_causes')} data-part="at_event_causes">
          {coverage.causes.map((cause, index) => (
            <li key={`${cause}:${String(index)}`} data-part="at_event_cause" data-cause={cause}>
              {coverageCause(cause)}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

/** Los dos semáforos de BR-APP-36, cada uno con su etiqueta. */
function Observability({
  atEvent,
  coverageAtEvent,
  now,
  timeZone,
}: {
  readonly atEvent: string;
  readonly coverageAtEvent: FindingDetail['coverage_at_event'];
  readonly now: NowState;
  readonly timeZone: string;
}) {
  return (
    <section aria-label={text('scr08.detail.observability')}>
      <h2>{text('scr08.detail.observability')}</h2>
      <div role="group" aria-label={text('scr08.detail.at_event')} data-part="at_event">
        <h3>{text('scr08.detail.at_event')}</h3>
        <ObservabilityBadge state={atEvent} />
        <AtEventCoverage coverage={coverageAtEvent} />
      </div>
      {now.kind !== 'hidden' && (
        <div role="group" aria-label={text('scr08.detail.now')} data-part="now">
          <h3>{text('scr08.detail.now')}</h3>
          {now.kind === 'loading' && (
            <p role="status" aria-busy="true">
              {text('screen_state.loading')}
            </p>
          )}
          {now.kind === 'unavailable' && (
            <p role="status">{text('scr08.detail.now_unavailable')}</p>
          )}
          {now.kind === 'ready' && (
            <ObservabilityBadge
              state={now.coverage.state}
              {...(now.coverage.causes[0] === undefined ? {} : { cause: now.coverage.causes[0] })}
              since={{ instant: now.coverage.instant, timeZone }}
            />
          )}
        </div>
      )}
    </section>
  );
}

function Standard({
  detail,
  timeZone,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
}) {
  const { standard } = detail;
  const unavailable =
    standard.declared_text === null ||
    detail.notices.some((notice) => notice.code === 'standard_text_unavailable');
  return (
    <section aria-label={text('scr08.detail.standard')} data-part="standard">
      <h2>{text('scr08.detail.standard')}</h2>
      <dl>
        {standard.title_es !== null && (
          <Field name={text('scr08.detail.standard')}>{standard.title_es}</Field>
        )}
        <Field name={text('scr08.detail.standard_version')}>{standard.version}</Field>
        {standard.effective_from !== null && (
          <Field name={text('scr08.detail.standard_effective_from')}>
            <TimestampWithOffset instant={standard.effective_from} timeZone={timeZone} />
          </Field>
        )}
      </dl>
      {unavailable ? (
        <p role="status" data-part="standard_unavailable">
          {text('scr08.detail.standard_unavailable')}
        </p>
      ) : (
        <figure>
          <figcaption>{text('scr08.detail.standard_text')}</figcaption>
          <blockquote data-part="declared_text">{standard.declared_text}</blockquote>
        </figure>
      )}
      {standard.superseded_since !== null && (
        <p role="note" data-part="superseded">
          {text('scr08.detail.standard_superseded')}{' '}
          <TimestampWithOffset instant={standard.superseded_since} timeZone={timeZone} />
          {standard.superseded_in_catalog_version !== null && (
            <>
              {' · '}
              {text('scr08.detail.standard_superseded_catalog')}{' '}
              {standard.superseded_in_catalog_version}
            </>
          )}
        </p>
      )}
    </section>
  );
}

function Notices({
  detail,
  timeZone,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
}) {
  if (detail.notices.length === 0) return null;
  return (
    <section aria-label={text('scr08.detail.notices')}>
      <h2>{text('scr08.detail.notices')}</h2>
      <ul>
        {detail.notices.map((notice, index) => (
          <li key={`${notice.code}:${String(index)}`} data-notice={notice.code}>
            {notice.code === 'agreement_revoked' && notice.since !== null ? (
              <>
                {text('scr08.detail.agreement_revoked')}{' '}
                <TimestampWithOffset instant={notice.since} timeZone={timeZone} />
              </>
            ) : (
              label('finding_detail_notice', notice.code)
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

type DetailEpisode = NonNullable<FindingDetail['episode']>;

/**
 * Los tiempos del episodio (A-153). Con el tiempo en zona: «Entró», «Última vez vista» y «Tiempo
 * en zona» (la exposición, sin la espera de cierre, con «≈» si es aproximado); la condición después,
 * como dato aparte, y el fin como hora, «Fin del episodio (incluye la espera de cierre)», no como
 * duración. Si el episodio sigue abierto (`continues_open`), no hay espera ni fin: la cifra es
 * «hasta ahora» y no hay fila de fin. Con una respuesta anterior a A-153 (sin esos campos), lo de
 * antes, sin inventar nada.
 */
function EpisodeTimes({
  episode,
  timeZone,
  aggregated,
}: {
  readonly episode: DetailEpisode;
  readonly timeZone: string;
  readonly aggregated: boolean;
}) {
  const inZone = timeInZoneOf(episode);
  if (aggregated && episode.time_in_zone_ms === null) {
    // Zona unipersonal (A-154, E7; R-EXP-9, D4): ninguna cifra por observación, ni aquí.
    return (
      <Field name={text('scr08.detail.time_in_zone')}>
        <span data-part="time_in_zone_single">{text('scr08.detail.time_in_zone_single')}</span>
      </Field>
    );
  }
  if (inZone === null) {
    return (
      <>
        <Field name={text('scr08.detail.episode_duration')}>
          {duration(episode.total_episode_duration_ms)}
        </Field>
        <Field name={text('scr08.detail.condition_duration')}>
          {duration(episode.total_condition_duration_ms)}
        </Field>
      </>
    );
  }
  return (
    <>
      <Field name={text('scr08.detail.entered_at')}>
        <Instant instant={inZone.enteredAt} timeZone={timeZone} aggregated={aggregated} />
      </Field>
      <Field name={text('scr08.detail.last_seen_at')}>
        <LastSeenValue inZone={inZone}>
          <Instant instant={inZone.lastSeenAt} timeZone={timeZone} aggregated={aggregated} />
        </LastSeenValue>
      </Field>
      <Field name={text('scr08.detail.time_in_zone')}>
        <TimeInZoneValue inZone={inZone} />
      </Field>
      <Field name={text('scr08.detail.condition_duration')}>
        <Hinted hint="episode_photo_panel.condition_duration_secondary_hint">
          {duration(episode.total_condition_duration_ms)}
        </Hinted>
      </Field>
      {!inZone.continues && (
        <Field
          name={text(
            inZone.approximate
              ? 'scr08.detail.episode_ended_at_approximate'
              : 'scr08.detail.episode_ended_at',
          )}
        >
          <Instant instant={episode.ended_at} timeZone={timeZone} aggregated={aggregated} />
        </Field>
      )}
    </>
  );
}

function Summary({
  detail,
  timeZone,
  zone,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
  readonly zone: string | null;
}) {
  const aggregated = detail.time_aggregated;
  return (
    <section aria-label={text('scr08.detail.summary')}>
      <h2>{text('scr08.detail.summary')}</h2>
      <dl>
        {zone !== null && <Field name={text('scr08.labels.zone')}>{zone}</Field>}
        <Field name={text('scr08.detail.family')}>{label('predicate_family', detail.family)}</Field>
        <Field name={text('scr08.detail.tier')}>{label('evidence_tier', detail.tier)}</Field>
        <Field name={text('scr08.detail.state')}>
          {label('finding_lifecycle_state', detail.lifecycle_state)}
        </Field>
        <Field name={text('scr08.detail.occurred_at')}>
          <Instant instant={detail.occurred_at} timeZone={timeZone} aggregated={aggregated} />
          {aggregated && detail.aggregation_window_minutes !== null && (
            <span data-part="window">
              {' · '}
              {detail.aggregation_window_minutes} {text('scr08.detail.aggregated_minutes')}
            </span>
          )}
        </Field>
        <Field name={text('scr08.detail.age_days')}>{detail.age_days}</Field>
        <Field name={text('scr08.detail.gate')}>
          {label('gate_status', detail.gate_at_event.status)} · {text('scr08.detail.gate_from')}{' '}
          <TimestampWithOffset instant={detail.gate_at_event.effective_from} timeZone={timeZone} />
        </Field>
        {detail.episode !== null && (
          <>
            <EpisodeTimes episode={detail.episode} timeZone={timeZone} aggregated={aggregated} />
            <Field name={text('scr08.detail.segments')}>
              {detail.episode.segment_count} / {detail.episode.expected_segment_count}
            </Field>
            {detail.episode.missing_segment_indexes.length > 0 && (
              <Field name={text('scr08.detail.segments_missing')}>
                {detail.episode.missing_segment_indexes.join(', ')}
              </Field>
            )}
          </>
        )}
      </dl>
    </section>
  );
}

function actionStateText(state: string): string {
  return ACTION_STATES.includes(state)
    ? text(`scr08.detail.action_state.${state}`)
    : text('common.unknown');
}

/**
 * Acciones comprometidas (O-12; LC-LAZ-06), en el orden del servidor, que es el de asignación.
 * Tipo y estado etiquetados; la acción vigente de un hallazgo cerrado se presenta cerrada con él.
 * O-16: cada acción nombra a su responsable por su nombre visible (`assignee_display_name`), nunca
 * por su identificador; sin nombre, «Responsable no disponible».
 */
function Actions({
  detail,
  timeZone,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
}) {
  if (detail.actions.length === 0) return null;
  const aggregated = detail.time_aggregated;
  return (
    <section aria-label={text('scr08.detail.actions')} data-part="actions">
      <h2>{text('scr08.detail.actions')}</h2>
      <ol>
        {detail.actions.map((action) => {
          const shown = shownActionState(action.state, detail.lifecycle_state);
          return (
            <li key={action.action_id} data-part="action">
              <h3 data-part="action_type" data-value={action.action_type}>
                {label('action_type', action.action_type)}
              </h3>
              <dl>
                <Field name={text('scr08.detail.action_description')}>
                  <span data-part="action_description">{action.action_description}</span>
                </Field>
                <Field name={text('scr08.detail.action_expected')}>
                  <span data-part="action_expected">
                    {action.expected_outcome ?? text('scr08.detail.action_expected_none')}
                  </span>
                </Field>
                <Field name={text('scr08.detail.action_state')}>
                  <span data-part="action_state" data-value={shown}>
                    {actionStateText(shown)}
                  </span>
                  {shown !== action.state && (
                    <>
                      {' · '}
                      <span data-part="action_closed_with_finding">
                        {text('scr08.detail.action_closed_with_finding')}
                      </span>
                    </>
                  )}
                </Field>
                <Field name={text('finding_journey.assignee')}>
                  <span data-part="action_assignee">
                    {assigneeName(action.assignee_display_name)}
                  </span>
                </Field>
                <Field name={text('scr08.detail.action_assigned_at')}>
                  <span data-part="action_assigned_at">
                    <Instant
                      instant={action.assigned_at}
                      timeZone={timeZone}
                      aggregated={aggregated}
                    />
                  </span>
                </Field>
                <Field name={text('scr08.detail.action_due_at')}>
                  <span data-part="action_due_at">
                    <DueDay dueAt={action.due_at} timeZone={timeZone} />
                    {aggregated && <> ({text('scr08.detail.aggregated')})</>}
                  </span>
                </Field>
              </dl>
              {!action.counts_as_overdue && (
                <p data-part="action_not_overdue">{text('scr08.detail.action_not_overdue')}</p>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}

/**
 * Causa raíz (O-12; LC-LAZ-06): cada análisis del hallazgo con su estado, su categoría etiquetada,
 * el enunciado, la conclusión y la fecha de firma. El enlace a SCR-11 solo si la sesión puede abrir
 * esa ruta (`rootCauseHref`; `canEnterGroup` en la página).
 */
/**
 * Un enlace que conserva la pantalla anterior pedida a propósito (`whole`, A-141). Lee la ruta solo
 * al pintarse: la vista sin enlaces (RV-12) se monta fuera de un router.
 */
function Carried(props: Omit<LinkProps, 'state'>) {
  const whole = useWhole();
  return <Link {...props} state={whole} />;
}

function RootCause({
  detail,
  timeZone,
  rootCauseHref,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
  readonly rootCauseHref: string | null;
}) {
  if (detail.analyses.length === 0) return null;
  const missing = text('scr08.detail.analysis_missing');
  return (
    <section aria-label={text('scr08.detail.root_cause')} data-part="root_cause">
      <h2>{text('scr08.detail.root_cause')}</h2>
      <ol>
        {detail.analyses.map((analysis) => (
          <li key={analysis.analysis_id} data-part="analysis">
            <dl>
              <Field name={text('scr08.detail.analysis_state')}>
                <span data-part="analysis_state" data-value={analysis.state}>
                  {label('root_cause_analysis_state', analysis.state)}
                </span>
              </Field>
              <Field name={text('scr08.detail.analysis_category')}>
                <span data-part="analysis_category">
                  {analysis.root_cause_category === null
                    ? missing
                    : label('cause_category', analysis.root_cause_category)}
                </span>
              </Field>
              <Field name={text('scr08.detail.analysis_statement')}>
                <span data-part="analysis_statement">
                  {analysis.root_cause_statement ?? missing}
                </span>
              </Field>
              <Field name={text('scr08.detail.analysis_conclusion')}>
                <span data-part="analysis_conclusion">{analysis.conclusion ?? missing}</span>
              </Field>
              <Field name={text('scr08.detail.analysis_signed_at')}>
                <span data-part="analysis_signed_at">
                  {analysis.signed_at === null ? (
                    text('scr08.detail.analysis_not_signed')
                  ) : (
                    <Instant
                      instant={analysis.signed_at}
                      timeZone={timeZone}
                      aggregated={detail.time_aggregated}
                    />
                  )}
                </span>
              </Field>
            </dl>
          </li>
        ))}
      </ol>
      {rootCauseHref !== null && (
        <p>
          <Carried to={rootCauseHref} data-part="root_cause_link">
            {text('scr08.detail.root_cause_link')}
          </Carried>
        </p>
      )}
    </section>
  );
}

/**
 * La parte del tramo que solo trae el `Finding` del contrato, ya validado: hora del nodo con su
 * desfase, cámaras con la originaria marcada, duraciones y versiones. Si el `Finding` no cumple el
 * contrato, solo el error.
 */
export function ContractPart({
  record,
  receivedAt,
  timeZone,
  aggregated,
}: {
  readonly record: FindingRecord | undefined;
  readonly receivedAt: string;
  readonly timeZone: string;
  readonly aggregated: boolean;
}) {
  if (record === undefined) return null;
  if (!record.ok) {
    return (
      <p role="alert" data-part="contract_error" data-code={record.error.code}>
        {text('scr08.detail.contract_error')}
      </p>
    );
  }
  const { finding } = record;
  return (
    <dl data-part="contract">
      <Field name={text('scr08.detail.received_at')}>
        {aggregated ? (
          <Instant instant={receivedAt} timeZone={timeZone} aggregated />
        ) : (
          <TimestampWithOffset
            instant={receivedAt}
            timeZone={timeZone}
            nodeTime={finding.node_time.started_at}
          />
        )}
      </Field>
      <Field name={text('scr08.detail.observability')}>
        {label('observability_state', finding.observability_state)}
      </Field>
      {/* Zona unipersonal (A-154, E6; R-EXP-9, D4): ninguna duración de la observación, tampoco
          las del contrato del tramo. */}
      {aggregated ? (
        <Field name={text('scr08.detail.time_in_zone')}>
          <span data-part="contract_single">{text('scr08.detail.time_in_zone_single')}</span>
        </Field>
      ) : (
        <>
          <Field name={text('scr08.detail.condition_duration')}>
            {duration(finding.condition_duration_ms)}
          </Field>
          <Field name={text('scr08.detail.record_duration')}>
            {duration(finding.episode_duration_ms)}
          </Field>
        </>
      )}
      <Field name={text('scr08.detail.cameras')}>
        <ul>
          {finding.cameras.map((camera, index) => (
            <li
              key={`${camera.camera_id}:${String(index)}`}
              data-part="camera"
              data-originating={camera.originating}
            >
              {text('scr08.detail.camera')} {index + 1}:{' '}
              {camera.originating
                ? text('scr08.detail.originating')
                : text('scr08.detail.redundant')}
            </li>
          ))}
        </ul>
      </Field>
      <Field name={text('scr08.detail.model_version')}>{finding.model_version}</Field>
      <Field name={text('scr08.detail.software_version')}>{finding.software_version}</Field>
    </dl>
  );
}

function Clips({
  clips,
  clock,
  cameraIndex,
}: {
  readonly clips: readonly DetailClip[];
  readonly clock: Clock;
  readonly cameraIndex: (cameraId: string) => number | null;
}) {
  if (clips.length === 0) return <p>{text('scr08.detail.no_clips')}</p>;
  return (
    <ClipGallery
      clock={clock}
      clips={clips.map((clip, index) => {
        const camera = cameraIndex(clip.camera_id);
        return {
          key: clip.clip_id,
          evidenceId: clip.evidence_id,
          label: `${text('scr08.detail.clip')} ${String(index + 1)} · ${label('clip_segment', clip.segment)}${
            camera === null ? '' : ` · ${text('scr08.detail.camera')} ${String(camera + 1)}`
          }`,
        };
      })}
    />
  );
}

type DetailRecord = FindingDetail['records'][number];

/** Orden de tramo; un registro sin tramo va después, en el orden en que llega (orden estable). */
function bySegment(a: DetailRecord, b: DetailRecord): number {
  return (
    (a.segment_index ?? Number.POSITIVE_INFINITY) - (b.segment_index ?? Number.POSITIVE_INFINITY)
  );
}

function Records({
  detail,
  records,
  timeZone,
  clock,
  canViewClips,
  photos,
}: {
  readonly photos: boolean;
  readonly detail: FindingDetail;
  readonly records: RecordsState;
  readonly timeZone: string;
  readonly clock: Clock | null;
  readonly canViewClips: boolean;
}) {
  if (detail.records.length === 0) return null;
  // El registro ancla (el primer tramo): su foto se pide al abrir el detalle; la de los demás
  // tramos, solo con «Ver foto» (TASK-590, A-128).
  const anchor = [...detail.records].sort(bySegment)[0]?.record_id ?? null;
  return (
    <section aria-label={text('scr08.detail.records')}>
      <h2>{text('scr08.detail.records')}</h2>
      {records.kind === 'loading' && <p role="status">{text('scr08.detail.contract_loading')}</p>}
      {records.kind === 'unavailable' && (
        <p role="status">{text('scr08.detail.contract_unavailable')}</p>
      )}
      <ol>
        {detail.records.map((record) => {
          const contract =
            records.kind === 'ready'
              ? records.records.find((item) => item.record_id === record.record_id)
              : undefined;
          const cameras = contract?.ok === true ? contract.finding.cameras : [];
          const cameraIndex = (cameraId: string) => {
            const index = cameras.findIndex((camera) => camera.camera_id === cameraId);
            return index < 0 ? null : index;
          };
          // «Tramo 2 · Hallazgo»; sin número ni tipo conocidos, solo «Tramo» (S3-17).
          const title = [
            record.segment_index === null
              ? text('scr08.detail.record')
              : `${text('scr08.detail.record')} ${String(record.segment_index + 1)}`,
            ...(hasLabel('record_kind', record.record_type)
              ? [label('record_kind', record.record_type)]
              : []),
          ].join(' · ');
          return (
            <li key={record.record_id} data-part="record">
              <h3>{title}</h3>
              {photos && clock !== null && (
                <FindingPhoto
                  findingStateId={detail.finding_state_id}
                  recordId={record.record_id}
                  photos={record.photos}
                  segment={record.segment_index === null ? null : record.segment_index + 1}
                  canView={canViewClips}
                  request={record.record_id === anchor ? 'on_mount' : 'on_gesture'}
                  gone={detail.photos_gone ?? null}
                  timeZone={timeZone}
                  aggregated={detail.time_aggregated}
                  clock={clock}
                  headingLevel={4}
                />
              )}
              {contract === undefined && (
                <p>
                  {text('scr08.detail.received_at')}:{' '}
                  <Instant
                    instant={record.received_at}
                    timeZone={timeZone}
                    aggregated={detail.time_aggregated}
                  />
                </p>
              )}
              <ContractPart
                record={contract}
                receivedAt={record.received_at}
                timeZone={timeZone}
                aggregated={detail.time_aggregated}
              />
              <h4>{text('scr08.detail.signals')}</h4>
              <SignalReadings
                signals={record.signals}
                name={`${title} · ${text('scr08.detail.signals')}`}
                timeZone={timeZone}
                aggregated={detail.time_aggregated}
              />
              {hasProcessValues(record.process_context) && (
                <>
                  <h4>{text('process_values.title')}</h4>
                  <ProcessValues
                    context={record.process_context}
                    name={`${title} · ${text('process_values.title')}`}
                    instant={(value) => <TimestampWithOffset instant={value} timeZone={timeZone} />}
                    aggregated={detail.time_aggregated}
                  />
                </>
              )}
              {canViewClips && clock !== null && (
                <>
                  <h4>{text('scr08.detail.clips')}</h4>
                  <Clips clips={record.clips} clock={clock} cameraIndex={cameraIndex} />
                </>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}

type AppliedTreatment = NonNullable<FindingDetail['applied_treatment']>;

/**
 * El paso de clasificación de un «Riesgo controlado» (TASK-623): lo dio el sistema, no una
 * persona, con el tratamiento del estándar y la versión que cita su registro (`applied_treatment`
 * del detalle). Nunca se presenta como «Descartado».
 */
export function SystemClassification({
  applied,
  timeZone,
  timeAggregated,
}: {
  readonly applied: AppliedTreatment;
  readonly timeZone: string;
  readonly timeAggregated: boolean;
}) {
  return (
    <div data-part="system_classification">
      <p>
        <strong data-part="system_outcome">
          {label('classification_outcome', 'controlled_risk')}
        </strong>
      </p>
      <dl>
        <Field name={text('scr08.detail.classified_by')}>
          <span data-part="system_actor">{text('scr08.detail.system_actor')}</span>
        </Field>
        <Field name={text('scr08.detail.applied_treatment')}>
          <span data-part="applied_treatment" data-value={applied.treatment}>
            {hasLabel('standard_treatment', applied.treatment)
              ? label('standard_treatment', applied.treatment)
              : text('common.unknown')}
          </span>
          {' · '}
          <span data-part="applied_treatment_version" data-value={String(applied.version)}>
            {text('scr08.detail.treatment_version')} {applied.version}
          </span>
        </Field>
        <Field name={text('scr08.detail.treatment_since')}>
          <Instant
            instant={applied.effective_from}
            timeZone={timeZone}
            aggregated={timeAggregated}
          />
        </Field>
      </dl>
    </div>
  );
}

/**
 * Historial completo de clasificaciones (SUP-U05-04): ninguna se edita ni se borra (P4). Si el
 * hallazgo pasó por la cola, su resolución va antes, distinguida de las clasificaciones (VIG-359).
 * En un «Riesgo controlado», el paso del sistema va primero (TASK-623).
 */
export function History({
  classifications,
  reviewResolutions,
  timeAggregated,
  timeZone,
  applied = null,
}: {
  readonly classifications: readonly ClassificationItem[];
  readonly reviewResolutions: readonly ReviewResolutionItem[];
  readonly timeAggregated: boolean;
  readonly timeZone: string;
  /** El tratamiento que clasificó el hallazgo como «Riesgo controlado» (TASK-619), si lo hay. */
  readonly applied?: AppliedTreatment | null;
}) {
  return (
    <section aria-label={text('scr08.detail.history')}>
      <h2>{text('scr08.detail.history')}</h2>
      <ReviewResolutions
        resolutions={reviewResolutions}
        timeAggregated={timeAggregated}
        timeZone={timeZone}
      />
      {applied !== null && (
        <SystemClassification
          applied={applied}
          timeZone={timeZone}
          timeAggregated={timeAggregated}
        />
      )}
      {classifications.length === 0 ? (
        applied === null && <p>{text('scr08.detail.history_empty')}</p>
      ) : (
        <ol>
          {classifications.map((item) => (
            <li key={item.classification_id} data-part="classification">
              <p>
                <strong>
                  {text('scr08.detail.sequence')} {item.sequence_in_subject}:{' '}
                  {label('classification_outcome', item.outcome)}
                </strong>
              </p>
              <dl>
                <Field name={text('scr08.detail.reason')}>
                  {reasonLabel(item.outcome, item.reason_category)}
                  {' · '}
                  <span data-part="reason_text">{item.reason_text}</span>
                </Field>
                {item.previous_outcome !== null && (
                  <Field name={text('scr08.detail.previous')}>
                    {label('classification_outcome', item.previous_outcome)}
                  </Field>
                )}
                {item.reinforced_reason && (
                  <Field name={text('scr08.detail.reinforced')}>{text('scr08.detail.yes')}</Field>
                )}
                <Field name={text('scr08.detail.classified_at')}>
                  <Instant
                    instant={item.classified_at}
                    timeZone={timeZone}
                    aggregated={timeAggregated}
                  />
                </Field>
                <Field name={text('scr08.detail.classified_by')}>
                  {item.classified_by.display_name}
                </Field>
                <Field name={text('scr08.detail.role')}>
                  {roleLabel(item.classified_by.role_in_use)}
                </Field>
              </dl>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

/** El detalle completo, sin lecturas: lo usan la página y la vista RV-12. */
export function DetailView({
  detail,
  zone,
  timeZone,
  now,
  records,
  clock,
  canViewClips,
  rootCauseHref,
  timelineHref = null,
  photos = true,
}: {
  readonly detail: FindingDetail;
  readonly zone: string | null;
  readonly timeZone: string;
  readonly now: NowState;
  readonly records: RecordsState;
  readonly clock: Clock | null;
  readonly canViewClips: boolean;
  /** La ruta de SCR-11 del hallazgo si la sesión puede abrirla; `null` si no. */
  readonly rootCauseHref: string | null;
  /** La ficha de vida del hallazgo (TASK-585); sin ella (la vista RV-12), ningún enlace. */
  readonly timelineHref?: string | null;
  /** Sin ellas si ya están a la vista, en los cuatro pasos (A-141). */
  readonly photos?: boolean;
}) {
  return (
    <>
      {/* La ficha de vida (TASK-585): el ciclo completo con sus tiempos y plazos, en una página. */}
      {timelineHref !== null && (
        <p>
          <Carried to={timelineHref} data-part="timeline_link">
            {text('scr08.timeline.link')}
          </Carried>
        </p>
      )}
      <Notices detail={detail} timeZone={timeZone} />
      <Summary detail={detail} timeZone={timeZone} zone={zone} />
      <Observability
        atEvent={detail.observability_state_at_event}
        coverageAtEvent={detail.coverage_at_event}
        now={now}
        timeZone={timeZone}
      />
      <Standard detail={detail} timeZone={timeZone} />
      <Actions detail={detail} timeZone={timeZone} />
      <RootCause detail={detail} timeZone={timeZone} rootCauseHref={rootCauseHref} />
      <Records
        detail={detail}
        records={records}
        timeZone={timeZone}
        clock={clock}
        canViewClips={canViewClips}
        photos={photos}
      />
    </>
  );
}
