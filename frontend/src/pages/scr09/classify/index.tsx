/**
 * SCR-09, grupo `classify` (IF-08 pasos 3 y 4; SUP-U05-03 y 04): tres salidas con categoría y
 * motivo. Reclasificar registra una clasificación nueva y la anterior sigue visible; no existe
 * editar ni borrar (BR-APP-24). Los rechazos del servidor se anclan y conservan lo escrito.
 *
 * Aviso previo por estado (VIG-359): con el hallazgo consultado, antes de enviar, `in_review`
 * avisa de que se resuelve en la cola (con su enlace) y cualquier estado posterior a `received`
 * avisa de que es una reclasificación con motivo reforzado, y, en lazo abierto, de que lo
 * suspende (BR-LAZ-24). El formulario sigue disponible: el servidor decide (BR-APP-43).
 *
 * Con el hallazgo consultado, su resumen y sus clips van antes del formulario (VIG-363): se
 * clasifica viendo la evidencia, y cada clip pide su URL solo al pulsar reproducir.
 *
 * «Riesgo controlado» (TASK-623): un hallazgo `controlled_risk` lo clasificó el sistema por el
 * tratamiento del estándar (TASK-619) y no admite clasificación ni reclasificación a mano. La
 * página se abre en modo lectura: dice quién lo clasificó y con qué versión del tratamiento, y
 * por qué no se ofrece clasificar; ningún botón de clasificar, ni desde «Siguiente paso».
 */
import { useId, useState } from 'react';
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { Link, useLocation } from 'react-router';
import { canEnterGroup } from '@/app/navigation';
import { ReasonField } from '@/components/ReasonField/ReasonField';
import { TextNotice } from '@/components/ReasonField/TextNotice';
import { WriteReceipt } from '@/components/WriteReceipt/WriteReceipt';
import { FindingActions, findingAccess } from '@/pages/shared/FindingActions';
import layout from '@/pages/shared/findingLayout.module.css';
import { openRequested, requestedAnswer } from '@/pages/shared/NextStepPanel';
import panel from '@/pages/shared/NextStepPanel.module.css';
import { PageRefresh } from '@/pages/shared/PageRefresh';
import { TrialNote } from '@/pages/shared/Trial';
import { useWhole } from '@/pages/shared/useWhole';
import {
  CLASSIFICATION_REASON_LIMITS,
  OUTCOMES,
  reasonCategories,
  type FindingDetail,
} from '@/ports/scr09Classify';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { descriptor } from '../descriptor';
import {
  LoopNav,
  plantTimeZone,
  Result,
  useLoopContext,
  useOpening,
  zoneName,
  type LoopContext,
} from './common';
import { DoubtNotice } from './DoubtNotice';
import { FindingEvidence } from './Evidence';
import { DETAIL, HISTORY, useFindingDetail, useFindingHistory } from './findingReads';
import { ClassificationHistory } from './History';
import { InSteps } from './InSteps';
import {
  EMPTY_DRAFT,
  standingOf,
  useClassification,
  type ClassificationEnd,
  type Draft,
  type Sent,
} from './useClassification';

interface Written {
  readonly classification_id: string;
  readonly outcome: string;
  readonly sequence: number;
}

function ClassifyForm({
  context,
  detail,
  previous,
  initialOutcome,
  onWritten,
}: {
  readonly context: LoopContext;
  readonly detail: FindingDetail | undefined;
  readonly previous: number;
  /** La respuesta que se dio en «¿Pasó de verdad?», ya marcada; `''` si no se vino de ahí. */
  readonly initialOutcome: string;
  readonly onWritten: (written: Written) => void;
}) {
  const formId = useId();
  const [draft, setDraft] = useState<Draft>({ ...EMPTY_DRAFT, outcome: initialOutcome });
  const { outcome, category, reason, reinforced } = draft;
  const reinforcedId = useId();
  const [showErrors, setShowErrors] = useState(false);
  const write = useClassification(context.findingId);
  /** El envío del que no se sabe si quedó registrado: hasta saberlo no sale otro. */
  const [doubt, setDoubt] = useState<{ readonly sent: Sent; readonly checking: boolean } | null>(
    null,
  );
  const [absent, setAbsent] = useState(false);
  const { notice, local } = write;
  const change = (next: Partial<Draft>) => {
    write.reset();
    setAbsent(false);
    setDraft((last) => ({ ...last, ...next }));
  };
  const categories = reasonCategories(outcome);
  const standing = standingOf(detail?.lifecycle_state ?? null, previous);
  const { inReview, reclassification } = standing;
  const missing = showErrors && (outcome === '' || category === '');
  const formNotice = notice !== null && notice.field !== 'reason_text' ? notice : null;
  const end: ClassificationEnd = {
    settled: (result) => {
      setDoubt(null);
      setDraft(EMPTY_DRAFT);
      setShowErrors(false);
      onWritten({
        classification_id: result.classification_id,
        outcome: result.outcome,
        sequence: result.sequence_in_subject,
      });
    },
    doubted: (sent) => {
      setDoubt({ sent, checking: true });
    },
    unchecked: (sent) => {
      setDoubt({ sent, checking: false });
    },
    absent: () => {
      setDoubt(null);
      setAbsent(true);
    },
  };
  const described = [
    inReview || reclassification ? `${formId}-state` : null,
    formNotice === null ? null : `${formId}-notice`,
  ].filter((id) => id !== null);
  return (
    <form
      aria-label={text('scr09.classify.form')}
      aria-describedby={described.length === 0 ? undefined : described.join(' ')}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        setShowErrors(true);
        setAbsent(false);
        write.submit(draft, previous, end);
      }}
    >
      <h2>{text('scr09.classify.form')}</h2>
      {formNotice !== null && (
        <TextNotice id={`${formId}-notice`} notice={formNotice} written={reason} loopText />
      )}
      {local === 'invalid_input' && <p role="alert">{text('scr09.classify.invalid')}</p>}
      {local === 'unavailable' && <p role="alert">{text('screen_state.unavailable')}</p>}
      {inReview && detail !== undefined && (
        <div role="note" id={`${formId}-state`} data-part="in_review">
          <p>{text('finding_journey.in_review')}</p>
          <FindingActions
            findingId={context.findingId}
            state={detail.lifecycle_state}
            detectionId={detail.subject_kind === 'detection' ? detail.subject_id : null}
            permissions={new Set(context.permissions)}
          />
        </div>
      )}
      {reclassification && (
        <div id={`${formId}-state`} data-part="reclassification">
          <p>
            {text(
              previous > 0 ? 'scr09.classify.reclassification' : 'finding_journey.reclassification',
            )}
          </p>
          {standing.suspends && (
            <p role="note" data-part="suspends">
              {text('scr09.classify.suspends')}
            </p>
          )}
          {standing.resumes && (
            <p role="note" data-part="resumes">
              {text('finding_journey.resumes')}
            </p>
          )}
        </div>
      )}
      <fieldset>
        <legend>{text('scr09.classify.outcome')}</legend>
        {OUTCOMES.map((value) => (
          <label key={value}>
            <input
              type="radio"
              name="outcome"
              value={value}
              checked={outcome === value}
              onChange={() => {
                change({ outcome: value, category: '' });
              }}
            />
            {label('classification_outcome', value)}
          </label>
        ))}
      </fieldset>
      <label>
        {text('scr09.classify.reason_category')}
        <select
          name="reason_category"
          value={category}
          aria-invalid={missing && category === ''}
          onChange={(event) => {
            change({ category: event.currentTarget.value });
          }}
        >
          <option value="">{text('scr09.classify.choose')}</option>
          {categories.values.map((value) => (
            <option key={value} value={value}>
              {label(categories.list, value)}
            </option>
          ))}
        </select>
      </label>
      {missing && <p role="alert">{text('scr09.classify.missing')}</p>}
      <ReasonField
        label={text('scr09.classify.reason_text')}
        name="reason_text"
        value={reason}
        limits={CLASSIFICATION_REASON_LIMITS}
        loopText
        showErrors={showErrors}
        notice={notice?.field === 'reason_text' ? notice : undefined}
        onChange={(value) => {
          change({ reason: value });
        }}
      />
      {reclassification && (
        <div>
          <label>
            <input
              type="checkbox"
              name="reinforced_reason"
              checked={reinforced}
              aria-describedby={`${reinforcedId}-help`}
              onChange={(event) => {
                change({ reinforced: event.currentTarget.checked });
              }}
            />
            {text('scr09.classify.reinforced')}
          </label>
          {/* S3-21: qué declara la casilla, debajo y alineado con la marca. */}
          <p id={`${reinforcedId}-help`} data-part="reinforced_help">
            {text('scr09.classify.reinforced_help')}
          </p>
        </div>
      )}
      {doubt !== null && (
        <DoubtNotice
          {...doubt}
          onCheck={(sent) => {
            write.check(sent, end);
          }}
        />
      )}
      {absent && (
        <p role="alert" data-part="send_failed">
          {text('scr09.classify.doubt.absent')}
        </p>
      )}
      <button type="submit" disabled={write.pending || doubt !== null}>
        {text('scr09.classify.submit')}
      </button>
    </form>
  );
}

/** El estado que clasifica el sistema por el tratamiento del estándar (TASK-619). */
const CONTROLLED_RISK = 'controlled_risk';

/**
 * «Clasificado por el sistema como riesgo controlado (tratamiento vN del estándar)» y por qué no
 * se ofrece clasificar. La versión y su vigencia son las que cita el registro del sistema
 * (`applied_treatment` del detalle), nunca las de hoy.
 */
function ControlledRiskClassification({
  detail,
  timeZone,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
}) {
  const applied = detail.applied_treatment ?? null;
  return (
    <div role="note" data-part="controlled_risk_classification">
      <p data-part="classified_by_system">
        <strong>
          {text('scr09.classify.controlled_risk.by_system')}
          {applied === null ? null : (
            <>
              {' ('}
              <span data-part="applied_treatment_version" data-value={String(applied.version)}>
                {text('scr09.classify.controlled_risk.treatment')} v{applied.version}
              </span>{' '}
              {text('scr09.classify.controlled_risk.of_standard')})
            </>
          )}
        </strong>
      </p>
      {applied === null ? null : (
        <p data-part="applied_treatment_since">
          {text('scr09.classify.controlled_risk.since')}{' '}
          <TimestampWithOffset instant={applied.effective_from} timeZone={timeZone} />
        </p>
      )}
      <p data-part="controlled_risk_why" data-text-key="scr09.classify.controlled_risk.why">
        {text('scr09.classify.controlled_risk.why')}
      </p>
    </div>
  );
}

/** El acceso al lazo del recibo: solo si la sesión puede abrir su grupo de rutas (BR-APP-01). */
function canOpenLoop(permissions: readonly string[]): boolean {
  const group = descriptor.route_groups.find((candidate) => candidate.id === 'loop');
  return group !== undefined && canEnterGroup(group, new Set(permissions));
}

function Anterior() {
  const context = useLoopContext();
  const opening = useOpening();
  const location = useLocation();
  const whole = useWhole();
  const [written, setWritten] = useState<Written | null>(null);
  // Reclasificar se abre a propósito (VIG-365, S3-20): con el botón o al llegar del panel
  // «Siguiente paso» con ese paso; cada apertura monta un formulario nuevo, sin errores previos.
  const [reclassifying, setReclassifying] = useState(() =>
    openRequested(location.state, 'reclassify'),
  );
  const [formKey, setFormKey] = useState(0);
  const detail = useFindingDetail(context, opening);
  const history = useFindingHistory(context, opening);
  const timeZone = plantTimeZone(context, detail.data?.plant_id);
  const receipt = history.data?.classifications.find(
    (item) => item.classification_id === written?.classification_id,
  );
  const state = detail.data?.lifecycle_state;
  // «Riesgo controlado» se abre en modo lectura (TASK-623): nada que clasificar ni reclasificar.
  const controlled = state === CONTROLLED_RISK;
  // Solo la primera clasificación (o la cola, en revisión) se ofrece abierta: todo lo demás es una
  // reclasificación, que suspende o reanuda el lazo (BR-LAZ-24) y no se abre por descuido.
  const intentional = state === undefined || findingAccess(state).includes('reclassify');
  // Un caso del ensayo se consulta: ni se clasifica ni se reclasifica (A-152).
  const trial = detail.data?.trial === true;
  const formShown =
    state !== undefined &&
    !controlled &&
    !trial &&
    (reclassifying || (!intentional && written === null));
  return (
    <main className={layout.page}>
      <LoopNav findingId={context.findingId} />
      <header className={layout.header}>
        <div className={layout.heading}>
          <h1>{text('scr09.classify.title')}</h1>
        </div>
        <PageRefresh
          screen="scr09"
          reads={[
            { fetchedAt: detail.fetchedAt, operation: DETAIL },
            { fetchedAt: history.fetchedAt, operation: HISTORY },
          ]}
        />
      </header>
      <p>{text('scr09.classify.audited')}</p>
      {written !== null && (
        <div data-part="classification_receipt">
          {receipt === undefined ? (
            <p role="status">{text('scr09.classify.receipt_pending')}</p>
          ) : (
            <WriteReceipt
              record={`${text('scr09.classify.receipt')} ${String(written.sequence)}: ${label('classification_outcome', written.outcome)}`}
              roleInUse={receipt.classified_by.role_in_use}
            />
          )}
          {canOpenLoop(context.permissions) && (
            <>
              <p>{text('scr09.classify.receipt_next')}</p>
              <Link
                to={`/findings/${context.findingId}/loop`}
                state={whole}
                className={panel.primary}
                data-primary="true"
              >
                {text('scr09.classify.go_to_loop')}
              </Link>
            </>
          )}
        </div>
      )}
      {detail.data !== undefined && (
        <FindingEvidence
          detail={detail.data}
          zone={zoneName(context, detail.data.zone_id)}
          timeZone={timeZone}
          canViewClips={context.permissions.includes('evidence.read')}
        />
      )}
      <section aria-label={text('scr09.classify.history')}>
        <h2>{text('scr09.classify.history')}</h2>
        {controlled && detail.data !== undefined && (
          <ControlledRiskClassification detail={detail.data} timeZone={timeZone} />
        )}
        <Result query={history}>
          {history.data !== undefined && (
            <>
              {/* La clasificación del sistema no es una de personas: sin «aún no tiene». */}
              {(!controlled ||
                history.data.classifications.length > 0 ||
                history.data.review_resolutions.length > 0) && (
                <ClassificationHistory
                  classifications={history.data.classifications}
                  reviewResolutions={history.data.review_resolutions}
                  timeAggregated={history.data.time_aggregated}
                  timeZone={timeZone}
                />
              )}
              {trial && <TrialNote />}
              {intentional && state !== undefined && !trial && (
                <button
                  type="button"
                  className={panel.secondary}
                  aria-expanded={reclassifying}
                  data-part="reclassify_toggle"
                  onClick={() => {
                    setReclassifying((open) => !open);
                    setFormKey((value) => value + 1);
                  }}
                >
                  {text(
                    reclassifying
                      ? 'scr09.classify.close_reclassification'
                      : 'scr09.classify.open_reclassification',
                  )}
                </button>
              )}
              {formShown && (
                <ClassifyForm
                  key={formKey}
                  context={context}
                  detail={detail.data}
                  previous={Math.max(
                    history.data.classifications.length,
                    detail.data?.classification_count ?? 0,
                  )}
                  initialOutcome={
                    formKey === 0 && !reclassifying ? requestedAnswer(location.state) : ''
                  }
                  onWritten={(value) => {
                    setWritten(value);
                    // Registrada, el formulario se pliega: reclasificar exige volver a abrirlo.
                    setReclassifying(false);
                    setFormKey((current) => current + 1);
                    // La escritura confirmada es la acción explícita que vuelve a pedir lo auditado.
                    history.request();
                    detail.request();
                  }}
                />
              )}
            </>
          )}
        </Result>
      </section>
    </main>
  );
}

/** Quien responde observaciones la ve en sus cuatro pasos (A-141). */
export default function Page() {
  return (
    <InSteps>
      <Anterior />
    </InSteps>
  );
}
