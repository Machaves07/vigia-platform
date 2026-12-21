/** Contexto propio de las tres subrutas; las lecturas del expediente son solo a demanda. */
import { useState, type ReactNode } from 'react';
import { Link, useParams } from 'react-router';
import { FieldNotice } from '@/components/NoticeStack/NoticeStack';
import { TextNotice } from '@/components/ReasonField/TextNotice';
import { RefreshIndicator } from '@/components/RefreshIndicator/RefreshIndicator';
import { opensSteps } from '@/pages/shared/observationDoor';
import { useWhole } from '@/pages/shared/useWhole';
import { ScreenState } from '@/pages/shared/ScreenState';
import { allowedOn, TrialNote } from '@/pages/shared/Trial';
import { ToObservation } from '@/pages/shared/ToObservation';
import {
  closureClock,
  closureNotice,
  closurePort,
  readHistory,
  type Detail,
} from '@/ports/scr09Closure';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import { ClosureHistory } from './History';
import styles from './Closure.module.css';

function useClosureContext() {
  const { principal } = useUiSession();
  const { finding_state_id: findingId = '' } = useParams();
  const organizationId = principal?.organization.organization_id ?? '';
  const scope = `${organizationId}:${
    principal?.assignments
      .map((a) => `${a.scope_level}:${a.scope_id}`)
      .sort()
      .join(',') ?? ''
  }`;
  const concession = principal?.concession_id ?? null;
  const hierarchy = useScreenQuery({
    key: screenKey({ screen: 'scr09', operation: 'GET /hierarchy', scope, concession }),
    policy: policyFor('GET /hierarchy'),
    read: ({ signal }) => closurePort.hierarchy.read({}, signal),
  });
  return {
    findingId,
    organizationId,
    scope,
    concession,
    principal,
    plants: hierarchy.data?.plants ?? [],
    permissions: principal?.effective_permissions ?? [],
  };
}
export type ClosureContext = ReturnType<typeof useClosureContext>;

/**
 * El fallo de una lectura o de una escritura. En un formulario de textos del lazo (`written`), el
 * rechazo de un texto dice su motivo real (`TextNotice`, A-126).
 */
export function Failure({
  error,
  written,
}: {
  readonly error: Error | null;
  /** Los textos que envió el formulario; sin ellos, el fallo no es de un texto. */
  readonly written?: string;
}) {
  const notice = closureNotice(error);
  if (notice !== null && written !== undefined) {
    return <TextNotice id={notice.id} notice={notice} written={written} loopText />;
  }
  if (notice !== null) return <FieldNotice id={notice.id} notice={notice} />;
  return error === null ? null : <p role="alert">{text('screen_state.unavailable')}</p>;
}

/** La vuelta: a la observación en sus pasos, o al lazo para quien la abre ahí. */
export function BackToLoop({ context }: { readonly context: ClosureContext }) {
  const steps = opensSteps(new Set(context.permissions));
  const whole = useWhole();
  // Abierta a propósito porque en el día no está: se vuelve al lazo de siempre (A-141).
  return steps && whole.whole === undefined ? (
    <ToObservation findingId={context.findingId} steps />
  ) : (
    <Link to={`/findings/${context.findingId}/loop`} state={whole}>
      {text('scr09.closure.back')}
    </Link>
  );
}

interface ClosureScreenProps {
  context: ClosureContext;
  detail: Detail;
  timeZone: string;
  records: Awaited<ReturnType<typeof readHistory>>;
  onWritten: () => void;
}

export function ClosureScreen({
  title,
  header,
  children,
}: {
  readonly title: string;
  /** Lo que va arriba, antes del historial: cómo terminó el lazo (O-18). */
  readonly header?: (props: ClosureScreenProps) => ReactNode;
  readonly children: (props: ClosureScreenProps) => ReactNode;
}) {
  const context = useClosureContext();
  const [requested, setRequested] = useState(false);
  const detail = useScreenQuery({
    key: screenKey({
      screen: 'scr09',
      operation: 'GET /loop/findings/{finding_state_id}',
      scope: context.scope,
      concession: context.concession,
      params: { finding_state_id: context.findingId },
    }),
    policy: policyFor('GET /loop/findings/{finding_state_id}'),
    enabled: requested,
    read: ({ signal }) =>
      closurePort.detail.read({ path: { finding_state_id: context.findingId } }, signal),
  });
  const data = detail.data;
  const records = useScreenQuery({
    key: screenKey({
      screen: 'scr09',
      operation: 'GET /ledger/records',
      scope: context.scope,
      concession: context.concession,
      params: {
        finding_state_id: context.findingId,
        plant_id: data?.plant_id ?? '',
        zone_id: data?.zone_id ?? '',
      },
    }),
    policy: policyFor('GET /ledger/records'),
    enabled: requested && data !== undefined,
    read: ({ signal }) =>
      data === undefined ? Promise.resolve([]) : readHistory(data, context.organizationId, signal),
  });
  const timeZone = context.plants.find((p) => p.plant_id === data?.plant_id)?.timezone;
  // Un caso del ensayo se consulta: ni evidencia, ni cierre, ni reapertura (A-152).
  const allowed = { ...context, permissions: allowedOn(context.permissions, data?.trial) };
  const load = () => {
    if (requested) {
      void detail.refresh();
      void records.refresh();
    } else setRequested(true);
  };
  return (
    <main className={styles.page}>
      <BackToLoop context={context} />
      <h1>{title}</h1>
      <p>{text('scr09.closure.audited')}</p>
      <button type="button" onClick={load} disabled={detail.isFetching || records.isFetching}>
        {text('scr09.closure.load')}
      </button>
      {requested && (
        <>
          <RefreshIndicator
            clock={closureClock()}
            fetchedAt={detail.fetchedAt}
            isFetching={detail.isFetching}
            refreshPolicy="on_demand"
            onRefresh={load}
          />
          <Failure error={detail.error} />
          {data === undefined && detail.error === null && <ScreenState state="loading" />}
          {data !== undefined && (
            <>
              <Failure error={records.error} />
              {timeZone !== undefined &&
                header?.({
                  context: allowed,
                  detail: data,
                  timeZone,
                  records: records.data ?? [],
                  onWritten: load,
                })}
              <ClosureHistory
                records={records.data ?? []}
                organizationId={context.organizationId}
                timeZone={timeZone ?? 'UTC'}
                canReadAttachments={context.permissions.includes('closure_attachments.read')}
              />
              {data.trial ? (
                <TrialNote />
              ) : timeZone === undefined ? (
                <ScreenState state="loading" />
              ) : (
                children({
                  context,
                  detail: data,
                  timeZone,
                  records: records.data ?? [],
                  onWritten: load,
                })
              )}
            </>
          )}
        </>
      )}
    </main>
  );
}
