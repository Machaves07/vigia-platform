/**
 * SCR-03 `zones` · «Zonas» del coordinador SST (A-141). Mientras la entrega 7 no haga la pantalla de
 * la zona, reúne las de hoy: la zona se elige una sola vez, va en la dirección (`?z=`) y se recuerda
 * en memoria, así que al volver por el menú sigue siendo la misma.
 *
 * Sin haber elegido ninguna se abre la que mejor se veía según el inicio, no la primera por orden, que
 * puede estar sin activar; si el inicio no lo comprobó, una con nodo. Aquí solo se comprueba la zona que
 * se enseña: cada consulta de la cobertura queda en la auditoría.
 */
import { useState, type ReactNode } from 'react';
import { useSearchParams } from 'react-router';

import { ZoneOptions } from '@/components/AreaFilter/AreaFilter';
import styles from '@/pages/shared/coordinator.module.css';
import { HubLinks } from '@/pages/shared/HubLinks';
import { ScreenState } from '@/pages/shared/ScreenState';
import { scopeOf } from '@/pages/shared/sessionScope';
import { mostSeen, nextOpening, useLastSeen, useZonesNow, ZoneNow } from '@/pages/shared/ZoneNow';
import { sessionPort } from '@/ports/shared';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';

/** La última zona elegida, solo para quien la eligió; nunca en el almacenamiento del navegador. */
const remembered = { owner: '', zoneId: '' };

export default function Page(): ReactNode {
  const { principal } = useUiSession();
  const [params, setParams] = useSearchParams();
  const [opening] = useState(nextOpening);
  const scope = scopeOf(principal);
  const owner = `${principal?.user_id ?? 'none'}:${scope}`;
  const hierarchy = useScreenQuery({
    key: screenKey({
      screen: 'scr03',
      operation: 'GET /hierarchy',
      scope,
      concession: principal?.concession_id ?? null,
    }),
    policy: policyFor('GET /hierarchy'),
    read: ({ signal }) => sessionPort.hierarchy.read({}, signal),
  });
  const plants = hierarchy.data?.plants ?? [];
  const zones = plants.flatMap((plant) => plant.zones);
  const known = (id: string | null) => zones.find((zone) => zone.zone_id === id);
  const chosen =
    known(params.get('z')) ?? (remembered.owner === owner ? known(remembered.zoneId) : undefined);
  const seen = useLastSeen();
  /** La de entrada, decidida una vez: comprobarla no puede hacer que se abra otra. */
  const [first, setFirst] = useState<string | null>(null);
  if (first === null && zones.length > 0) {
    const wired = zones.filter((each) => each.node_id !== null);
    const likely = wired.length > 0 ? wired : zones;
    setFirst(
      mostSeen(
        (seen.size > 0 ? zones : likely).map((each) => each.zone_id),
        seen,
      ),
    );
  }
  const zone = chosen ?? known(first);
  const plant = plants.find((each) => each.plant_id === zone?.plant_id);
  const now = useZonesNow(zone === undefined ? [] : [zone.zone_id], opening);
  return (
    <main className={styles.page}>
      <header>
        <h1>{text('coordinator.menu.zones')}</h1>
        <p className={styles.lead}>{text('coordinator.zones.lead')}</p>
      </header>
      {hierarchy.error !== null ? (
        <ScreenState
          state="error"
          onRetry={() => {
            void hierarchy.refresh();
          }}
        />
      ) : hierarchy.data === undefined ? (
        <ScreenState state="loading" />
      ) : zone === undefined || plant === undefined ? (
        <ScreenState state="empty" message={text('coordinator.zones.none')} />
      ) : (
        <>
          <div>
            <label className={styles.zone}>
              {text('coordinator.zones.choose')}
              <select
                value={zone.zone_id}
                onChange={(event) => {
                  remembered.owner = owner;
                  remembered.zoneId = event.target.value;
                  setParams({ z: event.target.value }, { replace: true });
                }}
              >
                <ZoneOptions plants={plants} />
              </select>
            </label>
            <ZoneNow zoneId={zone.zone_id} now={now} timeZone={plant.timezone} />
          </div>
          <HubLinks
            title={zone.name}
            links={[
              {
                slot: 'SCR-13:metrics',
                to: `/metrics?z=${zone.zone_id}`,
                title_text: 'coordinator.zones.day',
              },
              {
                slot: 'SCR-03:coverage',
                to: `/zones/${zone.zone_id}/coverage`,
                title_text: 'coordinator.zones.coverage',
              },
              {
                slot: 'SCR-04:catalog',
                to: `/zones/${zone.zone_id}/catalog`,
                title_text: 'coordinator.zones.catalog',
              },
              {
                slot: 'SCR-05:gates',
                to: `/zones/${zone.zone_id}/gates`,
                title_text: 'coordinator.zones.gates',
              },
              {
                slot: 'SCR-05:policy',
                to: `/plants/${plant.plant_id}/policy`,
                title_text: 'coordinator.zones.policy',
              },
              {
                slot: 'SCR-16:zone',
                to: `/transparency/${zone.zone_id}`,
                title_text: 'coordinator.zones.transparency',
              },
            ]}
          />
        </>
      )}
    </main>
  );
}
