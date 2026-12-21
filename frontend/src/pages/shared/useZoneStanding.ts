/**
 * La lectura de `GET /zones/standing`, la misma para «Zonas» y «Para el productivo real».
 *
 * `readAt` es cuándo se leyó. Lo que se diga del último latido se mide contra ese momento, no contra
 * la hora de ahora: con la pantalla abierta, una lectura de hace dos horas no prueba dos horas de
 * silencio. `refreshIfOld` la repite al pasar a otra zona, para que un corte de verdad no se calle.
 */
import { readStanding, zoneStandingClock } from '@/ports/zoneStanding';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';

import { scopeOf } from './sessionScope';

const STANDING = 'GET /zones/standing';
/** Lo que dura una lectura antes de repetirla al cambiar de zona. */
const OLD_MS = 5 * 60_000;

/** `enabled: false` no la pide (el menú, mientras está cerrado). */
export function useZoneStanding(enabled = true) {
  const { principal } = useUiSession();
  const allowed = principal?.effective_permissions.includes('catalog.read') ?? false;
  const query = useScreenQuery({
    key: screenKey({
      screen: 'scr03',
      operation: STANDING,
      scope: scopeOf(principal),
      concession: principal?.concession_id ?? null,
    }),
    policy: policyFor(STANDING),
    enabled: allowed && enabled,
    read: async ({ signal }) => {
      const { zones } = await readStanding(signal);
      return { zones, readAt: zoneStandingClock().now() };
    },
  });
  const readAt = query.data?.readAt;
  const refreshIfOld = () => {
    if (readAt !== undefined && zoneStandingClock().now() - readAt > OLD_MS) void query.refresh();
  };
  return { ...query, allowed, now: zoneStandingClock().now(), refreshIfOld };
}
