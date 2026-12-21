/**
 * SCR-13 `process` · «Indicadores del programa» (TASK-625; A-139, entrega 3): los indicadores por
 * turno, día y mes de la organización, una planta, un área o una zona, con la disponibilidad de las
 * señales. Salieron del Mes de Métricas, que va por franja horaria (v6), y se abren desde Informes.
 * La pantalla va en la porción diferida de SCR-13: no pesa en el inicio.
 */
import { lazy, Suspense, type ReactNode } from 'react';

import { guardChunkLoad } from '@/app/chunkLoadGuard';
import { ScreenState } from '@/pages/shared/ScreenState';
import { useRealZones } from '@/pages/shared/useRealZones';
import { metricsFailure, metricsPort } from '@/ports/scr13Metrics';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';

import styles from '../scr13.module.css';

/** Con su biblioteca de gráficos, en su propia porción, como cuando estaba en el Mes. */
const IndicatorsView = lazy(() =>
  guardChunkLoad(async () => ({
    default: (await import('./IndicatorsView')).IndicatorsView,
  })),
);

export default function Page(): ReactNode {
  const { principal } = useUiSession();
  const organizationId = principal?.organization.organization_id ?? '';
  const concession = principal?.concession_id ?? null;
  // Sin las retiradas: el selector ofrece las zonas reales.
  const hierarchy = useRealZones(
    useScreenQuery({
      key: screenKey({
        screen: 'scr13',
        operation: 'GET /hierarchy',
        scope: organizationId,
        concession,
      }),
      policy: policyFor('GET /hierarchy'),
      read: ({ signal }) => metricsPort.hierarchy.read({}, signal),
    }),
  );
  let body: ReactNode;
  if (hierarchy.data !== undefined)
    body = (
      <Suspense fallback={<ScreenState state="loading" />}>
        <IndicatorsView
          plants={hierarchy.data.plants}
          organizationId={organizationId}
          concession={concession}
          permissions={principal?.effective_permissions ?? []}
          organizationTarget={hierarchy.data.organization.organization_id}
          organizationName={hierarchy.data.organization.name}
          initialZone={null}
        />
      </Suspense>
    );
  else if (hierarchy.error !== null) {
    const failure = metricsFailure(hierarchy.error);
    body = <ScreenState state={failure === 'not_computable' ? 'error' : failure} />;
  } else body = <ScreenState state="loading" />;
  return (
    <main className={styles.page}>
      <h1>{text('scr13_period.program')}</h1>
      {body}
    </main>
  );
}
