/**
 * SCR-08, grupo `detail` (IF-08 pasos 1 y 2; SUP-U05-02 y 04; RV-12; BR-APP-36, 40, 54, 58 y 64).
 *
 * El detalle es una lectura auditada: abrirlo es la acción explícita que lo pide, una vez por
 * apertura (cada apertura tiene su propia clave de caché) y nunca por refresco. El historial de
 * clasificaciones se pide con él y se muestra completo, porque reclasificar no borra (P4). El
 * `Finding` de cada tramo sale del expediente y se valida con Ajv antes de pintarse.
 *
 * Recorrido guiado (VIG-359): con el detalle cargado, el acceso que admite su estado, y la
 * resolución de la cola en el historial. Sistema visual v1 (VIG-365, S3-13): título humano
 * («<familia> en <zona>»), chip de estado, paso a paso del ciclo y, en la columna derecha, el panel
 * «Siguiente paso» con una sola acción principal. Una sola actualización, en la cabecera.
 *
 * Degradación declarada: `503 loop_gate_state_unavailable` (fallo cerrado de U-04, el cuerpo no
 * trae el hallazgo) y `loop_standard_text_unavailable` degradan su sección con «reintentar», sin
 * abrir el circuito `platform`; el historial, el estado «ahora» y los demás datos siguen.
 */
import { lazy, Suspense, useState } from 'react';
import { Link, useLocation, useParams } from 'react-router';
import { guardChunkLoad } from '@/app/chunkLoadGuard';
import type { RouteGroup } from '@/app/descriptor';
import { canEnterGroup } from '@/app/navigation';
import { StatusChip } from '@/components/StatusChip/StatusChip';
import { descriptor as scr09 } from '@/pages/scr09/descriptor';
import { descriptor as scr11 } from '@/pages/scr11/descriptor';
import { currentAssignee } from '@/pages/shared/actionState';
import { findingAccess } from '@/pages/shared/FindingActions';
import styles from '@/pages/shared/findingLayout.module.css';
import { findingTitle } from '@/pages/shared/findingTitle';
import { LifecycleSteps } from '@/pages/shared/LifecycleSteps';
import { NextStepPanel } from '@/pages/shared/NextStepPanel';
import { asksForWhole, opensSteps } from '@/pages/shared/observationDoor';
import { PageRefresh } from '@/pages/shared/PageRefresh';
import { ScreenState } from '@/pages/shared/ScreenState';
import { TrialMark, TrialNote } from '@/pages/shared/Trial';
import { detailClock, detailFailure, detailPort, type Plant } from '@/ports/scr08Detail';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';
import { useWhole } from '@/pages/shared/useWhole';
import { text } from '@/texts';
import { History } from './DetailView';
import { Finding, useAudited } from './Finding';

const InSteps = lazy(() =>
  guardChunkLoad(async () => ({
    default: (await import('@/pages/scr09/classify/InSteps')).InSteps,
  })),
);

/** El grupo del lazo de SCR-09: el enlace aparece solo si la sesión lo puede abrir. */
const LOOP_GROUP: RouteGroup | undefined = scr09.route_groups.find((group) => group.id === 'loop');

/** El grupo de SCR-11: el enlace a la causa raíz aparece solo si la sesión lo puede abrir. */
const ROOT_CAUSE_GROUP: RouteGroup | undefined = scr11.route_groups.find(
  (group) => group.id === 'root_cause',
);

const DETAIL = 'GET /loop/findings/{finding_state_id}';
const HISTORY = 'GET /loop/findings/{finding_state_id}/classifications';

/** Número de apertura: cada montaje del detalle es una apertura con su propia lectura. */
let openings = 0;

function useDetailContext() {
  const { principal } = useUiSession();
  const { finding_state_id: findingId = '' } = useParams();
  const [opening] = useState(() => (openings += 1));
  const scope = `${principal?.organization.organization_id ?? 'none'}:${
    principal?.assignments
      .map((a) => `${a.scope_level}:${a.scope_id}`)
      .sort()
      .join(',') ?? ''
  }`;
  const concession = principal?.concession_id ?? null;
  const hierarchy = useScreenQuery({
    key: screenKey({ screen: 'scr08', operation: 'GET /hierarchy', scope, concession }),
    policy: policyFor('GET /hierarchy'),
    read: ({ signal }) => detailPort.hierarchy.read({}, signal),
  });
  const plants: readonly Plant[] = hierarchy.data?.plants ?? [];
  return {
    findingId,
    opening,
    scope,
    concession,
    plants,
    permissions: new Set(principal?.effective_permissions ?? []),
  };
}

type DetailContext = ReturnType<typeof useDetailContext>;

function timeZoneOf(context: DetailContext, plantId: string | undefined): string {
  return context.plants.find((plant) => plant.plant_id === plantId)?.timezone ?? 'UTC';
}

function zoneOf(context: DetailContext, zoneId: string | undefined): string | null {
  for (const plant of context.plants)
    for (const zone of plant.zones) if (zone.zone_id === zoneId) return zone.name;
  return null;
}

function Failure({ error, onRetry }: { readonly error: Error; readonly onRetry: () => void }) {
  const failure = detailFailure(error);
  if (failure === 'gate_state_unavailable' || failure === 'standard_text_unavailable') {
    return (
      <div role="alert" data-part={failure}>
        <p>
          {text(
            failure === 'gate_state_unavailable'
              ? 'scr08.detail.gate_unavailable'
              : 'scr08.detail.standard_unavailable',
          )}
        </p>
        <button type="button" onClick={onRetry}>
          {text('scr08.detail.retry')}
        </button>
      </div>
    );
  }
  if (failure === 'error') return <ScreenState state="error" onRetry={onRetry} />;
  return <ScreenState state={failure} />;
}

function Anterior() {
  const context = useDetailContext();
  const whole = useWhole();
  const path = { finding_state_id: context.findingId };
  const detail = useAudited(context, DETAIL, {}, true, (signal) =>
    detailPort.detail.read({ path }, signal),
  );
  const history = useAudited(context, HISTORY, {}, true, (signal) =>
    detailPort.history.read({ path }, signal),
  );
  const timeZone = timeZoneOf(context, detail.data?.plant_id);
  const data = detail.data;
  return (
    <main className={styles.page}>
      <nav aria-label={text('scr08.detail.navigation')}>
        <Link to="/findings">{text('scr08.detail.back')}</Link>
        {' · '}
        <Link to="/findings/labels">{text('scr08.detail.labels_link')}</Link>
        {/* El lazo, para consultarlo en cualquier estado que lo tenga (además del paso). */}
        {data !== undefined &&
          findingAccess(data.lifecycle_state).includes('loop') &&
          LOOP_GROUP !== undefined &&
          canEnterGroup(LOOP_GROUP, context.permissions) && (
            <>
              {' · '}
              <Link to={`/findings/${context.findingId}/loop`} state={whole} data-part="loop_link">
                {text('finding_journey.loop')}
              </Link>
            </>
          )}
      </nav>
      <header className={styles.header}>
        <div className={styles.heading}>
          {/* Nombre humano (VIG-365, S3-13): «<familia> en <zona>», con el chip de su estado. */}
          <h1>
            {data === undefined
              ? text('scr08.detail.title')
              : findingTitle(data.family, zoneOf(context, data.zone_id))}
          </h1>
          {data !== undefined && (
            <StatusChip
              state={data.lifecycle_state}
              overdueDays={data.overdue_days}
              dueAt={data.due_at}
              now={detailClock().now()}
            />
          )}
          {data?.trial === true && <TrialMark />}
        </div>
        <PageRefresh
          screen="scr08"
          reads={[
            { fetchedAt: detail.fetchedAt, operation: DETAIL },
            { fetchedAt: history.fetchedAt, operation: HISTORY },
          ]}
        />
      </header>
      <p>{text('scr08.detail.audited')}</p>
      {data !== undefined && <LifecycleSteps state={data.lifecycle_state} />}
      <div className={styles.columns}>
        <div className={styles.main}>
          <section aria-label={text('scr08.detail.title')} data-section="finding">
            {detail.error !== null ? (
              <Failure
                error={detail.error}
                onRetry={() => {
                  void detail.refresh();
                }}
              />
            ) : data === undefined ? (
              <ScreenState state="loading" />
            ) : (
              <Finding
                context={context}
                detail={data}
                zone={zoneOf(context, data.zone_id)}
                timeZone={timeZone}
                rootCauseHref={
                  ROOT_CAUSE_GROUP !== undefined &&
                  canEnterGroup(ROOT_CAUSE_GROUP, context.permissions)
                    ? `/findings/${context.findingId}/root-cause`
                    : null
                }
                // La ficha de vida pide solo `findings.read`, que el detalle ya exige (TASK-585).
                timelineHref={`/findings/${context.findingId}/timeline`}
              />
            )}
          </section>
          {history.error !== null ? (
            <section aria-label={text('scr08.detail.history')}>
              <h2>{text('scr08.detail.history')}</h2>
              <Failure
                error={history.error}
                onRetry={() => {
                  void history.refresh();
                }}
              />
            </section>
          ) : history.data === undefined ? (
            <ScreenState state="loading" />
          ) : (
            <History
              classifications={history.data.classifications}
              reviewResolutions={history.data.review_resolutions}
              timeAggregated={history.data.time_aggregated}
              timeZone={timeZone}
              applied={data?.applied_treatment ?? null}
            />
          )}
        </div>
        {data !== undefined && (
          <aside className={styles.aside}>
            {data.trial ? (
              <TrialNote />
            ) : (
              <NextStepPanel
                findingId={context.findingId}
                state={data.lifecycle_state}
                permissions={context.permissions}
                dueAt={data.due_at}
                assignee={currentAssignee(data.actions)}
                detectionId={data.subject_kind === 'detection' ? data.subject_id : null}
                timeZone={timeZone}
              />
            )}
          </aside>
        )}
      </div>
    </main>
  );
}

/**
 * Quien responde observaciones la ve en sus cuatro pasos (A-141). La puerta es de SCR-09 y solo la carga
 * quien pasa por ella.
 */
export default function Page() {
  const { principal } = useUiSession();
  const location = useLocation();
  return !opensSteps(new Set(principal?.effective_permissions ?? [])) ||
    asksForWhole(location.state) ? (
    <Anterior />
  ) : (
    <Suspense
      fallback={
        <main>
          <ScreenState state="loading" />
        </main>
      }
    >
      <InSteps>
        <Anterior />
      </InSteps>
    </Suspense>
  );
}
