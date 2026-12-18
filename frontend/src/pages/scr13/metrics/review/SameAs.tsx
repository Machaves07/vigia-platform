/**
 * «Es lo mismo» (A-141): si hace poco hubo otra en la misma zona y quedó **confirmada**, ofrece su
 * respuesta; una falsa alarma o una autorizada no se copian sin mirar (recorrido del dueño, R-1). Ponerla es un borrador que se ve y se cambia; nunca se aplica ni se registra sola.
 *
 * El día solo dice cómo quedó. Su porqué y su frase se piden **al pulsar** (una lectura auditada),
 * salvo que se respondiera en esta misma sesión.
 */
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { readFinding } from '@/pages/scr09/classify/findingReads';
import type { ZoneHelps } from '@/pages/shared/helps';
import { text } from '@/texts';
import { counted, fill } from '../format';
import { stateName } from '../marks';
import metrics from '../metrics.module.css';
import type { ZoneDay } from '../phrases';
import type { AnswerDraft } from '../work';
import { sameAnswer } from './AnswerStep';
import { answeredBefore } from './queue';
import styles from './review.module.css';

export function SameAs({
  entry,
  id,
  said,
  helps,
  photos,
  onUse,
}: {
  readonly entry: ZoneDay;
  readonly id: string;
  readonly said: ReadonlyMap<string, AnswerDraft>;
  readonly helps: ZoneHelps;
  /** Sin fotos no se le pide que las mire. */
  readonly photos: boolean;
  readonly onUse: (draft: AnswerDraft) => void;
}): ReactNode {
  const [asking, setAsking] = useState(false);
  const [failed, setFailed] = useState(false);
  const reading = useRef<AbortController>(undefined);
  useEffect(
    () => () => {
      reading.current?.abort();
    },
    [],
  );
  const other = answeredBefore(entry, id);
  // Copiar una falsa alarma sin mirar la foto puede descartar a una persona de verdad (R-1).
  if (other?.observation.state !== 'confirmed') return null;
  const known = said.get(other.id);
  const here = entry.day.observations.find((each) => each.finding_state_id === id);
  const minutes = Math.round(
    (Date.parse(here?.started_at ?? '') - Date.parse(other.observation.started_at)) / 60_000,
  );
  const use = () => {
    if (known !== undefined) {
      onUse(sameAnswer(known, helps));
      return;
    }
    const controller = new AbortController();
    reading.current = controller;
    setAsking(true);
    setFailed(false);
    readFinding(other.id, controller.signal).then(
      (detail) => {
        if (controller.signal.aborted) return;
        setAsking(false);
        const last = detail.classifications.at(-1);
        if (last === undefined) setFailed(true);
        else
          onUse(
            sameAnswer(
              { outcome: last.outcome, category: last.reason_category, reason: last.reason_text },
              helps,
            ),
          );
      },
      () => {
        if (controller.signal.aborted) return;
        setAsking(false);
        setFailed(true);
      },
    );
  };
  return (
    <div className={styles.offer} data-part="same_as">
      <p>
        <b>
          {/* En una zona unipersonal el servidor no da el minuto (BR-LAZ-06). */}
          {entry.zone.single_occupancy || minutes < 1
            ? text('scr13_steps.same.recent')
            : counted('scr13_steps.same.before', minutes)}
        </b>{' '}
        {fill('scr13_steps.same.state', { state: stateName(other.observation.state) })}
        {known !== undefined && ` ${known.reason}`}
        {photos && <span data-part="same_look"> {text('scr13_steps.same.look')}</span>}
        {failed && (
          <span role="alert" data-part="same_failed">
            {' '}
            {text('scr13_steps.same.failed')}
          </span>
        )}
      </p>
      <button
        type="button"
        className={metrics.secondary}
        data-part="same"
        disabled={asking}
        onClick={use}
      >
        {text(asking ? 'scr13_steps.same.asking' : 'scr13_steps.same.use')}
      </button>
    </div>
  );
}
