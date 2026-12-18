/** Mientras se prepara algún expediente, su lista se vuelve a pedir sola (O-107). */
import { useEffect, useRef, useState } from 'react';

import { exportsClock } from '@/ports/scr14Exports';

/** Cada cuánto se mira si ya está listo, mientras haya alguno preparándose. */
export const POLL_MS = 10_000;

const isVisible = () => document.visibilityState === 'visible';

/**
 * Mientras alguno se prepara, la lista se vuelve a pedir sola, sin esperar a la lectura periódica de
 * un minuto: el aviso de «listo» llega, y la fila tiene que decirlo igual. Para cuando no queda
 * ninguno o la pestaña no está a la vista; al volver a ella, sigue.
 */
export function useWhilePreparing(preparing: boolean, refresh: () => Promise<void>): void {
  const clock = exportsClock();
  const [visible, setVisible] = useState(isVisible);
  const latest = useRef(refresh);
  latest.current = refresh;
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
    let handle = clock.setTimeout(function tick() {
      void latest.current();
      handle = clock.setTimeout(tick, POLL_MS);
    }, POLL_MS);
    return () => {
      clock.clearTimeout(handle);
    };
  }, [clock, preparing, visible]);
}
