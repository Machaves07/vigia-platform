/**
 * Lo que se sabe de un hallazgo, con sus lecturas auditadas: los registros de sus tramos y la
 * observabilidad de ahora. Lo pintan el detalle (SCR-08) y, plegado, los cuatro pasos (A-141).
 */
import {
  detailClock,
  detailPort,
  readFindingRecords,
  type FindingDetail,
} from '@/ports/scr08Detail';
import { policyFor, screenKey, useScreenQuery, type ReadOperation } from '@/state/query';
import { DetailView, SystemClassification, type NowState, type RecordsState } from './DetailView';

const RECORD = 'GET /ledger/records/{record_id}';
const COVERAGE = 'GET /zones/{zone_id}/coverage/at';

interface AuditedContext {
  readonly findingId: string;
  readonly opening: number;
  readonly scope: string;
  readonly concession: string | null;
}

export function useAudited<T>(
  context: AuditedContext,
  operation: ReadOperation,
  params: NonNullable<Parameters<typeof screenKey>[0]['params']>,
  enabled: boolean,
  read: (signal: AbortSignal) => Promise<T>,
) {
  return useScreenQuery({
    key: screenKey({
      screen: 'scr08',
      operation,
      scope: context.scope,
      concession: context.concession,
      params: { ...params, finding_state_id: context.findingId, opening: context.opening },
    }),
    policy: policyFor(operation),
    enabled,
    read: ({ signal }) => read(signal),
  });
}

export function Finding({
  context,
  detail,
  zone,
  timeZone,
  rootCauseHref = null,
  timelineHref = null,
  folded = false,
}: {
  readonly context: AuditedContext & { readonly permissions: ReadonlySet<string> };
  readonly detail: FindingDetail;
  readonly zone: string | null;
  readonly timeZone: string;
  readonly rootCauseHref?: string | null;
  readonly timelineHref?: string | null;
  /** Dentro de los cuatro pasos: las fotos ya están a la vista, y quién la clasificó va aquí. */
  readonly folded?: boolean;
}) {
  const clock = detailClock();
  const withCoverage = context.permissions.has('coverage.read');
  const recordIds = detail.records.map((record) => record.record_id);
  const records = useAudited(context, RECORD, { records: recordIds }, true, (signal) =>
    readFindingRecords(detail.records, signal),
  );
  const coverage = useAudited(
    context,
    COVERAGE,
    { zone_id: detail.zone_id },
    withCoverage,
    // El instante se toma en cada lectura: «Actualizar» pide la cobertura de ahora (P10).
    (signal) =>
      detailPort.coverageNow.read(
        {
          path: { zone_id: detail.zone_id },
          query: { instant: new Date(clock.now()).toISOString() },
        },
        signal,
      ),
  );
  const now: NowState = !withCoverage
    ? { kind: 'hidden' }
    : coverage.data !== undefined
      ? { kind: 'ready', coverage: coverage.data }
      : coverage.error !== null
        ? { kind: 'unavailable' }
        : { kind: 'loading' };
  const recordState: RecordsState =
    records.data !== undefined
      ? { kind: 'ready', records: records.data }
      : records.error !== null
        ? { kind: 'unavailable' }
        : { kind: 'loading' };
  const { applied_treatment: applied = null } = detail;
  return (
    <>
      <DetailView
        detail={detail}
        zone={zone}
        timeZone={timeZone}
        now={now}
        records={recordState}
        clock={clock}
        canViewClips={context.permissions.has('evidence.read')}
        rootCauseHref={rootCauseHref}
        timelineHref={timelineHref}
        photos={!folded}
      />
      {folded && applied !== null && (
        <SystemClassification
          applied={applied}
          timeZone={timeZone}
          timeAggregated={detail.time_aggregated}
        />
      )}
    </>
  );
}
