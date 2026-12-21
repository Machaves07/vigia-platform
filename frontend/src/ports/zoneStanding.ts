/**
 * En qué está cada zona (A-141, R-13): si está en uso y qué registros tiene. Lo usan «Zonas» y «Para
 * el productivo real» del coordinador, y los selectores para apartar las zonas retiradas.
 *
 * `readStanding` la pide una vez y, ante un corte pasajero (red, tiempo de espera o «no
 * disponible»), una sola vez más al segundo. Los selectores la esperan: con los tres reintentos de
 * siempre quedarían cargando unos 14 s; sin ninguno, un corte breve diría «no se sabe».
 */
import type { components } from '@/client/schema';

import { defineScreenPort, isPortError } from './base';
import { currentTransport } from './base/http';

export type ZoneStanding = components['schemas']['ZoneStandingOut'];

/** La espera antes del único reintento. */
export const STANDING_RETRY_MS = 1_000;

export function zoneStandingClock() {
  return currentTransport().clock;
}

export const zoneStandingPort = defineScreenPort('SCR-03', {
  standing: {
    kind: 'read',
    status: 'fixed',
    operationId: 'zones_standing_zones_standing_get',
    permission: 'catalog.read',
    retry: false,
  },
});

function passing(error: unknown): boolean {
  if (!isPortError(error)) return false;
  const { failure } = error;
  return (
    failure.kind === 'timeout' ||
    failure.kind === 'network' ||
    (failure.kind === 'http' && failure.error.code === 'temporarily_unavailable')
  );
}

function pause(ms: number, signal?: AbortSignal): Promise<void> {
  const clock = zoneStandingClock();
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      clock.clearTimeout(timer);
      reject(signal?.reason instanceof Error ? signal.reason : new Error('aborted'));
    };
    const timer = clock.setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

/** `GET /zones/standing` con un solo reintento corto. */
export async function readStanding(signal?: AbortSignal) {
  try {
    return await zoneStandingPort.standing.read({}, signal);
  } catch (error) {
    if (!passing(error) || signal?.aborted === true) throw error;
    await pause(STANDING_RETRY_MS, signal);
    return zoneStandingPort.standing.read({}, signal);
  }
}
