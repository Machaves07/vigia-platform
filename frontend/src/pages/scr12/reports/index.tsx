/**
 * SCR-12 `reports` · «Informes» del coordinador SST (A-141; R-16): lo que se prepara para otros, en
 * dos entradas. El resumen de la semana, los indicadores del programa y el paquete mensual por zona
 * ya no se ofrecen aquí; sus direcciones siguen, y el gerente conserva las suyas en su menú.
 */
import type { ReactNode } from 'react';

import { HubLinks } from '@/pages/shared/HubLinks';
import styles from '@/pages/shared/coordinator.module.css';
import { Title } from '@/pages/shared/Title';
import { text } from '@/texts';

export default function Page(): ReactNode {
  return (
    <main className={styles.page}>
      <header>
        <Title>{text('coordinator.menu.reports')}</Title>
        <p className={styles.lead}>{text('scr12_reports.lead')}</p>
      </header>
      <HubLinks
        title={text('scr12_reports.entries')}
        links={[
          { slot: 'SCR-12:month', to: '/reports/month', title_text: 'scr12_reports.month' },
          { slot: 'SCR-14:exports', to: '/exports', title_text: 'scr12_reports.audit' },
        ]}
      />
      {/* Hasta que el expediente lo diga en una línea, comprobar la integridad sigue a un paso. */}
      <HubLinks
        title={text('scr12_reports.check')}
        links={[
          { slot: 'SCR-03:integrity', to: '/integrity', title_text: 'scr12_reports.integrity' },
        ]}
      />
    </main>
  );
}
