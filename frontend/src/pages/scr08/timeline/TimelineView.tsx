/**
 * La ficha de vida del hallazgo (SCR-08, grupo `timeline`; TASK-585, O-11 y O-12). Para **ver**,
 * no para llenar: arriba, una línea de resumen («Recibido → cerrado en N días hábiles ·
 * clasificación a tiempo · acción a tiempo»); debajo, la línea de tiempo vertical con un hito por
 * registro del expediente, cada uno con su icono y su título por clave de texto, la hora en la zona
 * de la planta (UI-25), el tiempo desde el paso anterior, el plazo con texto (nunca solo color),
 * quién lo hizo (usuario de la plataforma y su rol) y el sello del expediente copiable.
 *
 * Selección explícita de campos (BR-APP-40): ningún componente serializa el objeto recibido. Toda
 * hora y todo tiempo se muestran tal como los da el servidor, agregados en una zona unipersonal
 * (BR-LAZ-06): la consola no recalcula nada. Nunca compara personas ni ordena por quién.
 *
 * «Hallazgo recibido» y cada tramo tardío llevan la foto del hallazgo con el aspecto de SCR-06
 * (TASK-590, A-128), plegada: la ficha es un repaso y no pide ninguna imagen al montar; cada foto
 * se pide solo con «Ver foto» (una entrada `finding_photo_read` por petición).
 *
 * El hito de detección resume en una línea los valores de proceso del instante del hecho
 * (TASK-596, A-129; `process` del propio hito): sin serie, sin horas y sin lectura nueva.
 *
 * Cada evidencia y el cierre muestran sus adjuntos (TASK-609, O-22) por su referencia, que trae la
 * ficha sin URL: con `closure_attachments.read`, la foto (JPEG o PNG) se mira en un lienzo con
 * «Ver foto» y el PDF se descarga con «Preparar el enlace del adjunto»; cada apertura pide su URL
 * en ese momento, con su propia auditoría, y montar la ficha no pide ninguna. Sin el permiso, el
 * aviso del rol y ninguna petición. En «Cierre firmado» la descripción es «Descripción del
 * cierre» y el tipo de la acción no se repite.
 */
import { DueDay } from '@/components/DueDay/DueDay';
import type { ReactNode } from 'react';
import { AttachmentPreview } from '@/components/DirectUploadField/AttachmentPreview';
import { AttachmentReadLink } from '@/components/DirectUploadField/AttachmentReadLink';
import { FindingPhoto } from '@/components/EpisodePhotoPanel/FindingPhoto';
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { missingText, protectionText } from '@/pages/shared/controlText';
import { ProcessSummary } from '@/pages/shared/ProcessValues';
import { reasonList } from '@/ports/scr08Detail';
import type {
  FindingTimeline,
  MilestoneKind,
  TimelineMilestone,
  TimelineSummary,
} from '@/ports/scr08Timeline';
import type { Clock } from '@/state/clock';
import { text } from '@/texts';
import { formatDuration } from '@/texts/duration';
import { hasLabel, label, labelInline } from '@/texts/labels';

/** Los hitos de un tramo del episodio: los que traen su foto (A-128). */
const WITH_PHOTO: ReadonlySet<MilestoneKind> = new Set([
  'finding_received',
  'late_segment_attached',
]);

/** Lo que la foto de un hito necesita de la ficha. */
interface PhotoContext {
  readonly findingStateId: string;
  readonly canView: boolean;
  /** La sesión tiene `closure_attachments.read` (los adjuntos del cierre). */
  readonly canReadAttachments: boolean;
  readonly aggregated: boolean;
  readonly clock: Clock;
}

/** El tramo del hito como se numera en el detalle (desde 1), el de sus fotos; sin ellas, `null`. */
function segmentOf(milestone: TimelineMilestone): number | null {
  const [photo] = milestone.photos;
  return photo === undefined ? null : photo.segment_index + 1;
}

type Attachment = TimelineMilestone['attachments'][number];

/** Los adjuntos que se pintan en un lienzo; los demás (PDF) se descargan. */
const PHOTO_TYPES: ReadonlySet<string> = new Set(['image/jpeg', 'image/png']);

import { milestoneAnchor } from './LifeSheet';
import styles from './timeline.module.css';

/** Un símbolo por tipo de hito (decorativo: el título dice lo mismo con texto). */
const ICONS: Readonly<Record<MilestoneKind, string>> = {
  finding_received: '◉',
  late_segment_attached: '◎',
  classification: '✓',
  review_resolution: '☑',
  action_assigned: '⚙',
  action_evidence_added: '✎',
  action_overdue: '⏰',
  closure: '✔',
  closure_attachment_unrecoverable: '⚠',
  root_cause_analysis: '⌕',
  reopening: '↺',
  unclosable_state_declared: '⛔',
  unclosable_review: '⟳',
  interim_control_recorded: '⚙',
  interim_control_photo: '⚙',
  controlled_risk_classification: '◇',
  other: '•',
};

type Details = TimelineMilestone['details'];
type DeadlineState = 'met' | 'late' | 'pending';

function deadlineState(met: boolean | null): DeadlineState {
  return met === null ? 'pending' : met ? 'met' : 'late';
}

function labelled(enumName: string, value: string | null): string | null {
  if (value === null) return null;
  return hasLabel(enumName, value) ? label(enumName, value) : text('common.unknown');
}

function outcomeLabel(kind: MilestoneKind, outcome: string | null): string | null {
  const table =
    kind === 'review_resolution'
      ? 'review_resolution_outcome'
      : kind === 'unclosable_review'
        ? 'unclosable_review_outcome'
        : 'classification_outcome';
  return labelled(table, outcome);
}

/** Las salidas de la clasificación cuyas listas de motivos usa una resolución de la cola. */
const REVIEW_REASONS: Readonly<Record<string, readonly string[]>> = {
  review_confirmed: ['confirmed'],
  review_discarded: ['false_positive', 'authorized_operation'],
};

function reasonCategory(details: Details): string | null {
  const { outcome, reason_category: category } = details;
  if (category === null) return null;
  const outcomes =
    outcome === null
      ? []
      : Object.hasOwn(REVIEW_REASONS, outcome)
        ? (REVIEW_REASONS[outcome] ?? [])
        : [outcome];
  const list = outcomes
    .map((each) => reasonList(each))
    .find((each) => each !== null && hasLabel(each, category));
  return list == null ? text('common.unknown') : label(list, category);
}

/** «<categoría> · <texto>»: el motivo con su categoría etiquetada, o solo el texto. */
function reasonLabel(details: Details): string | null {
  const parts = [reasonCategory(details), details.reason_text].filter(
    (part): part is string => part !== null,
  );
  return parts.length === 0 ? null : parts.join(' · ');
}

function Field({ name, children }: { readonly name: string; readonly children: ReactNode }) {
  return (
    <>
      <dt>{name}</dt>
      <dd>{children}</dd>
    </>
  );
}

function When({ instant, timeZone }: { readonly instant: string; readonly timeZone: string }) {
  return <TimestampWithOffset instant={instant} timeZone={timeZone} zone="header" />;
}

/** Los campos elegidos del hito; solo los que trae, en un orden fijo. */
function MilestoneDetails({
  milestone,
  timeZone,
}: {
  readonly milestone: TimelineMilestone;
  readonly timeZone: string;
}) {
  const { details, kind } = milestone;
  const rows: { key: string; name: string; value: ReactNode }[] = [];
  const add = (key: string, name: string, value: ReactNode | null) => {
    if (value !== null) rows.push({ key, name, value });
  };
  add('outcome', text('scr08.timeline.outcome'), outcomeLabel(kind, details.outcome));
  add('reason', text('scr08.timeline.reason'), reasonLabel(details));
  const closure = kind === 'closure';
  // En el cierre, el tipo de la acción ya lo dice su asignación: no se repite (O-22).
  if (!closure) {
    add(
      'action_type',
      text('scr08.timeline.action_type'),
      labelled('action_type', details.action_type),
    );
  }
  if (closure) {
    add('closure_description', text('scr08.timeline.closure_description'), details.description);
  } else {
    add('description', text('scr08.timeline.description'), details.description);
  }
  add('expected', text('scr08.timeline.expected'), details.expected_outcome);
  add('assignee', text('scr08.timeline.assignee'), details.assignee_display_name);
  add(
    'due_at',
    text('scr08.timeline.due_at'),
    details.due_at === null ? null : <DueDay dueAt={details.due_at} timeZone={timeZone} />,
  );
  add(
    'performed_at',
    text('scr08.timeline.performed_at'),
    details.performed_at === null ? null : (
      <When instant={details.performed_at} timeZone={timeZone} />
    ),
  );
  add('performed_by_role', text('scr08.timeline.performed_by_role'), details.performed_by_role);
  add('verification', text('scr08.timeline.verification'), details.verification_note);
  add(
    'escalation',
    text('scr08.timeline.escalation'),
    labelled('escalation_level', details.escalation_level),
  );
  add(
    'days_overdue',
    text('scr08.timeline.days_overdue'),
    details.days_overdue === null ? null : String(details.days_overdue),
  );
  add('license', text('scr08.timeline.license'), details.professional_license);
  add(
    'cause_category',
    text('scr08.timeline.cause_category'),
    labelled('cause_category', details.root_cause_category),
  );
  add('statement', text('scr08.timeline.statement'), details.root_cause_statement);
  add('conclusion', text('scr08.timeline.conclusion'), details.conclusion);
  add(
    'from_state',
    text('scr08.timeline.from_state'),
    labelled('finding_lifecycle_state', details.from_state),
  );
  add('compensatory', text('scr08.timeline.compensatory'), details.compensatory_measure);
  add(
    'review_due_at',
    text('scr08.timeline.review_due_at'),
    details.review_due_at === null ? null : kind === 'interim_control_recorded' ? (
      // La de un control temporal es un día de la planta, sin hora (A-143).
      new Intl.DateTimeFormat('es-CO', { dateStyle: 'full', timeZone }).format(
        new Date(details.review_due_at),
      )
    ) : (
      <When instant={details.review_due_at} timeZone={timeZone} />
    ),
  );
  const { protection, missing } = details;
  add(
    'protection',
    text('scr08.timeline.protection'),
    protection == null
      ? null
      : protectionText({ protection, protectionDetail: details.protection_detail ?? '' }),
  );
  add(
    'missing',
    text('scr08.timeline.missing'),
    missing == null ? null : missingText({ missing, missingDetail: details.missing_detail ?? '' }),
  );
  add('review_note', text('scr08.timeline.review_note'), details.review_note);
  // «Riesgo controlado» (TASK-623): el tratamiento que aplicó el sistema y su versión.
  add(
    'treatment',
    text('scr08.timeline.treatment'),
    labelled('standard_treatment', details.treatment ?? null),
  );
  add(
    'treatment_version',
    text('scr08.timeline.treatment_version'),
    details.treatment_version === undefined || details.treatment_version === null
      ? null
      : String(details.treatment_version),
  );
  if (kind === 'other')
    add('record_type', text('scr08.timeline.record_type'), milestone.record_type);
  if (rows.length === 0) return null;
  return (
    <dl className={styles.details}>
      {rows.map((row) => (
        <div key={row.key} data-part={`detail_${row.key}`} className={styles.row}>
          <Field name={row.name}>{row.value}</Field>
        </div>
      ))}
    </dl>
  );
}

/**
 * Los adjuntos de una evidencia o del cierre (TASK-609): el aviso fijo de la declaración y, con
 * `closure_attachments.read`, cada uno a demanda; sin el permiso, el aviso del rol y nada más.
 */
function MilestoneAttachments({
  attachments,
  photo,
}: {
  readonly attachments: readonly Attachment[];
  readonly photo: PhotoContext;
}) {
  if (attachments.length === 0) return null;
  return (
    <div className={styles.attachments} data-part="attachments">
      <h4>{text('scr08.timeline.attachments')}</h4>
      <p data-part="attachment_declared" data-text-key="scr08.timeline.attachment_declared">
        {text('scr08.timeline.attachment_declared')}
      </p>
      {photo.canReadAttachments ? (
        <ul className={styles.attachmentList}>
          {attachments.map((attachment) => {
            const isPhoto = PHOTO_TYPES.has(attachment.content_type);
            const name = text(
              isPhoto ? 'scr08.timeline.attachment_photo' : 'scr08.timeline.attachment_pdf',
            );
            return (
              <li
                key={attachment.attachment_id}
                data-part="attachment"
                data-attachment-id={attachment.attachment_id}
                data-content-type={attachment.content_type}
              >
                <p data-part="attachment_kind">{name}</p>
                {isPhoto ? (
                  <AttachmentPreview
                    attachmentId={attachment.attachment_id}
                    alt={name}
                    clock={photo.clock}
                  />
                ) : (
                  <AttachmentReadLink attachmentId={attachment.attachment_id} clock={photo.clock} />
                )}
              </li>
            );
          })}
        </ul>
      ) : (
        <p
          data-part="attachment_no_permission"
          data-text-key="scr08.timeline.attachment_no_permission"
        >
          {text('scr08.timeline.attachment_no_permission')}
        </p>
      )}
    </div>
  );
}

function Milestone({
  milestone,
  timeZone,
  photo,
}: {
  readonly milestone: TimelineMilestone;
  readonly timeZone: string;
  readonly photo: PhotoContext;
}) {
  const { deadline, actor } = milestone;
  const title = label('milestone_kind', milestone.kind);
  const elapsed =
    milestone.elapsed_ms_since_previous === null
      ? null
      : formatDuration(milestone.elapsed_ms_since_previous);
  return (
    <li
      id={milestoneAnchor(milestone.record_id)}
      tabIndex={-1}
      className={styles.milestone}
      data-part="milestone"
      data-kind={milestone.kind}
    >
      <span className={styles.icon} aria-hidden="true" data-part="icon">
        {ICONS[milestone.kind]}
      </span>
      <div className={styles.body}>
        <h3 data-part="milestone_title">{title}</h3>
        <p className={styles.when}>
          <span data-part="at">
            <When instant={milestone.at} timeZone={timeZone} />
          </span>
          {elapsed !== null && (
            <span data-part="elapsed" data-ms={String(milestone.elapsed_ms_since_previous)}>
              {` · +${elapsed} ${text('scr08.timeline.elapsed')}`}
            </span>
          )}
        </p>
        {deadline !== null && (
          <p
            className={styles.deadline}
            data-part="deadline"
            data-state={deadlineState(deadline.met)}
          >
            <span data-part="deadline_state">
              {text(`scr08.timeline.deadline_${deadlineState(deadline.met)}`)}
            </span>
            {' · '}
            {text('scr08.timeline.deadline')}:{' '}
            <DueDay dueAt={deadline.due_at} timeZone={timeZone} />
          </p>
        )}
        {/* El sistema clasifica un «Riesgo controlado» por el tratamiento del estándar (TASK-623). */}
        {actor === null && milestone.kind === 'controlled_risk_classification' && (
          <p data-part="actor" data-actor="system">
            {text('scr08.timeline.by')}:{' '}
            <span data-part="actor_name">{text('scr08.timeline.system_actor')}</span>
          </p>
        )}
        {actor !== null && (
          <p data-part="actor">
            {text('scr08.timeline.by')}: <span data-part="actor_name">{actor.display_name}</span>
            {actor.role_in_use !== null && (
              <>
                {' · '}
                <span data-part="actor_role" data-value={actor.role_in_use}>
                  {labelInline('role', actor.role_in_use)}
                </span>
              </>
            )}
          </p>
        )}
        <MilestoneDetails milestone={milestone} timeZone={timeZone} />
        <ProcessSummary variables={milestone.process} />
        {WITH_PHOTO.has(milestone.kind) && (
          <FindingPhoto
            findingStateId={photo.findingStateId}
            recordId={milestone.record_id}
            photos={milestone.photos}
            segment={segmentOf(milestone)}
            canView={photo.canView}
            request="on_gesture"
            folded
            timeZone={timeZone}
            aggregated={photo.aggregated}
            clock={photo.clock}
            headingLevel={4}
          />
        )}
        <MilestoneAttachments attachments={milestone.attachments} photo={photo} />
      </div>
    </li>
  );
}

/** «Recibido → cerrado en N días hábiles · clasificación a tiempo · acción a tiempo». */
function Summary({ summary }: { readonly summary: TimelineSummary }) {
  const days = summary.business_days_to_close;
  const parts: { key: string; value: string; state?: DeadlineState }[] = [];
  if (summary.closed_at !== null && days !== null) {
    parts.push({
      key: 'summary_closed',
      // La unidad es la del calendario con que se contó, el de la recepción (R-2).
      value: `${text('scr08.timeline.summary_closed')} ${String(days)} ${text(
        `scr08.timeline.${summary.every_day_counted ? 'calendar' : 'business'}_${days === 1 ? 'day' : 'days'}`,
      )}`,
    });
  } else {
    parts.push({ key: 'summary_open', value: text('scr08.timeline.summary_open') });
  }
  if (summary.classification_met !== null) {
    parts.push({
      key: 'summary_classification',
      value: text(
        summary.classification_met
          ? 'scr08.timeline.classification_met'
          : 'scr08.timeline.classification_late',
      ),
      state: deadlineState(summary.classification_met),
    });
  }
  if (summary.action_met !== null) {
    parts.push({
      key: 'summary_action',
      value: text(summary.action_met ? 'scr08.timeline.action_met' : 'scr08.timeline.action_late'),
      state: deadlineState(summary.action_met),
    });
  }
  return (
    <section
      className={styles.summary}
      aria-label={text('scr08.timeline.summary')}
      data-part="summary"
    >
      <h2>{text('scr08.timeline.summary')}</h2>
      <p>
        {parts.map((part, index) => (
          <span key={part.key}>
            {index > 0 && ' · '}
            <span data-part={part.key} data-state={part.state}>
              {part.value}
            </span>
          </span>
        ))}
      </p>
    </section>
  );
}

/** La historia paso a paso, sin lecturas: la usa la hoja de vida. */
export function TimelineView({
  timeline,
  timeZone,
  canViewPhoto,
  canReadAttachments,
  clock,
}: {
  readonly timeline: FindingTimeline;
  readonly timeZone: string;
  /** La sesión tiene `evidence.read`: sin él, la foto da el aviso del rol y no se pide. */
  readonly canViewPhoto: boolean;
  /** La sesión tiene `closure_attachments.read`: sin él, los adjuntos dan el aviso del rol. */
  readonly canReadAttachments: boolean;
  readonly clock: Clock;
}) {
  const photo: PhotoContext = {
    findingStateId: timeline.finding_state_id,
    canView: canViewPhoto,
    canReadAttachments,
    aggregated: timeline.time_aggregated,
    clock,
  };
  return (
    <>
      <Summary summary={timeline.summary} />
      {timeline.time_aggregated && timeline.aggregation_window_minutes !== null && (
        <p role="note" data-part="aggregated">
          {`${text('scr08.timeline.aggregated')} ${String(timeline.aggregation_window_minutes)} ${text(
            'scr08.timeline.aggregated_minutes',
          )}`}
        </p>
      )}
      <section aria-label={text('scr08.timeline.milestones')} data-part="milestones">
        <h2>{text('scr08.timeline.milestones')}</h2>
        <p className={styles.note} data-part="time_note">
          {text('scr08_life.time_note').replace('{zone}', timeZone)}
        </p>
        <ol className={styles.timeline}>
          {timeline.milestones.map((milestone) => (
            <Milestone
              key={milestone.record_id}
              milestone={milestone}
              timeZone={timeZone}
              photo={photo}
            />
          ))}
        </ol>
        {timeline.truncated && (
          <p role="note" data-part="truncated">
            {text('scr08.timeline.truncated')}
          </p>
        )}
      </section>
    </>
  );
}
