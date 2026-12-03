/**
 * SCR-13 `process` (TASK-625; V3.3, V3.10; BR-LAZ-06, 122; UI-19, UI-25): el minuto a minuto de
 * una zona y los indicadores por turno, día y mes sobre la API de TASK-630. Sin nombres de
 * personas ni de cuadrillas: los turnos son franjas horarias. La pantalla no guarda nada propio.
 */
import { ScreenState } from '@/pages/shared/ScreenState';
import { processFailure, processPort } from '@/ports/scr13Process';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import { IndicatorsView } from './IndicatorsView';
import { MinuteView } from './MinuteView';
import styles from './process.module.css';

function Process() {
  const { principal } = useUiSession();
  const organizationId = principal?.organization.organization_id ?? '';
  const concession = principal?.concession_id ?? null;
  const permissions = principal?.effective_permissions ?? [];
  const hierarchy = useScreenQuery({
    key: screenKey({
      screen: 'scr13',
      operation: 'GET /hierarchy',
      scope: organizationId,
      concession,
    }),
    policy: policyFor('GET /hierarchy'),
    read: ({ signal }) => processPort.hierarchy.read({}, signal),
  });
  let body;
  if (hierarchy.status === 'pending') body = <ScreenState state="loading" />;
  else if (hierarchy.error !== null) body = <ScreenState state={processFailure(hierarchy.error)} />;
  else if (hierarchy.data !== undefined) {
    const scope = {
      plants: hierarchy.data.plants,
      organizationId,
      concession,
      permissions,
    };
    body = (
      <>
        <MinuteView {...scope} />
        <IndicatorsView
          {...scope}
          organizationTarget={hierarchy.data.organization.organization_id}
          organizationName={hierarchy.data.organization.name}
        />
      </>
    );
  }
  return (
    <main className={styles.page}>
      <h1>{text('scr13_process.title')}</h1>
      <p>{text('scr13_process.intro')}</p>
      <p>{text('scr13_process.names_note')}</p>
      {body}
    </main>
  );
}

export default function Page() {
  const { principal } = useUiSession();
  return (
    <Process
      key={`${principal?.organization.organization_id ?? ''}:${principal?.concession_id ?? ''}`}
    />
  );
}
