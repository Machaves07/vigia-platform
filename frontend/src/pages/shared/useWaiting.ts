/**
 * Cuántas observaciones de una zona esperan respuesta, de todos los días (A-141): por revisar y
 * dudosas, las mismas filas que enseña «Pendientes». Sale de la lista, sin auditoría (BR-LAZ-09).
 */
import { readInbox } from '@/ports/scr08Findings';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';

import { scopeOf } from './sessionScope';

const INBOX = 'GET /loop/findings';
/** Cuántas se cuentan de una vez; con más, se dice «más de». */
const MOST = 200;

export interface Waiting {
  readonly count: number;
  readonly more: boolean;
}

/** `undefined` mientras se cuenta; `null` si la sesión no puede; `'unknown'` si no se pudo contar. */
export function useWaiting(zoneId: string): Waiting | 'unknown' | null | undefined {
  const { principal } = useUiSession();
  const allowed = principal?.effective_permissions.includes('findings.read') ?? false;
  const query = useScreenQuery({
    key: screenKey({
      screen: 'scr03',
      operation: INBOX,
      scope: scopeOf(principal),
      concession: principal?.concession_id ?? null,
      params: { zone_id: zoneId, waiting: true },
    }),
    policy: policyFor(INBOX),
    enabled: allowed,
    read: ({ signal }) =>
      readInbox(
        { zone_id: [zoneId], lifecycle_state: ['received', 'in_review'], pending: true },
        1,
        signal,
        MOST,
      ),
  });
  if (!allowed) return null;
  const page = query.data;
  if (page === undefined) return query.error === null ? undefined : 'unknown';
  // Una planta con su lista a medio rehacer no se cuenta: el número sería menor que el real.
  return page.partitions.length > 0
    ? 'unknown'
    : { count: page.items.length, more: page.next_cursor !== null };
}
