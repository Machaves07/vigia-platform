/**
 * Las dos tarjetas de la exposición en Métricas (A-154, E6), iguales en el día, en las zonas de un
 * nodo, en la Semana y en el Mes: la exposición (el tiempo en zona que suma, por estado, con el
 * riesgo controlado aparte) y su porcentaje sobre lo observable. Lo visto en marcha va debajo, como
 * dato secundario y con su nombre.
 */
import type { ReactNode } from 'react';

import {
  countedOf,
  inZoneMarks,
  inZoneValue,
  missingHint,
  ratioHint,
  ratioValue,
  SeenRunning,
  TrialPart,
  type InZone,
} from '@/pages/shared/inZone';
import { text } from '@/texts';
import { durationPerHour } from '@/texts/duration';

import { Card } from './Day';
import { fill } from './format';
import { InZoneBreakdown } from './marks';
import styles from './metrics.module.css';

export interface InZoneCardProps {
  readonly inZone: InZone | null | undefined;
  /** Zonas sumadas: con más de una, «suma de las zonas» y el porcentaje «hasta». */
  readonly zones?: number;
  /** Lo visto por la cámara con la máquina en marcha (A-139), dato secundario. */
  readonly seenMs?: number | null;
  /** Sin minutos con dato no hay nada que decir: «—». */
  readonly silent?: boolean;
}

export function InZoneCard({ inZone, zones = 1, seenMs, silent }: InZoneCardProps): ReactNode {
  const figures = countedOf(inZone);
  return (
    <Card
      id="exposure"
      title={text('common.in_zone.title')}
      value={silent === true ? '—' : inZoneValue(inZone)}
    >
      <div data-part="in_zone" data-status={inZone?.status ?? 'unavailable'}>
        {silent !== true && figures === null && (
          <p className={styles.muted} data-part="in_zone_missing">
            {missingHint(inZone)}
          </p>
        )}
        <InZoneBreakdown figures={figures} />
        {inZoneMarks(inZone, zones).map((mark) => (
          <p key={mark} className={styles.muted} data-part="in_zone_mark">
            {mark}
          </p>
        ))}
        <TrialPart ms={inZone?.trial_ms} />
        <SeenRunning ms={seenMs} className={styles.muted} />
      </div>
    </Card>
  );
}

/** El porcentaje sobre lo observable (D8); entre varias zonas, «hasta» (R-EXP-10). */
export function RatioCard({ inZone, zones = 1, silent }: InZoneCardProps): ReactNode {
  const figures = countedOf(inZone);
  const value = silent === true ? null : ratioValue(inZone, zones);
  const hint = (): string => {
    if (silent === true) return text('scr13_day.no_data');
    if (figures === null) return inZoneValue(inZone);
    if (figures.ratio === null)
      return text(zones > 1 ? 'scr13_day.card.no_joint' : 'scr13_day.card.no_ratio_single');
    const perHour =
      zones > 1
        ? ''
        : ` ${fill('scr13_day.card.per_hour', { duration: durationPerHour(figures.ratio) })}`;
    return `${ratioHint(zones)}.${perHour}`;
  };
  return (
    <Card id="ratio" title={text('scr13_day.card.ratio')} value={value ?? '—'}>
      <p className={styles.muted} data-part="ratio_hint">
        {hint()}
      </p>
    </Card>
  );
}
