/**
 * «Señales minuto a minuto» en el Día (A-139): los gráficos y la tabla de cada señal, variable y
 * condición. Un día pesa unos megabytes y trae su biblioteca de gráficos: nada se pide hasta abrirlo.
 */
import { lazy, Suspense, useState, type ReactNode } from 'react';

import { guardChunkLoad } from '@/app/chunkLoadGuard';
import { ScreenState } from '@/pages/shared/ScreenState';
import { text } from '@/texts';
import styles from './metrics.module.css';
import type { ZoneDay } from './phrases';

const MinuteView = lazy(() =>
  guardChunkLoad(async () => ({
    default: (await import('../process/MinuteView')).MinuteView,
  })),
);

export interface MinutesProps {
  readonly entry: ZoneDay;
  readonly organizationId: string;
  readonly concession: string | null;
  readonly permissions: readonly string[];
}

export function Minutes({ entry, ...session }: MinutesProps): ReactNode {
  const { zone, day, name } = entry;
  const [opened, setOpened] = useState(false);
  const descriptions = new Map(
    zone.signals.flatMap((signal) =>
      signal.description_es === null ? [] : [[signal.signal_code, signal.description_es] as const],
    ),
  );
  return (
    <details
      className={`${styles.card ?? ''} ${styles.minutes ?? ''}`}
      data-part="minutes"
      onToggle={(event) => {
        if (event.currentTarget.open) setOpened(true);
      }}
    >
      <summary>
        <h2>{text('scr13_day.minutes.title')}</h2>
      </summary>
      <p className={styles.muted}>{text('scr13_day.minutes.hint')}</p>
      {opened && (
        <Suspense fallback={<ScreenState state="loading" />}>
          <MinuteView
            {...session}
            zoneId={zone.zone_id}
            zoneName={name}
            day={day.day}
            timeZone={zone.timezone}
            windowMinutes={zone.single_occupancy ? zone.aggregation_minutes : null}
            descriptions={descriptions}
          />
        </Suspense>
      )}
    </details>
  );
}
