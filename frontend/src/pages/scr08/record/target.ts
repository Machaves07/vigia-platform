import { observationPath, type Origin } from '@/pages/shared/observationOrigin';
import type { ClosedFinding } from '@/ports/scr08History';

import type { Placed } from '../observations/rows';

/** Adónde va una fila: a la observación en sus pasos o, si no tiene episodio medido, a su detalle. */
export function recordTarget(
  { item, day }: Placed<ClosedFinding>,
  permissions: readonly string[],
  view: string,
): { readonly to: string; readonly state?: { readonly origin: Origin } } {
  const id = item.finding_state_id;
  return item.subject_kind !== 'finding' || !permissions.includes('metrics.read')
    ? { to: `/findings/${id}` }
    : {
        to: observationPath({ id, zoneId: item.zone_id, day }),
        state: { origin: { from: 'history', view } },
      };
}
