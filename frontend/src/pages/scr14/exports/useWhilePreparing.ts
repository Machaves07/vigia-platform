/** Mientras se prepara algún expediente, su lista se vuelve a pedir sola (O-107). */
import { useEffect, useRef, useState } from 'react';

import { exportsClock } from '@/ports/scr14Exports';

/** Cada cuánto se mira si ya está listo los primeros minutos… */
export const POLL_MS = 10_000;
/** …y después, o tras fallos seguidos: un expediente grande tarda, y no hay que insistir. */
export const SLOW_POLL_MS = 60_000;
/** Cuánto dura el ritmo rápido. */
export const FAST_FOR_MS = 3 * 60_000;
/** Con cuántos fallos seguidos se pasa al ritmo lento. */
const FAILURES_TO_SLOW = 2;

const isVisible = () => document.visibilityState === 'visible';

/**
 * Mientras alguno se prepara, la lista se vuelve a pedir sola, sin esperar a la lectura periódica de
 * un minuto: el aviso de «listo» llega, y la fila tiene que decirlo igual. Cada 10 s los primeros
 * minutos y después cada minuto, igual que tras fallos seguidos. Para cuando no queda ninguno o la
 * pestaña no está a la vista; al volver a ella, sigue.
 */
export function useWhilePreparing(
  preparing: boolean,
  refresh: () => Promise<void>,
  failing = false,
): void {
  const clock = exportsClock();
  const [visible, setVisible] = useState(isVisible);
  const latest = useRef({ refresh, failing });
  latest.current = { refresh, failing };
  useEffect(() => {
    const seen = () => {
      setVisible(isVisible());
    };
    document.addEventListener('visibilitychange', seen);
    return () => {
      document.removeEventListener('visibilitychange', seen);
    };
  }, []);
  useEffect(() => {
    if (!preparing || !visible) return undefined;
    const since = clock.now();
    let failures = 0;
    const next = () => {
      failures = latest.current.failing ? failures + 1 : 0;
      const slow = clock.now() - since >= FAST_FOR_MS || failures >= FAILURES_TO_SLOW;
      return slow ? SLOW_POLL_MS : POLL_MS;
    };
    let handle = clock.setTimeout(function tick() {
      void latest.current.refresh();
      handle = clock.setTimeout(tick, next());
    }, POLL_MS);
    return () => {
      clock.clearTimeout(handle);
    };
  }, [clock, preparing, visible]);
}
