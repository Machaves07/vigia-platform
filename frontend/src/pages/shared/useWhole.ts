/**
 * Quien abrió la pantalla anterior a propósito, porque en el día no está la observación, sigue en ella
 * en todos sus pasos: si no, la volvería a llevar al día y no se podría hacer nada con ella (A-141).
 */
import { useLocation } from 'react-router';

import { asksForWhole } from './observationDoor';

/** Lo que llevan los enlaces de esa pantalla. */
export function useWhole(): { readonly whole?: true } {
  const location = useLocation();
  return asksForWhole(location.state) ? { whole: true } : {};
}
