/**
 * SCR-08 `solutions` · «Soluciones en curso» de una zona (A-143, entrega 7): los riesgos confirmados
 * que esperan la solución definitiva, primero lo vencido, con qué protege a las personas mientras
 * tanto. El orden y lo que está vencido los da el servidor. Un control temporal no cierra el caso ni
 * lo saca de los vencidos, y aquí nunca se dice que la zona esté segura.
 */
import { formatInTimeZone } from 'date-fns-tz';
import type { ReactNode } from 'react';
import { Link, useParams } from 'react-router';

import { fill } from '@/pages/scr13/metrics/format';
import coordinator from '@/pages/shared/coordinator.module.css';
import { ScreenState } from '@/pages/shared/ScreenState';
import { scopeOf } from '@/pages/shared/sessionScope';
import { validTimeZone } from '@/pages/shared/timeZone';
import { Title } from '@/pages/shared/Title';
import { useSolutions } from '@/pages/shared/useSolutions';
import zone from '@/pages/shared/zone.module.css';
import { findingsClock } from '@/ports/scr08Findings';
import { sessionPort } from '@/ports/shared';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import { SolutionItem } from './SolutionItem';
import styles from './solutions.module.css';

export default function Page(): ReactNode {
  const { zone_id: zoneId = '' } = useParams();
  const { principal } = useUiSession();
  const hierarchy = useScreenQuery({
    key: screenKey({
      screen: 'scr08',
      operation: 'GET /hierarchy',
      scope: scopeOf(principal),
      concession: principal?.concession_id ?? null,
    }),
    policy: policyFor('GET /hierarchy'),
    read: ({ signal }) => sessionPort.hierarchy.read({}, signal),
  });
  const solutions = useSolutions(zoneId);
  const plant = hierarchy.data?.plants.find((each) =>
    each.zones.some((own) => own.zone_id === zoneId),
  );
  const place = plant?.zones.find((own) => own.zone_id === zoneId);
  const timeZone = plant !== undefined && validTimeZone(plant.timezone) ? plant.timezone : 'UTC';
  const today = formatInTimeZone(findingsClock().now(), timeZone, 'yyyy-MM-dd');
  const items = solutions.data?.items ?? [];
  const failed = hierarchy.error ?? solutions.error;
  return (
    <main className={coordinator.page}>
      <header>
        <Link to={`/zones?z=${zoneId}`} className={zone.back}>
          ‹ {text('coordinator.menu.zones')}
        </Link>
        <Title>{text('scr08_solutions.title')}</Title>
        <p className={coordinator.lead}>
          {place !== undefined && `${place.name}. `}
          {text('scr08_solutions.lead')}
        </p>
      </header>
      {failed !== null ? (
        <ScreenState
          state="error"
          onRetry={() => {
            void hierarchy.refresh();
            void solutions.refresh();
          }}
        />
      ) : hierarchy.data === undefined || (place !== undefined && solutions.data === undefined) ? (
        <ScreenState state="loading" />
      ) : place === undefined ? (
        <ScreenState state="not_available_in_scope" />
      ) : items.length === 0 ? (
        <section className={zone.card} data-part="none">
          <p className={zone.big}>{text('scr08_solutions.none')}</p>
          <p>{text('scr08_solutions.none_hint')}</p>
        </section>
      ) : (
        <>
          <ul className={styles.list} data-part="solutions">
            {items.map((item) => (
              <SolutionItem
                key={item.finding_state_id}
                item={item}
                zoneId={zoneId}
                timeZone={timeZone}
                today={today}
                canAct={principal?.effective_permissions.includes('actions.manage') ?? false}
              />
            ))}
          </ul>
          {solutions.data?.truncated === true && (
            <p className={coordinator.note} data-part="truncated">
              {fill('scr08_solutions.truncated', { count: items.length })}{' '}
              <Link to={`/pending?z=${zoneId}`}>{text('scr08_solutions.truncated_rest')}</Link>
            </p>
          )}
        </>
      )}
    </main>
  );
}
