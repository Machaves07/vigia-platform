/**
 * SCR-08, grupo `timeline`: la ficha de vida del hallazgo (TASK-585; O-11 y O-12; BR-APP-54 y
 * 77).
 *
 * Una sola lectura auditada (`GET /loop/findings/{finding_state_id}/timeline`), una vez por
 * apertura y nunca por refresco; la jerarquía da la zona horaria de la planta y el nombre de la
 * zona. Errores: fuera de alcance o inexistente, la pantalla uniforme «no disponible en su
 * alcance» (BR-APP-77); sin compuerta legible, la sección degradada del detalle con «reintentar»;
 * lo transitorio, el aviso de UI-19 con su cuenta regresiva y «Repetir».
 *
 * Junto al título, el chip del estado del hallazgo (TASK-623): un «Riesgo controlado» se dice con
 * su etiqueta, nunca como «Descartado». La ficha no trae plazo: el chip dice solo el estado.
 *
 * Quien llega desde la observación en sus pasos (A-141) vuelve a ella, tal como estaba.
 */
import { useState } from 'react';
import { Link, useLocation, useParams } from 'react-router';
import { NoticeStack } from '@/components/NoticeStack/NoticeStack';
import { StatusChip } from '@/components/StatusChip/StatusChip';
import styles from '@/pages/shared/findingLayout.module.css';
import { opensSteps } from '@/pages/shared/observationDoor';
import { readObservation } from '@/pages/shared/observationOrigin';
import { findingTitle } from '@/pages/shared/findingTitle';
import { ScreenState } from '@/pages/shared/ScreenState';
import { ToObservation } from '@/pages/shared/ToObservation';
import { TrialMark } from '@/pages/shared/Trial';
import { detailClock, detailFailure, detailPort, type Plant } from '@/ports/scr08Detail';
import { timelineNotice, timelinePort } from '@/ports/scr08Timeline';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import {
  Audit,
  LifeSteps,
  Pair,
  readExposure,
  Result,
  SinceSigned,
  sheetTitle,
  stepsLink,
} from './LifeSheet';
import sheet from './timeline.module.css';
import { TimelineView } from './TimelineView';

const TIMELINE = 'GET /loop/findings/{finding_state_id}/timeline';

/** Número de apertura: cada montaje de la ficha es una apertura con su propia lectura. */
let openings = 0;

function Failure({ error, onRetry }: { readonly error: Error; readonly onRetry: () => void }) {
  const [dismissed, setDismissed] = useState(false);
  const failure = detailFailure(error);
  if (failure === 'not_available_in_scope') return <ScreenState state="not_available_in_scope" />;
  if (failure === 'gate_state_unavailable') {
    return (
      <div role="alert" data-part={failure}>
        <p>{text('scr08.detail.gate_unavailable')}</p>
        <button type="button" onClick={onRetry}>
          {text('scr08.detail.retry')}
        </button>
      </div>
    );
  }
  return (
    <NoticeStack
      notices={dismissed ? [] : [timelineNotice(error)]}
      clock={detailClock()}
      onDismiss={() => {
        setDismissed(true);
      }}
      onRetry={() => {
        setDismissed(false);
        onRetry();
      }}
    />
  );
}

export default function Page() {
  const { principal } = useUiSession();
  const { finding_state_id: findingId = '' } = useParams();
  const location = useLocation();
  const observation = readObservation(location.state);
  // Quien la responde la ve en sus cuatro pasos: una sola vuelta, y a esa (A-141).
  const steps = opensSteps(new Set(principal?.effective_permissions ?? []));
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
  const timeline = useScreenQuery({
    key: screenKey({
      screen: 'scr08',
      operation: TIMELINE,
      scope,
      concession,
      params: { finding_state_id: findingId, opening },
    }),
    policy: policyFor(TIMELINE),
    // Abrir la ficha es la acción explícita que la pide, una vez por apertura (BR-APP-54).
    enabled: true,
    read: ({ signal }) =>
      timelinePort.timeline.read({ path: { finding_state_id: findingId } }, signal),
  });
  const plants: readonly Plant[] = hierarchy.data?.plants ?? [];
  const data = timeline.data;
  const plant = plants.find((candidate) => candidate.plant_id === data?.plant_id);
  const zone = plant?.zones.find((candidate) => candidate.zone_id === data?.zone_id) ?? null;
  const timeZone = plant?.timezone ?? 'UTC';
  const granted = new Set(principal?.effective_permissions ?? []);
  // Lo visto con la máquina en marcha lo dan las listas, sin auditoría de consulta (BR-LAZ-09). No es
  // la exposición: esa es el tiempo en zona, que da la foto del episodio (A-153, A-154).
  const exposure = useScreenQuery({
    key: screenKey({
      screen: 'scr08',
      operation: 'GET /loop/findings',
      scope,
      concession,
      params: { exposure_of: findingId, occurred_at: data?.occurred_at ?? '' },
    }),
    policy: policyFor('GET /loop/findings'),
    enabled: data?.occurred_at != null && !data.time_aggregated,
    read: ({ signal }) => (data === undefined ? Promise.resolve(null) : readExposure(data, signal)),
  });
  return (
    <main className={styles.page}>
      <nav aria-label={text('scr08.timeline.navigation')}>
        <ToObservation findingId={findingId} steps={steps} />
        {(steps || observation !== null) && ' · '}
        {!steps && (
          <>
            <Link to={`/findings/${findingId}`} data-part="detail_link">
              {text('scr08.timeline.back')}
            </Link>
            {' · '}
          </>
        )}
        <Link to="/findings">{text('scr08.timeline.inbox')}</Link>
      </nav>
      <header className={styles.header}>
        <div className={styles.heading}>
          <h1>
            {(data === undefined ? null : sheetTitle(data, zone?.name ?? null, timeZone)) ??
              text('scr08.timeline.title')}
          </h1>
          {data !== undefined && (
            <>
              <p data-part="finding_title">{findingTitle(data.family, zone?.name ?? null)}</p>
              <StatusChip state={data.lifecycle_state} />
              {data.trial && <TrialMark />}
            </>
          )}
        </div>
        {data !== undefined && (
          <button
            type="button"
            className={`${sheet.go ?? ''} ${sheet.noPrint ?? ''}`}
            data-part="print"
            onClick={() => {
              window.print();
            }}
          >
            {text('scr08_life.print')}
          </button>
        )}
      </header>
      <p>{text('scr08.timeline.audited')}</p>
      {timeline.error !== null ? (
        <Failure
          error={timeline.error}
          onRetry={() => {
            void timeline.refresh();
          }}
        />
      ) : data === undefined ? (
        <ScreenState state="loading" />
      ) : (
        <div className={sheet.sheet}>
          <LifeSteps timeline={data} />
          <Result timeline={data} />
          <Pair
            timeline={data}
            timeZone={timeZone}
            canViewPhoto={granted.has('evidence.read')}
            canReadAttachments={granted.has('closure_attachments.read')}
            exposureMs={exposure.data ?? null}
            clock={detailClock()}
          />
          <SinceSigned
            timeline={data}
            scope={scope}
            concession={concession}
            now={detailClock().now()}
            reopen={
              steps &&
              !data.trial &&
              granted.has('actions.manage') &&
              data.lifecycle_state === 'closed'
                ? stepsLink(data, timeZone)
                : null
            }
          />
          <TimelineView
            timeline={data}
            timeZone={timeZone}
            canViewPhoto={granted.has('evidence.read')}
            canReadAttachments={granted.has('closure_attachments.read')}
            clock={detailClock()}
          />
          <Audit timeline={data} findingId={findingId} />
        </div>
      )}
    </main>
  );
}
