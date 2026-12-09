/** Borrador en memoria; validación espejo antes de cada escritura, sin reglas de autorización. */
import { Fragment, useId, useState } from 'react';
import { FieldError } from '@/components/DateFields/FieldError';
import { FieldNotice } from '@/components/NoticeStack/NoticeStack';
import { ReasonField } from '@/components/ReasonField/ReasonField';
import { WriteReceipt } from '@/components/WriteReceipt/WriteReceipt';
import {
  bodyIssues,
  PARAMETER_OPERATIONS,
  parameterReasonLimits,
  parametersNotice,
  parametersPort,
  reasonValid,
  screenLabel,
  type Camera,
  type Catalog,
  type ParameterKind,
} from '@/ports/scr04Parameters';
import { useScreenMutation } from '@/state/query';
import { text } from '@/texts';
import {
  citedSignalMissing,
  declaredSignals,
  processBody,
  processDraft,
  processIssues,
  ProcessContextFields,
} from './ProcessContextFields';
import { cameraIssues, rejectedCamera, type CameraIssue } from './cameraReferences';
import { Failure } from './shared';
import { signalDrafts, signalIssues, SignalFields, signalsBody } from './SignalFields';
import styles from './parameters.module.css';

const KINDS: readonly ParameterKind[] = [
  'cameras',
  'minimum_coverage',
  'signals',
  'thresholds',
  'windows',
  'process_context',
];
const emptyCamera = (): Camera => ({
  camera_id: '',
  code: '',
  role_in_zone: 'primary',
  declared_min_fps: 1,
  stream_reference: '',
});

function object(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
function initialNumbers(initial: Catalog) {
  const numericText = (value: unknown) =>
    typeof value === 'number' && Number.isFinite(value) ? String(value) : '';
  const thresholds = object(initial.catalog.thresholds);
  const coverage = object(initial.catalog.minimum_coverage);
  const clip = object(initial.catalog.clip_window);
  const episode = object(initial.catalog.episode);
  return {
    review: numericText(thresholds.review),
    publication: numericText(thresholds.publication),
    required_count: numericText(coverage.required_count),
    pre_seconds: numericText(clip.pre_seconds),
    post_seconds: numericText(clip.post_seconds),
    grouping_window_ms: numericText(episode.grouping_window_ms),
    max_segment_ms: numericText(episode.max_segment_ms),
  };
}

const ISSUE_KEYS: Readonly<Record<CameraIssue, string>> = {
  invalid: 'scr04.parameters.stream_reference_invalid',
  repeated: 'scr04.parameters.stream_reference_repeated',
};

/** El texto del problema de la referencia de la cámara `index` (la repetida dice cuál es). */
function issueMessage(issue: CameraIssue, index: number): string {
  return issue === 'repeated'
    ? `${text(ISSUE_KEYS.repeated)} ${String(index + 1)}.`
    : text(ISSUE_KEYS.invalid);
}

/** Las cámaras de la versión vigente con la referencia guardada de cada una (O-70). */
function initialCameras(initial: Catalog, references: Readonly<Record<string, string>>): Camera[] {
  if (!Array.isArray(initial.catalog.cameras)) return [emptyCamera()];
  return initial.catalog.cameras.map((value: unknown) => {
    const camera = object(value);
    const cameraId = typeof camera.camera_id === 'string' ? camera.camera_id : '';
    return {
      camera_id: cameraId,
      code: typeof camera.code === 'string' ? camera.code : '',
      role_in_zone: camera.role_in_zone === 'redundant' ? 'redundant' : 'primary',
      declared_min_fps: typeof camera.declared_min_fps === 'number' ? camera.declared_min_fps : 1,
      stream_reference: Object.hasOwn(references, cameraId) ? (references[cameraId] ?? '') : '',
    };
  });
}

export function ParameterForm({
  zoneId,
  initial,
  references = {},
}: {
  readonly zoneId: string;
  readonly initial: Catalog;
  /** `camera_id` → referencia de conexión guardada (O-70); vacío si no se pudo leer. */
  readonly references?: Readonly<Record<string, string>>;
}) {
  const id = useId();
  const [kind, setKind] = useState<ParameterKind>('thresholds');
  const [numbers, setNumbers] = useState(() => initialNumbers(initial));
  const [cameras, setCameras] = useState<Camera[]>(() => initialCameras(initial, references));
  // Las cámaras del último envío: el rechazo del servidor se ancla a la suya (O-70).
  const [sentCameras, setSentCameras] = useState<readonly Camera[]>([]);
  const [cameraIds, setCameraIds] = useState(() => {
    const ids = object(initial.catalog.minimum_coverage).required_camera_ids;
    return Array.isArray(ids)
      ? ids.filter((value): value is string => typeof value === 'string').join('\n')
      : '';
  });
  const [signals, setSignals] = useState(() => signalDrafts(initial));
  // El selector de la variable de estado solo ofrece las señales de la versión publicada.
  const [declared] = useState(() => declaredSignals(initial));
  const [process, setProcess] = useState(() => processDraft(initial));
  const [reason, setReason] = useState('');
  const [attempted, setAttempted] = useState(false);
  const [issue, setIssue] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<Catalog | null>(null);
  const mutation = useScreenMutation({
    write: async (input: { kind: ParameterKind; body: Record<string, unknown> }) => {
      const path = { zone_id: zoneId };
      // Cada operación mantiene su cuerpo generado; el discriminante solo selecciona el puerto.
      switch (input.kind) {
        case 'cameras':
          return parametersPort.cameras.write({
            path,
            body: input.body as Parameters<typeof parametersPort.cameras.write>[0]['body'],
          });
        case 'minimum_coverage':
          return parametersPort.minimum_coverage.write({
            path,
            body: input.body as Parameters<typeof parametersPort.minimum_coverage.write>[0]['body'],
          });
        case 'signals':
          return parametersPort.signals.write({
            path,
            body: input.body as Parameters<typeof parametersPort.signals.write>[0]['body'],
          });
        case 'thresholds':
          return parametersPort.thresholds.write({
            path,
            body: input.body as Parameters<typeof parametersPort.thresholds.write>[0]['body'],
          });
        case 'windows':
          return parametersPort.windows.write({
            path,
            body: input.body as Parameters<typeof parametersPort.windows.write>[0]['body'],
          });
        case 'process_context':
          return parametersPort.process_context.write({
            path,
            body: input.body as Parameters<typeof parametersPort.process_context.write>[0]['body'],
          });
      }
    },
    invalidates: { screen: 'scr04', resources: ['catalog', 'regression'] },
  });
  const serverNotice = parametersNotice(mutation.error);
  const rejected =
    kind === 'cameras' ? rejectedCamera(serverNotice?.error.detail_code, sentCameras) : null;
  const localIssues = cameraIssues(cameras);
  /** El problema que se muestra en la referencia de la cámara `index`, si lo hay. */
  const referenceProblem = (index: number) => {
    if (rejected?.index === index) return { kind: 'server' as const, issue: rejected.issue };
    const issue = localIssues.get(index);
    const written = (cameras[index]?.stream_reference ?? '') !== '';
    return issue !== undefined && (attempted || written) ? { kind: 'local' as const, issue } : null;
  };
  const numeric = (name: keyof typeof numbers) => (
    <label key={name}>
      {text(`scr04.parameters.${name}`)}
      <input
        name={name}
        type="number"
        step="any"
        value={numbers[name]}
        aria-describedby={issue === null ? undefined : `${id}-issue`}
        aria-invalid={issue !== null}
        onChange={(event) => {
          setNumbers({ ...numbers, [name]: event.target.value });
        }}
      />
    </label>
  );
  const submit = async () => {
    if (mutation.status === 'pending') return;
    setAttempted(true);
    setIssue(null);
    setReceipt(null);
    mutation.reset();
    if (!reasonValid(reason)) return;
    const body: Record<string, unknown> = { reason_es: reason.normalize('NFC') };
    const number = (name: keyof typeof numbers) =>
      numbers[name].trim() === '' ? NaN : Number(numbers[name]);
    switch (kind) {
      case 'cameras':
        // La referencia de conexión, en vivo (O-70): nada se envía vacía, mal escrita o repetida.
        if (localIssues.size > 0) {
          setIssue('scr04.parameters.camera_fix_fields');
          return;
        }
        body.cameras = cameras;
        setSentCameras(cameras);
        break;
      case 'minimum_coverage':
        Object.assign(body, {
          required_count: number('required_count'),
          required_camera_ids: cameraIds.trim() === '' ? [] : cameraIds.trim().split(/\s+/u),
        });
        break;
      case 'signals':
        // Una variable de estado publicada no puede quedarse sin su señal (regla 7, A-129).
        if (citedSignalMissing(initial, signals)) {
          setIssue('scr04.parameters.signal_cited_by_process');
          return;
        }
        // Reglas (9) y (10) del contrato, en vivo (TASK-628): nada se envía con un problema.
        if (signalIssues(signals).size > 0) {
          setIssue('scr04.parameters.signal_fix_fields');
          return;
        }
        body.signals = signalsBody(signals);
        break;
      case 'thresholds':
        Object.assign(body, { review: number('review'), publication: number('publication') });
        if (number('review') >= number('publication')) {
          setIssue('scr04.parameters.threshold_order');
          return;
        }
        break;
      case 'windows':
        Object.assign(body, {
          clip_window: { pre_seconds: number('pre_seconds'), post_seconds: number('post_seconds') },
          episode: {
            grouping_window_ms: number('grouping_window_ms'),
            max_segment_ms: number('max_segment_ms'),
          },
        });
        break;
      case 'process_context': {
        const problems = processIssues(process, declared);
        if (problems.size > 0) {
          setIssue('scr04.parameters.process_fix_fields');
          return;
        }
        Object.assign(body, processBody(process));
        break;
      }
    }
    const issues = bodyIssues(PARAMETER_OPERATIONS[kind], body);
    if (issues.length > 0) {
      setIssue(issues[0]?.key ?? 'validation.invalid');
      return;
    }
    try {
      setReceipt(await mutation.run({ kind, body }));
      setReason('');
      setAttempted(false);
    } catch {
      /* El aviso del servidor prevalece y el borrador se conserva. */
    }
  };
  return (
    <form
      aria-label={text('scr04.parameters.title')}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
      className={styles.form}
    >
      <fieldset disabled={mutation.status === 'pending'}>
        <legend>{text('scr04.parameters.title')}</legend>
        <label>
          {text('scr04.parameters.parameter')}
          <select
            value={kind}
            onChange={(event) => {
              setKind(event.target.value as ParameterKind);
              setIssue(null);
              mutation.reset();
            }}
          >
            {KINDS.map((item) => (
              <option key={item} value={item}>
                {text(`scr04.parameters.${item}`)}
              </option>
            ))}
          </select>
        </label>
        {kind === 'thresholds' && (
          <>
            {numeric('review')}
            {numeric('publication')}
          </>
        )}
        {kind === 'minimum_coverage' && (
          <>
            {numeric('required_count')}
            <label>
              {text('scr04.parameters.required_camera_ids')}
              <textarea
                value={cameraIds}
                onChange={(event) => {
                  setCameraIds(event.target.value);
                }}
              />
            </label>
          </>
        )}
        {kind === 'windows' && (
          <>
            {numeric('pre_seconds')}
            {numeric('post_seconds')}
            {numeric('grouping_window_ms')}
            {numeric('max_segment_ms')}
          </>
        )}
        {kind === 'signals' && (
          <SignalFields signals={signals} onChange={setSignals} showAll={attempted} />
        )}
        {kind === 'process_context' && (
          <ProcessContextFields
            draft={process}
            signals={declared}
            showAll={attempted}
            onChange={setProcess}
          />
        )}
        {kind === 'cameras' && (
          <>
            <p>{text('scr04.parameters.stream_help')}</p>
            {cameras.map((camera, index) => (
              <fieldset key={index}>
                <legend>{`${text('scr04.parameters.cameras')} ${String(index + 1)}`}</legend>
                {(['camera_id', 'code', 'declared_min_fps', 'stream_reference'] as const).map(
                  (field) => {
                    const problem = field === 'stream_reference' ? referenceProblem(index) : null;
                    const problemId = `${id}-camera-${String(index)}-reference`;
                    return (
                      <Fragment key={field}>
                        <label>
                          {text(`scr04.parameters.${field}`)}
                          <input
                            type={field === 'declared_min_fps' ? 'number' : 'text'}
                            value={camera[field]}
                            aria-invalid={problem === null ? undefined : true}
                            aria-describedby={problem === null ? undefined : problemId}
                            onChange={(event) => {
                              setCameras(
                                cameras.map((item, position) =>
                                  position === index
                                    ? {
                                        ...item,
                                        [field]:
                                          field === 'declared_min_fps'
                                            ? Number(event.target.value)
                                            : event.target.value,
                                      }
                                    : item,
                                ),
                              );
                            }}
                          />
                          {problem?.kind === 'local' && (
                            <FieldError
                              id={problemId}
                              textKey={ISSUE_KEYS[problem.issue]}
                              {...(problem.issue === 'repeated'
                                ? { detail: String(index + 1) }
                                : {})}
                            />
                          )}
                        </label>
                        {problem?.kind === 'server' && serverNotice !== null && (
                          <FieldNotice
                            id={problemId}
                            notice={serverNotice}
                            message={issueMessage(problem.issue, index)}
                          />
                        )}
                      </Fragment>
                    );
                  },
                )}
                <label>
                  {text('scr04.parameters.role_in_zone')}
                  <select
                    value={camera.role_in_zone}
                    onChange={(event) => {
                      setCameras(
                        cameras.map((item, position) =>
                          position === index
                            ? {
                                ...item,
                                role_in_zone: event.target.value as Camera['role_in_zone'],
                              }
                            : item,
                        ),
                      );
                    }}
                  >
                    {(['primary', 'redundant'] as const).map((role) => (
                      <option value={role} key={role}>
                        {screenLabel('camera_role_in_zone', role)}
                      </option>
                    ))}
                  </select>
                </label>
                <button
                  type="button"
                  onClick={() => {
                    setCameras(cameras.filter((_, position) => position !== index));
                  }}
                >
                  {text('scr04.parameters.remove_camera')}
                </button>
              </fieldset>
            ))}
            <button
              type="button"
              onClick={() => {
                setCameras([...cameras, emptyCamera()]);
              }}
            >
              {text('scr04.parameters.add_camera')}
            </button>
          </>
        )}
        <ReasonField
          label={text('scr04.parameters.reason')}
          value={reason}
          onChange={setReason}
          limits={parameterReasonLimits}
          showErrors={attempted}
        />
        {rejected === null && <Failure error={mutation.error} />}
        {mutation.error === null && issue !== null && (
          <p id={`${id}-issue`} role="alert">
            {text(issue)}
          </p>
        )}
        <button type="submit">{text('scr04.parameters.save')}</button>
      </fieldset>
      {receipt !== null && (
        <>
          <WriteReceipt
            record={`${text('scr04.parameters.version')} ${String(receipt.catalog_version)}`}
            roleInUse={receipt.role_in_use}
          />
          {/* Configuración crítica (A-97, BR-GOB-52): un cambio que entra en los predicados deja
              la regresión de la zona pendiente; las variables de proceso no. */}
          {receipt.changed_fields.some((field) => field !== 'process_context') && (
            <p data-part="regression_note" data-text-key="scr04.parameters.regression_note">
              {text('scr04.parameters.regression_note')}
            </p>
          )}
        </>
      )}
    </form>
  );
}
