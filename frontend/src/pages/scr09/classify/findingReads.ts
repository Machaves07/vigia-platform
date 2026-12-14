/**
 * Lo que la clasificación lee de un hallazgo y las listas cerradas con que se responde, para las dos
 * pantallas que clasifican: «Clasificar» de SCR-09 y la observación del día de SCR-13 (A-139). El
 * puerto es de SCR-09 y solo lo toca este lado (BR-APP-62).
 */
import { classifyPort } from '@/ports/scr09Classify';
import { useAuditedRead, type LoopContext } from './common';

export {
  CLASSIFICATION_REASON_LIMITS,
  classifyClock,
  localFailure,
  loopFailure,
} from '@/ports/scr09Classify';
export type { FindingDetail } from '@/ports/scr09Classify';

export const DETAIL = 'GET /loop/findings/{finding_state_id}';
export const HISTORY = 'GET /loop/findings/{finding_state_id}/classifications';

type Reading = Pick<LoopContext, 'scope' | 'concession' | 'findingId'>;

/** El detalle auditado, con las respuestas registradas: una petición por apertura. */
export function useFindingDetail(context: Reading, opening: number, enabled = true) {
  return useAuditedRead(
    context,
    DETAIL,
    opening,
    (signal) => classifyPort.detail.read({ path: { finding_state_id: context.findingId } }, signal),
    enabled,
  );
}

/** El detalle de otro hallazgo, porque la persona lo pidió: una lectura auditada. */
export function readFinding(findingId: string, signal: AbortSignal) {
  return classifyPort.detail.read({ path: { finding_state_id: findingId } }, signal);
}

/** El historial auditado, con la resolución de la cola: una petición por apertura. */
export function useFindingHistory(context: Reading, opening: number) {
  return useAuditedRead(context, HISTORY, opening, (signal) =>
    classifyPort.history.read({ path: { finding_state_id: context.findingId } }, signal),
  );
}
