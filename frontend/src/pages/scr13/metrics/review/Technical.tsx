/**
 * Lo técnico y todo lo registrado de la observación (A-141, R-1): lo que la pantalla anterior enseñaba
 * y en los cuatro pasos no va a la vista. Se pide al abrirlo, porque cada lectura queda en la
 * auditoría. Las fotos no se repiten: están arriba.
 */
import { lazy, Suspense, type ReactNode } from 'react';
import { Link } from 'react-router';

import { guardChunkLoad } from '@/app/chunkLoadGuard';
import { Result } from '@/pages/scr09/classify/common';
import { useFindingHistory, type FindingDetail } from '@/pages/scr09/classify/findingReads';
import { ClassificationHistory } from '@/pages/scr09/classify/History';
import { ClosureHistory } from '@/pages/scr09/loop/closure/History';
import { useLoopRecords } from '@/pages/scr09/loop/loopReads';
import type { Origin, Stop } from '@/pages/shared/observationOrigin';
import { ScreenState } from '@/pages/shared/ScreenState';
import { text } from '@/texts';

import styles from './review.module.css';

/** Trae la comprobación del contrato de cada tramo: va en su porción. */
const Finding = lazy(() =>
  guardChunkLoad(async () => ({
    default: (await import('@/pages/scr08/detail/Finding')).Finding,
  })),
);

/** Con causa raíz que mirar o analizar: ni sin responder, ni lo que clasificó el sistema. */
const WITHOUT_CAUSE: ReadonlySet<string> = new Set(['received', 'in_review', 'controlled_risk']);

export default function Technical({
  context,
  detail,
  zone,
  timeZone,
  opening,
  away,
}: {
  readonly context: {
    readonly findingId: string;
    readonly organizationId: string;
    readonly scope: string;
    readonly concession: string | null;
    readonly permissions: readonly string[];
  };
  readonly detail: FindingDetail;
  readonly zone: string;
  readonly timeZone: string;
  readonly opening: number;
  /** Lo que viaja a sus otras páginas, para volver aquí. */
  readonly away: { readonly observation: Stop; readonly origin: Origin | null };
}): ReactNode {
  const granted = new Set(context.permissions);
  const history = useFindingHistory(context, opening);
  const records = useLoopRecords(context, detail, opening, true);
  return (
    <div className={styles.technical} data-part="technical_content">
      <p>
        <Link to={`/findings/${context.findingId}/timeline`} state={away} data-part="to_timeline">
          {text('scr08.timeline.link')} ›
        </Link>
        {granted.has('root_cause.analyze') && !WITHOUT_CAUSE.has(detail.lifecycle_state) && (
          <>
            {' · '}
            <Link
              to={`/findings/${context.findingId}/root-cause`}
              state={away}
              data-part="to_root_cause"
            >
              {text('scr13_review.technical.root_cause')} ›
            </Link>
          </>
        )}
      </p>
      <Suspense fallback={<ScreenState state="loading" />}>
        <Finding
          context={{ ...context, opening, permissions: granted }}
          detail={detail}
          zone={zone}
          timeZone={timeZone}
          folded
        />
      </Suspense>
      <section aria-label={text('scr09.classify.history')}>
        <h2>{text('scr09.classify.history')}</h2>
        <Result query={history}>
          {history.data !== undefined && (
            <ClassificationHistory
              classifications={history.data.classifications}
              reviewResolutions={history.data.review_resolutions}
              timeAggregated={history.data.time_aggregated}
              timeZone={timeZone}
            />
          )}
        </Result>
      </section>
      <Result query={{ ...records, status: records.status }}>
        <ClosureHistory
          records={records.data ?? []}
          organizationId={context.organizationId}
          timeZone={timeZone}
          canReadAttachments={granted.has('closure_attachments.read')}
        />
      </Result>
    </div>
  );
}
