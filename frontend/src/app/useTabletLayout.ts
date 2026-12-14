/**
 * Disposición de tableta (sistema visual v1, VIG-364): hasta 960 px de ancho, sin menú lateral y
 * con barra inferior de pestañas. La misma consulta que `@media (max-width: 960px)` de las hojas.
 * Sin `matchMedia` (jsdom) es escritorio.
 */
import { useSyncExternalStore } from 'react';

export const TABLET_QUERY = '(max-width: 960px)';
/** Un teléfono: en la barra inferior caben menos nombres enteros. La misma medida de las hojas. */
const PHONE_QUERY = '(max-width: 600px)';

function media(query: string): MediaQueryList | null {
  return typeof window.matchMedia === 'function' ? window.matchMedia(query) : null;
}

const subscribeTo = (query: string) => (listener: () => void) => {
  const list = media(query);
  if (list === null) return () => undefined;
  list.addEventListener('change', listener);
  return () => {
    list.removeEventListener('change', listener);
  };
};
const subscribeTablet = subscribeTo(TABLET_QUERY);
const subscribePhone = subscribeTo(PHONE_QUERY);

/** `true` si la ventana tiene el ancho de una tableta. */
export function useTabletLayout(): boolean {
  return useSyncExternalStore(
    subscribeTablet,
    () => media(TABLET_QUERY)?.matches ?? false,
    () => false,
  );
}

/** `true` si la ventana tiene el ancho de un teléfono. */
export function usePhoneLayout(): boolean {
  return useSyncExternalStore(
    subscribePhone,
    () => media(PHONE_QUERY)?.matches ?? false,
    () => false,
  );
}
