/**
 * SCR-04 · Tratamiento por estándar (TASK-623; V3.1 y V3.2 del plan de salida a productivo).
 *
 * Junto a cada estándar de la zona: qué hace la organización con sus hallazgos **nuevos**
 * («Requiere plan de acción» o «Riesgo controlado, sin plan»), con su versión, quién lo decidió y
 * desde cuándo. Un hallazgo en «Riesgo controlado» entra, se cuenta en los indicadores y no pide
 * plan, avisos, recordatorios ni plazos (regla del dueño, condición 4).
 *
 * - Cambiarlo pide el tratamiento nuevo y el motivo (`ReasonField`, límites del esquema generado),
 *   y se confirma con el aviso de que vale para los hallazgos que lleguen desde ahora; los ya
 *   recibidos no cambian. El acuse (`role="status"`) dice la versión nueva que devolvió el
 *   servidor. La consola no guarda nada propio: todo sale de `GET`/`PUT` del tratamiento.
 * - Leerlo pide `catalog.read`, como las demás lecturas del catálogo; cambiarlo, `catalog.manage`.
 *   Con `catalog.read` y sin `catalog.manage` se ve en solo lectura, sin controles. Sin
 *   `catalog.read`, o bajo concesión de proveedor (el servidor la deniega: es del lazo del
 *   cliente), no se pide ni se muestra nada.
 */
import { useId, useState } from 'react';
import { FieldNotice, NoticeStack } from '@/components/NoticeStack/NoticeStack';
import { noticeForField } from '@/components/NoticeStack/notice';
import { ReasonField, reasonIssueKey, submittedText } from '@/components/ReasonField/ReasonField';
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { WriteReceipt } from '@/components/WriteReceipt/WriteReceipt';
import {
  catalogClock,
  catalogPort,
  TREATMENT_REASON_LIMITS as LIMITS,
  TREATMENTS,
  treatmentNotice,
  type Treatment,
} from '@/ports/scr04Catalog';
import { useScreenMutation } from '@/state/query';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { Result, useCatalogQuery } from './shared';

type TreatmentValue = Treatment['treatment'];

/** «Tratamiento: Riesgo controlado, sin plan · versión 2», el registro del acuse. */
function treatmentRecord(treatment: Treatment): string {
  return `${text('scr04.treatment.receipt')}: ${label('standard_treatment', treatment.treatment)} · ${text('scr04.treatment.version')} ${String(treatment.version)}`;
}

function TreatmentSummary({
  treatment,
  timeZone,
}: {
  readonly treatment: Treatment;
  readonly timeZone: string;
}) {
  return (
    <>
      <dl>
        <dt>{text('scr04.treatment.current')}</dt>
        <dd data-part="treatment_value" data-value={treatment.treatment}>
          {label('standard_treatment', treatment.treatment)}
        </dd>
        <dt>{text('scr04.treatment.version')}</dt>
        <dd data-part="treatment_version" data-value={String(treatment.version)}>
          {treatment.version === 0
            ? text('scr04.treatment.default_version')
            : String(treatment.version)}
        </dd>
        {treatment.effective_from !== null && (
          <>
            <dt>{text('scr04.treatment.since')}</dt>
            <dd data-part="treatment_since">
              <TimestampWithOffset instant={treatment.effective_from} timeZone={timeZone} />
            </dd>
          </>
        )}
        {treatment.set_by !== null && (
          <>
            <dt>{text('scr04.treatment.set_by')}</dt>
            <dd data-part="treatment_set_by">
              {treatment.set_by.display_name} · {label('role', treatment.set_by.role_in_use)}
            </dd>
          </>
        )}
        {treatment.reason !== null && (
          <>
            <dt>{text('scr04.treatment.reason_current')}</dt>
            <dd data-part="treatment_reason">{treatment.reason}</dd>
          </>
        )}
      </dl>
      <p
        data-part="treatment_meaning"
        data-text-key={`scr04.treatment.meaning.${treatment.treatment}`}
      >
        {text(`scr04.treatment.meaning.${treatment.treatment}`)}
      </p>
    </>
  );
}

function TreatmentForm({
  zoneId,
  standardId,
  current,
  onWritten,
  onCancel,
}: {
  readonly zoneId: string;
  readonly standardId: string;
  readonly current: Treatment;
  readonly onWritten: (written: Treatment) => void;
  readonly onCancel: () => void;
}) {
  const id = useId();
  // Solo hay dos: se ofrece de partida el que no está vigente.
  const [choice, setChoice] = useState<TreatmentValue>(
    TREATMENTS.find((value) => value !== current.treatment) ?? current.treatment,
  );
  const [reason, setReason] = useState('');
  const [showErrors, setShowErrors] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const mutation = useScreenMutation({
    write: (body: { treatment: TreatmentValue; reason: string }) =>
      catalogPort.changeTreatment.write({
        path: { zone_id: zoneId, standard_id: standardId },
        body,
      }),
    invalidates: { screen: 'scr04', resources: ['catalog'] },
  });
  const notice = treatmentNotice(mutation.error);
  const notices = notice === null ? [] : [notice];
  const formNotice = noticeForField(notices, 'form');
  const unchanged = choice === current.treatment;
  return (
    <form
      noValidate
      aria-label={text('scr04.treatment.change')}
      data-part="treatment_form"
      onSubmit={(event) => {
        event.preventDefault();
        setShowErrors(true);
        if (unchanged || reasonIssueKey(reason, LIMITS, { loopText: true }) !== null) return;
        mutation.reset();
        setConfirming(true);
      }}
    >
      <NoticeStack
        notices={notices}
        clock={catalogClock()}
        onDismiss={() => {
          mutation.reset();
        }}
      />
      {formNotice === undefined ? null : (
        <FieldNotice id={`${id}-form-notice`} notice={formNotice} />
      )}
      <fieldset disabled={confirming}>
        <legend>{text('scr04.treatment.choice')}</legend>
        {TREATMENTS.map((value) => (
          <label key={value}>
            <input
              type="radio"
              name={`${id}-treatment`}
              value={value}
              checked={choice === value}
              aria-describedby={`${id}-${value}-meaning`}
              onChange={() => {
                mutation.reset();
                setChoice(value);
              }}
            />
            {label('standard_treatment', value)}
            <span id={`${id}-${value}-meaning`} data-part="treatment_option_meaning">
              {' '}
              — {text(`scr04.treatment.meaning.${value}`)}
            </span>
          </label>
        ))}
        {showErrors && unchanged ? (
          <p role="alert" data-part="treatment_unchanged" data-text-key="scr04.treatment.unchanged">
            {text('scr04.treatment.unchanged')}
          </p>
        ) : null}
        <ReasonField
          label={text('scr04.treatment.reason')}
          name="reason"
          value={reason}
          onChange={(value) => {
            mutation.reset();
            setReason(value);
          }}
          limits={LIMITS}
          loopText
          showErrors={showErrors}
          notice={noticeForField(notices, 'reason')}
        />
      </fieldset>
      {confirming ? (
        <div role="group" aria-labelledby={`${id}-confirm`} data-part="treatment_confirm">
          <p id={`${id}-confirm`}>
            <strong>{text('scr04.treatment.confirm_title')}</strong>
          </p>
          <p
            data-part="treatment_new_findings_only"
            data-text-key="scr04.treatment.new_findings_only"
          >
            {text('scr04.treatment.new_findings_only')}
          </p>
          <button
            type="button"
            disabled={mutation.status === 'pending'}
            onClick={() => {
              void mutation
                .run({ treatment: choice, reason: submittedText(reason) })
                .then(onWritten)
                .catch(() => {
                  // El rechazo se ancla al motivo o al formulario; lo escrito se conserva.
                  setConfirming(false);
                });
            }}
          >
            {text('scr04.treatment.confirm')}
          </button>
          <button
            type="button"
            onClick={() => {
              setConfirming(false);
            }}
          >
            {text('scr04.treatment.back')}
          </button>
        </div>
      ) : (
        <>
          <button type="submit">{text('scr04.treatment.review')}</button>
          <button type="button" onClick={onCancel}>
            {text('scr04.treatment.cancel')}
          </button>
        </>
      )}
    </form>
  );
}

function TreatmentPanel({
  zoneId,
  standardId,
  timeZone,
  canManage,
}: {
  readonly zoneId: string;
  readonly standardId: string;
  readonly timeZone: string;
  readonly canManage: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [written, setWritten] = useState<Treatment | null>(null);
  const query = useCatalogQuery(
    'GET /loop/zones/{zone_id}/standards/{standard_id}/treatment',
    `${zoneId}:${standardId}`,
    (signal) =>
      catalogPort.treatment.read({ path: { zone_id: zoneId, standard_id: standardId } }, signal),
  );
  // Tras un cambio aceptado, lo que devolvió el servidor hasta que la relectura lo alcance.
  const read = query.data;
  const current =
    written !== null && (read === undefined || written.version > read.version) ? written : read;
  return (
    <>
      <Result query={query}>
        {current === undefined ? null : (
          <TreatmentSummary treatment={current} timeZone={timeZone} />
        )}
      </Result>
      {written === null ? null : (
        <WriteReceipt
          record={treatmentRecord(written)}
          roleInUse={written.set_by?.role_in_use ?? null}
        />
      )}
      {current === undefined || !canManage ? null : editing ? (
        <TreatmentForm
          zoneId={zoneId}
          standardId={standardId}
          current={current}
          onWritten={(result) => {
            setWritten(result);
            setEditing(false);
            void query.refresh();
          }}
          onCancel={() => {
            setEditing(false);
          }}
        />
      ) : (
        <button
          type="button"
          data-part="treatment_change"
          onClick={() => {
            setWritten(null);
            setEditing(true);
          }}
        >
          {text('scr04.treatment.change')}
        </button>
      )}
    </>
  );
}

export function TreatmentField({
  zoneId,
  standardId,
  timeZone,
  canRead,
  canManage,
  underConcession,
}: {
  readonly zoneId: string;
  readonly standardId: string;
  readonly timeZone: string;
  readonly canRead: boolean;
  readonly canManage: boolean;
  /** Sesión de proveedor bajo concesión: el servidor deniega el tratamiento del cliente. */
  readonly underConcession: boolean;
}) {
  if (!canRead || underConcession) return null;
  return (
    <section aria-label={text('scr04.treatment.title')} data-part="treatment">
      <h4>{text('scr04.treatment.title')}</h4>
      <TreatmentPanel
        zoneId={zoneId}
        standardId={standardId}
        timeZone={timeZone}
        canManage={canManage}
      />
    </section>
  );
}
