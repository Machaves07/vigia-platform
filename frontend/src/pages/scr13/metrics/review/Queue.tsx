/** Dónde está la persona en las observaciones del día: volver, pasar a otra y cuántas faltan. */
import { useEffect, useRef, type ReactNode } from 'react';

import { text } from '@/texts';
import { counted, fill } from '../format';
import { StateIcon, stateName } from '../marks';
import metrics from '../metrics.module.css';
import type { ZoneDay } from '../phrases';
import { itemsOf, pendingOf, timeOf } from './queue';
import styles from './review.module.css';

export function Queue({
  entry,
  id,
  onMove,
  onClose,
}: {
  readonly entry: ZoneDay;
  readonly id: string;
  readonly onMove: (id: string) => void;
  readonly onClose: () => void;
}): ReactNode {
  const items = itemsOf(entry);
  const position = items.findIndex((item) => item.id === id);
  const left = pendingOf(entry).length;
  const current = useRef<HTMLButtonElement>(null);
  const dots = useRef<HTMLDivElement>(null);
  // Con muchas, la fila de puntos se desplaza: la de ahora, siempre a la vista.
  useEffect(() => {
    const box = dots.current;
    const dot = current.current;
    if (box !== null && dot !== null)
      box.scrollTop = dot.offsetTop - box.offsetTop - (box.clientHeight - dot.clientHeight) / 2;
  }, []);
  const step = (delta: -1 | 1) => {
    // Una de riesgo controlado no está en la fila: desde ella se va a la primera.
    const target = position === -1 ? items[0] : items[position + delta];
    return {
      disabled: target === undefined || target.id === id,
      onClick: () => {
        if (target !== undefined) onMove(target.id);
      },
    };
  };
  return (
    <div className={styles.queue} data-part="queue">
      <button type="button" className={metrics.secondary} data-part="back" onClick={onClose}>
        ‹ {text('scr13_review.back')}
      </button>
      <div className={metrics.segmented}>
        <button
          type="button"
          aria-label={text('scr13_review.previous')}
          data-part="previous"
          {...step(-1)}
        >
          ‹
        </button>
        <button type="button" aria-label={text('scr13_review.next')} data-part="next" {...step(1)}>
          ›
        </button>
      </div>
      <div className={styles.dots} role="group" aria-label={text('scr13_review.queue')} ref={dots}>
        {items.map((item) => {
          const here = item.id === id;
          const name = fill('scr13_review.dot', {
            time: timeOf(entry, item.observation),
            state: stateName(item.observation.state),
          });
          return (
            <button
              key={item.id}
              type="button"
              ref={here ? current : undefined}
              aria-label={name}
              title={name}
              aria-current={here ? 'true' : undefined}
              data-dot={item.observation.state}
              onClick={() => {
                if (!here) onMove(item.id);
              }}
            >
              <StateIcon state={item.observation.state} />
            </button>
          );
        })}
      </div>
      <b data-part="left">
        {left === 0 ? text('scr13_review.left_none') : counted('scr13_review.left', left)}
      </b>
    </div>
  );
}
