/**
 * La respuesta de una dudosa (7E). Son las mismas tres de cualquier observación, con las mismas
 * categorías; el servidor guarda si se confirmó o se descartó, y por qué.
 */
import { resolutionPort } from '@/ports/scr10Resolution';

/** Lo que el servidor guarda de una respuesta. */
export const resolutionOf = (outcome: string): string =>
  outcome === 'confirmed' ? 'review_confirmed' : 'review_discarded';

export function resolveDoubtful(
  detectionId: string,
  answer: {
    readonly outcome: string;
    readonly reason_category: string;
    readonly reason_text: string;
  },
) {
  return resolutionPort.resolve.write({
    path: { detection_id: detectionId },
    body: { ...answer, outcome: resolutionOf(answer.outcome) },
  });
}
