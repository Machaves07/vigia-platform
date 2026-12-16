/** La lectura de `GET /zones/standing`, la misma para «Zonas» y «Para el productivo real». */
import { zoneStandingClock, zoneStandingPort } from '@/ports/zoneStanding';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';

import { scopeOf } from './sessionScope';

const STANDING = 'GET /zones/standing';

export function useZoneStanding() {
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
    enabled: allowed,
    read: ({ signal }) => zoneStandingPort.standing.read({}, signal),
  });
  return { ...query, allowed, now: zoneStandingClock().now() };
}
