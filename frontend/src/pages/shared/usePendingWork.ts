/**
 * La lectura de lo pendiente (A-141). El menú, el inicio y «Pendientes» comparten una sola
 * (`GET /loop/pending`), que se repite al registrar cualquier paso de una observación. Va aparte de
 * lo que se dice con ella (`pendingWork`) porque el menú está en el paquete inicial.
 */
import { pendingPort } from '@/ports/scr08Pending';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';

import { scopeOf } from './sessionScope';

const PENDING = 'GET /loop/pending';

export function usePendingWork(enabled = true) {
  const { principal } = useUiSession();
  const query = useScreenQuery({
    key: screenKey({
      screen: 'home',
      operation: PENDING,
      scope: scopeOf(principal),
      concession: principal?.concession_id ?? null,
    }),
    policy: policyFor(PENDING),
    enabled: enabled && (principal?.effective_permissions.includes('findings.read') ?? false),
    read: ({ signal }) => pendingPort.pending.read({}, signal),
  });
  // Con la última lectura fallida, lo de antes ya no se sabe si vale.
  return { ...query, work: query.error === null ? query.data : undefined };
}
