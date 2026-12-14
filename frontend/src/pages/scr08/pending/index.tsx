/**
 * SCR-08 `pending` · «Pendientes» del coordinador SST (A-141). Mientras la entrega 6 no junte todo en
 * una lista, reúne las pantallas de lo que espera algo: lo que toca, contado, y sus tres listas.
 */
import type { ReactNode } from 'react';

import styles from '@/pages/shared/coordinator.module.css';
import { HubLinks } from '@/pages/shared/HubLinks';
import { PendingTasks, StartLink } from '@/pages/shared/PendingTasks';
import { startOf } from '@/pages/shared/pendingWork';
import { usePendingWork } from '@/pages/shared/usePendingWork';
import { text } from '@/texts';

import { useFindingsContext } from '../shared';

export default function Page(): ReactNode {
  const context = useFindingsContext();
  const pending = usePendingWork();
  const { work } = pending;
  const start =
    work === undefined || context.hierarchy.data === undefined
      ? null
      : startOf(
          work,
          new Set(context.permissions),
          (id) => context.plants.find((plant) => plant.plant_id === id)?.timezone ?? 'UTC',
        );
  return (
    <main className={styles.page}>
      <header className={styles.head}>
        <div>
          <h1>{text('coordinator.menu.pending')}</h1>
          <p className={styles.lead}>{text('coordinator.pending.lead')}</p>
        </div>
        {start !== null && (
          // Al terminar se vuelve aquí, no al día de su zona.
          <StartLink
            start={
              start.to.startsWith('/metrics')
                ? { ...start, state: { origin: { from: 'pending' } } }
                : start
            }
          />
        )}
      </header>
      <PendingTasks pending={pending} />
      <HubLinks
        title={text('coordinator.pending.lists')}
        links={[
          { slot: 'SCR-08:inbox', to: '/findings', title_text: 'coordinator.pending.all' },
          { slot: 'SCR-08:loops', to: '/findings/loops', title_text: 'coordinator.pending.loops' },
          { slot: 'SCR-10:queue', to: '/review-queue', title_text: 'coordinator.pending.queue' },
        ]}
      />
    </main>
  );
}
