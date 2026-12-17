/**
 * Responder una dudosa (SUP-U05-06), aparte del puerto de la cola: quien la responde en los cuatro
 * pasos (7E) no necesita nada más de ella, ni la comprobación del contrato del expediente.
 */
import { defineScreenPort } from './base';

export const resolutionPort = defineScreenPort('SCR-10', {
  resolve: {
    kind: 'write',
    status: 'fixed',
    operationId: 'resolve_loop_review_queue__detection_id__resolution_post',
    permission: 'review_queue.resolve',
  },
});
