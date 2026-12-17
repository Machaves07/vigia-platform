/** Porciones antiguas: mismo bloqueo que una versión distinta, jamás location.reload automático. */
import { bodiesArriving } from '@/ports/validation';

import { appVersion, type AppVersion } from './version';

/** La porción de los esquemas de los cuerpos (`config/build.ts`): opcional, el servidor valida siempre. */
const OPTIONAL_CHUNK = /\/body-validators-[\w-]+\.js/;

/**
 * ¿Falló solo la porción opcional? Safari no dice de qué archivo se trata: entonces basta con que se
 * estuviera trayendo. Bloquear los envíos por ella dejaría sin entrar a quien tuvo un corte de red.
 */
function onlyOptional(event: Event): boolean {
  const { payload } = event as Event & { readonly payload?: unknown };
  const said = payload instanceof Error ? payload.message : '';
  return (
    OPTIONAL_CHUNK.test(said) || (said !== '' && bodiesArriving() && !/\.(?:js|css)\b/.test(said))
  );
}

/** Solo se envuelve la carga de código, no errores de render ni fallos de datos de la API. */
export async function guardChunkLoad<T>(
  load: () => Promise<T>,
  version: AppVersion = appVersion,
): Promise<T> {
  try {
    return await load();
  } catch (error) {
    version.markOutdated();
    void version.check();
    throw error;
  }
}

/** Vite emite este evento antes de rechazar un import dinámico (incluidos CSS con hash). */
export function installChunkLoadGuard(
  target: Window = window,
  version: AppVersion = appVersion,
): () => void {
  const onError = (event: Event) => {
    if (onlyOptional(event)) return;
    version.markOutdated();
    void version.check();
  };
  target.addEventListener('vite:preloadError', onError);
  return () => {
    target.removeEventListener('vite:preloadError', onError);
  };
}
