/**
 * SCR-11, grupo `root_cause` (`/findings/:finding_state_id/root-cause`, `root_cause.analyze`):
 * análisis de causa raíz guiado con asistente (IF-10).
 *
 * Al entrar, la pantalla lee el análisis en curso del hallazgo (VIG-363,
 * `GET …/root-cause-analyses/in-progress`, sin caché): si hay uno guardado sin terminar muestra su
 * estado, sus porqués y si tiene un borrador del asistente, y «Continuar» lo retoma con ese
 * borrador marcado; «Iniciar» solo aparece si no hay ninguno, porque SUP-U05-16 crea un análisis
 * nuevo en cada llamada (el inicio es siempre una acción explícita de la persona). Sin el texto
 * del estándar (`503 loop_standard_text_unavailable`, diferencia 8) la pantalla lo explica y
 * permite reintentar; un hallazgo fuera del alcance responde la pantalla uniforme «no disponible
 * en su alcance».
 */
import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router';

import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { doubtOf } from '@/pages/shared/safeWrite';
import { opensSteps } from '@/pages/shared/observationDoor';
import { ScreenState } from '@/pages/shared/ScreenState';
import { ToObservation } from '@/pages/shared/ToObservation';
import { TrialNote } from '@/pages/shared/Trial';
import {
  correlationIdOf,
  plantTimeZone,
  rootCauseFailure,
  rootCausePort,
  type Analysis,
  type AnalysisInProgress,
} from '@/ports/scr11RootCause';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import { label, labelInline } from '@/texts/labels';

import { Workspace } from './Workspace';
import type { RootCauseDraft } from './whySteps';

type Start =
  | { readonly status: 'idle' | 'pending' }
  | {
      readonly status: 'started';
      readonly analysis: Analysis;
      readonly resumeRequestId: string | null;
    }
  | { readonly status: 'failed'; readonly error: unknown };

type Current =
  | { readonly status: 'loading' }
  | { readonly status: 'ready'; readonly value: AnalysisInProgress }
  | { readonly status: 'failed'; readonly error: unknown };

/** El análisis en curso del hallazgo, leído al entrar y sin caché (lo último guardado). */
function useInProgress(findingId: string, attempt: number): Current {
  const key = `${findingId}:${String(attempt)}`;
  const [result, setResult] = useState<{ readonly key: string; readonly current: Current } | null>(
    null,
  );
  useEffect(() => {
    const controller = new AbortController();
    rootCausePort.inProgress
      .read({ path: { finding_state_id: findingId } }, controller.signal)
      .then(
        (value) => {
          if (!controller.signal.aborted) setResult({ key, current: { status: 'ready', value } });
        },
        (error: unknown) => {
          if (!controller.signal.aborted) setResult({ key, current: { status: 'failed', error } });
        },
      );
    return () => {
      controller.abort();
    };
  }, [findingId, key]);
  // Cada intento (otro hallazgo o «repetir») está cargando hasta que llega su respuesta.
  return result?.key === key ? result.current : { status: 'loading' };
}

/** El análisis guardado sin terminar: su estado, sus porqués y el borrador, con «Continuar». */
function InProgress({
  analysis,
  hasDraft,
  onContinue,
}: {
  readonly analysis: Analysis;
  readonly hasDraft: boolean;
  readonly onContinue: () => void;
}) {
  const { principal } = useUiSession();
  const hierarchy = useScreenQuery({
    key: screenKey({
      screen: 'scr11',
      operation: 'GET /hierarchy',
      scope: principal?.organization.organization_id ?? 'none',
      concession: principal?.concession_id ?? null,
    }),
    policy: policyFor('GET /hierarchy'),
    read: ({ signal }) => rootCausePort.hierarchy.read({}, signal),
  });
  const timeZone = plantTimeZone(hierarchy.data, analysis.zone_id) ?? 'UTC';
  return (
    <section aria-label={text('scr11.in_progress')} data-part="in-progress">
      <h2>{text('scr11.in_progress')}</h2>
      <p>{text('scr11.in_progress_intro')}</p>
      <dl>
        <dt>{text('scr11.state')}</dt>
        <dd data-part="analysis-state">{label('root_cause_analysis_state', analysis.state)}</dd>
        <dt>{text('scr11.saved_at')}</dt>
        <dd>
          <TimestampWithOffset instant={analysis.updated_at} timeZone={timeZone} />
        </dd>
      </dl>
      <h3>{text('scr11.summary_whys')}</h3>
      {analysis.why_steps.length === 0 ? (
        <p>{text('scr11.no_whys')}</p>
      ) : (
        <ol data-part="summary-whys">
          {analysis.why_steps.map((step) => (
            <li key={step.step_index}>
              {step.statement}
              {step.category === null ? null : ` (${labelInline('cause_category', step.category)})`}
            </li>
          ))}
        </ol>
      )}
      <p data-part="draft-notice">
        {text(hasDraft ? 'scr11.in_progress_draft' : 'scr11.in_progress_no_draft')}
      </p>
      <button type="button" onClick={onContinue}>
        {text('scr11.continue')}
      </button>
    </section>
  );
}

export default function Page() {
  const { finding_state_id = '' } = useParams();
  return <RootCause findingId={finding_state_id} />;
}

/** La vuelta: a la observación en sus pasos, o al detalle para quien la abre ahí (A-141). */
function Back({ findingId }: { readonly findingId: string }) {
  const { principal } = useUiSession();
  return opensSteps(new Set(principal?.effective_permissions ?? [])) ? (
    <ToObservation findingId={findingId} steps />
  ) : (
    <Link to={`/findings/${encodeURIComponent(findingId)}`}>{text('scr11.back_to_finding')}</Link>
  );
}

/** El análisis de `findingId`: en su pantalla o, con `onSigned`, dentro de otra (A-141). */
export function RootCause({
  findingId: finding_state_id,
  kept = null,
  onDraft,
  onSigned,
}: {
  readonly findingId: string;
  /** Lo que se dejó escrito al salir; `onDraft` lo guarda. */
  readonly kept?: RootCauseDraft | null;
  readonly onDraft?: (draft: RootCauseDraft | null) => void;
  readonly onSigned?: (analysis: Analysis) => void;
}) {
  const [attempt, setAttempt] = useState(0);
  const current = useInProgress(finding_state_id, attempt);
  const [start, setStart] = useState<Start>({ status: 'idle' });
  /** El análisis que se dejó a medias: al volver se entra en él directamente. */
  const [left] = useState(kept?.analysisId ?? null);
  const resumed: Start =
    start.status === 'idle' &&
    left !== null &&
    current.status === 'ready' &&
    !current.value.trial &&
    current.value.analysis?.analysis_id === left
      ? {
          status: 'started',
          analysis: current.value.analysis,
          resumeRequestId: current.value.assistant_request_id,
        }
      : start;

  if (resumed.status === 'started') {
    return (
      <Workspace
        key={resumed.analysis.analysis_id}
        initial={resumed.analysis}
        findingId={finding_state_id}
        resumeRequestId={resumed.resumeRequestId}
        kept={kept?.analysisId === resumed.analysis.analysis_id ? kept : null}
        {...(onDraft === undefined ? {} : { onDraft })}
        {...(onSigned === undefined ? {} : { onSigned })}
      />
    );
  }

  const readFailure = current.status === 'failed' ? rootCauseFailure(current.error) : null;
  const failure = start.status === 'failed' ? rootCauseFailure(start.error) : readFailure;
  if (failure === 'not_available_in_scope') return <ScreenState state="not_available_in_scope" />;
  const correlationId =
    start.status === 'failed'
      ? correlationIdOf(start.error)
      : current.status === 'failed'
        ? correlationIdOf(current.error)
        : undefined;
  const pending = start.status === 'pending';
  const run = () => {
    setStart({ status: 'pending' });
    rootCausePort.start.write({ path: { finding_state_id } }).then(
      (analysis) => {
        setStart({ status: 'started', analysis, resumeRequestId: null });
      },
      (error: unknown) => {
        // Cada inicio crea un análisis: si no se sabe si quedó, se vuelve a mirar, no a iniciar.
        if (doubtOf(error) !== null) {
          setStart({ status: 'idle' });
          setAttempt((value) => value + 1);
        } else setStart({ status: 'failed', error });
      },
    );
  };
  const saved = current.status === 'ready' ? current.value.analysis : null;
  // Un caso del ensayo se consulta: ni se empieza ni se retoma su análisis (A-152).
  const trial = current.status === 'ready' && current.value.trial;
  const embedded = onSigned !== undefined;
  const Wrapper = embedded ? 'div' : 'main';
  return (
    <Wrapper data-part="root_cause">
      {!embedded && (
        <>
          <nav aria-label={text('navigation.scr11')}>
            <Back findingId={finding_state_id} />
          </nav>
          <h1>{text('navigation.scr11')}</h1>
          <p>{text('scr11.intro')}</p>
        </>
      )}
      {current.status === 'loading' || pending ? <ScreenState state="loading" /> : null}
      {current.status === 'ready' && kept !== null && kept.analysisId === left ? (
        <div role="alert" data-part="left_behind">
          <p>{text('scr11.left_behind')}</p>
          <p>
            «
            {[
              ...kept.whys.map(({ statement }) => statement),
              kept.root.statement,
              kept.root.conclusion,
            ]
              .filter((written) => written.trim() !== '')
              .join(' · ')}
            »
          </p>
          <button
            type="button"
            onClick={() => {
              onDraft?.(null);
            }}
          >
            {text('scr11.left_discard')}
          </button>
        </div>
      ) : null}
      {failure === 'standard_text_unavailable' ? (
        <p role="alert" data-part="standard-text-unavailable">
          {text('scr11.standard_text_unavailable')}
        </p>
      ) : null}
      {failure === 'unavailable' ? <ScreenState state="unavailable" /> : null}
      {failure === 'error' ? (
        <ScreenState
          state="error"
          {...(correlationId === undefined ? {} : { correlationId })}
          {...(start.status === 'failed'
            ? {}
            : {
                onRetry: () => {
                  setAttempt((value) => value + 1);
                },
              })}
        />
      ) : null}
      {trial ? <TrialNote /> : null}
      {saved !== null && current.status === 'ready' && !trial ? (
        <InProgress
          analysis={saved}
          hasDraft={current.value.assistant_request_id !== null}
          onContinue={() => {
            setStart({
              status: 'started',
              analysis: saved,
              resumeRequestId: current.value.assistant_request_id,
            });
          }}
        />
      ) : null}
      {current.status === 'ready' && saved === null && !trial ? (
        <>
          <button type="button" disabled={pending} onClick={run}>
            {text(
              pending
                ? 'scr11.starting'
                : start.status === 'failed'
                  ? 'scr11.retry_start'
                  : 'scr11.start',
            )}
          </button>
          <p>{text('scr11.start_new_notice')}</p>
        </>
      ) : null}
    </Wrapper>
  );
}
