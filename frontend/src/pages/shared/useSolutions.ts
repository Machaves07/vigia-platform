/** `GET /loop/zones/{zone_id}/solutions`, la misma lectura para «Zonas» y «Soluciones en curso». */
import { zoneSolutionsPort } from '@/ports/zoneSolutions';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';

import { scopeOf } from './sessionScope';

export type { Solution, ZoneSolutions } from '@/ports/zoneSolutions';

const SOLUTIONS = 'GET /loop/zones/{zone_id}/solutions';

export function useSolutions(zoneId: string | undefined) {
  const { principal } = useUiSession();
  return useScreenQuery({
    key: screenKey({
      screen: 'scr08',
      operation: SOLUTIONS,
      scope: scopeOf(principal),
      concession: principal?.concession_id ?? null,
      params: { zone_id: zoneId ?? '' },
    }),
    policy: policyFor(SOLUTIONS),
    enabled:
      zoneId !== undefined && (principal?.effective_permissions.includes('findings.read') ?? false),
    read: ({ signal }) =>
      zoneSolutionsPort.solutions.read({ path: { zone_id: zoneId ?? '' } }, signal),
  });
}
