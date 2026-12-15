/**
 * SCR-12 `reports` · «Informes» del coordinador SST (A-141): lo que se prepara para otros. Mientras
 * la entrega 7 no haga la reunión del mes y la auditoría, reúne las pantallas de hoy. El resumen de
 * la semana es la vista «Semana» del inicio (entrega 3): aquí queda su enlace.
 */
import type { ReactNode } from 'react';

import styles from '@/pages/shared/coordinator.module.css';
import { HubLinks } from '@/pages/shared/HubLinks';
import { text } from '@/texts';

export default function Page(): ReactNode {
  return (
    <main className={styles.page}>
      <header>
        <h1>{text('coordinator.menu.reports')}</h1>
        <p className={styles.lead}>{text('coordinator.reports.lead')}</p>
      </header>
      <HubLinks
        title={text('coordinator.reports.meeting')}
        links={[
          { slot: 'SCR-12:entry', to: '/zones/monthly', title_text: 'coordinator.reports.monthly' },
          // La semana es una vista del inicio (A-139, entrega 3): aquí queda el enlace.
          {
            slot: 'SCR-13:metrics',
            to: '/metrics?v=semana',
            title_text: 'coordinator.reports.weekly',
          },
        ]}
      />
      <HubLinks
        title={text('coordinator.reports.audit')}
        links={[
          { slot: 'SCR-14:exports', to: '/exports', title_text: 'coordinator.reports.exports' },
          {
            slot: 'SCR-03:integrity',
            to: '/integrity',
            title_text: 'coordinator.reports.integrity',
          },
        ]}
      />
    </main>
  );
}
