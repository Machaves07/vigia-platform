/**
 * Lo propio de una dudosa (7E, O-99): qué la hizo dudosa, en claro; por qué no hay fotos, si no las
 * hay; y plegado, con nombres que se entienden, lo segura que estaba AngeLIA, desde cuánto la manda a
 * revisar y cómo estaba la máquina. No hay ninguna exposición: una dudosa no es algo medido.
 */
import type { ReactNode } from 'react';

import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { classifyClock, type FindingDetail } from '@/pages/scr09/classify/findingReads';
import { SignalReadings } from '@/pages/shared/SignalReadings';
import { hasText, text } from '@/texts';
import { label } from '@/texts/labels';
import { decimal, fill } from '../format';
import metrics from '../metrics.module.css';
import styles from './review.module.css';

/** Lo que pueden tardar las fotos en llegar después de la detección. */
const ARRIVING_MS = 60 * 60_000;

/** ¿Hay alguna foto que mirar? Las que llegaron sin imagen se registran, pero no se ven. */
export const hasPhotos = ({ records }: FindingDetail): boolean =>
  records.some((record) => record.photos.some((photo) => photo.has_image));

/** «No la vi con claridad.», y qué quiere decir. */
export function WhyDoubtful({
  detail,
  waiting,
}: {
  readonly detail: FindingDetail;
  /** Todavía espera la respuesta. */
  readonly waiting: boolean;
}): ReactNode {
  const key = `scr13_doubt.${detail.doubt?.review_reason ?? 'other'}`;
  return (
    <div className={styles.doubt} role="note" data-part="doubt">
      <p>
        <b>{text(hasText(key) ? key : 'scr13_doubt.other')}</b>{' '}
        {waiting && text(hasPhotos(detail) ? 'scr13_doubt.ask' : 'scr13_doubt.ask_without')}
      </p>
      <p className={metrics.muted}>{text('scr13_doubt.not_measured')}</p>
    </div>
  );
}

/** Por qué no hay fotos. */
export function NoPhotos({
  detail,
  timeZone,
  onAgain,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
  readonly onAgain: () => void;
}): ReactNode {
  const gone = detail.photos_gone ?? null;
  const received = Date.parse(detail.records[0]?.received_at ?? '');
  const [blank] = detail.records.flatMap((record) => record.photos);
  const registered = blank !== undefined;
  const reason = blank?.image_absent_reason ?? '';
  const why = registered
    ? 'without_image'
    : gone !== null
      ? gone.deleted_at === null
        ? 'due'
        : 'expired'
      : classifyClock().now() - received < ARRIVING_MS
        ? 'coming'
        : 'missing';
  return (
    <div className={styles.no_photos} data-part="no_photos" data-why={why}>
      <h3>{text('scr13_doubt.photos.title')}</h3>
      <p>
        {text(`scr13_doubt.photos.${why}`)}
        {why === 'expired' && gone?.deleted_at != null && (
          <>
            {' '}
            <TimestampWithOffset instant={gone.deleted_at} timeZone={timeZone} dateOnly />.{' '}
            {text('scr13_doubt.photos.expired_why')}
          </>
        )}
        {registered && ` ${label('image_absent_reason', reason)}.`}
      </p>
      <p className={metrics.muted}>
        {text(
          detail.records.some((record) => record.clips.length > 0)
            ? 'scr13_doubt.photos.clip'
            : 'scr13_doubt.photos.without',
        )}
      </p>
      {why === 'coming' && (
        <button type="button" className={metrics.secondary} onClick={onAgain}>
          {text('scr13_doubt.photos.again')}
        </button>
      )}
    </div>
  );
}

const percent = (value: number) => fill('scr13_doubt.percent', { value: decimal(value * 100, 0) });

export function DoubtFacts({
  detail,
  timeZone,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
}): ReactNode {
  const { doubt } = detail;
  return (
    <>
      {detail.time_aggregated && (
        <p className={metrics.muted} data-part="single">
          {text('scr13_doubt.window')}
        </p>
      )}
      <details data-part="why_doubtful">
        <summary>{text('scr13_doubt.why')}</summary>
        {doubt != null && (
          <dl className={styles.facts}>
            {(
              [
                ['confidence', doubt.max_confidence],
                ['review_threshold', doubt.review_threshold],
                ['publication_threshold', doubt.publication_threshold],
              ] as const
            ).map(([name, value]) => (
              <div key={name} data-fact={name}>
                <dt>{text(`scr13_doubt.${name}`)}</dt>
                <dd>{percent(value)}</dd>
              </div>
            ))}
          </dl>
        )}
        <h3>{text('scr13_doubt.signals')}</h3>
        <SignalReadings
          signals={detail.records.flatMap((record) => record.signals)}
          name={text('scr13_doubt.signals')}
          timeZone={timeZone}
          aggregated={detail.time_aggregated}
        />
      </details>
    </>
  );
}
