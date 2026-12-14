/**
 * Al salir de la pantalla que enseña lo último que se registró, se calla: ya se leyó aquí (A-141). En
 * una microtarea, porque montar dos veces seguidas no es salir.
 */
import { useEffect, useRef } from 'react';

import type { WorkInHand } from './work';

export function useToldOnce(tell: WorkInHand['tell']): void {
  const here = useRef(false);
  const hush = useRef(tell);
  useEffect(() => {
    const { current: quiet } = hush;
    here.current = true;
    return () => {
      here.current = false;
      queueMicrotask(() => {
        if (!here.current) quiet(null);
      });
    };
  }, []);
}
