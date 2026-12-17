/**
 * Una dudosa ya respondida, leída como cualquier respuesta (7E): su resolución no es una clasificación
 * (BR-LAZ-22), así que no está en `classifications` ni cuenta como una.
 */
import { resolutionOf } from '@/pages/shared/resolveDoubtful';
import type { FindingDetail } from '@/ports/scr09Classify';

import loop from '../../../../../backend/resources/labels.loop.es.json';
import type { Recorded, Sent } from './useClassification';

type Resolution = NonNullable<NonNullable<FindingDetail['doubt']>['resolution']>;

/** ¿Espera todavía una respuesta de la cola? */
export const isWaiting = (detail: FindingDetail | undefined): detail is FindingDetail =>
  detail?.subject_kind === 'detection' && detail.lifecycle_state === 'in_review';

/** Cuál de las tres respuestas fue: las autorizadas tienen sus propias categorías. */
export function answerOf(resolution: Resolution): string {
  if (resolution.outcome === 'review_confirmed') return 'confirmed';
  return Object.hasOwn(loop.reason_category_authorized, resolution.reason_category)
    ? 'authorized_operation'
    : 'false_positive';
}

/** Su respuesta vigente: la última clasificación o, sin ninguna, la resolución de la cola. */
export function outcomeOf(detail: FindingDetail): string | null {
  const resolution = detail.doubt?.resolution;
  return detail.classification_outcome ?? (resolution == null ? null : answerOf(resolution));
}

/** La resolución de `detail`, si es lo que se envió: la misma persona y el mismo contenido. */
export function resolvedIn(detail: FindingDetail, { body }: Sent, userId: string): Recorded | null {
  const resolution = detail.doubt?.resolution;
  const outcome = body.outcome ?? '';
  if (
    resolution?.resolved_by_user_id !== userId ||
    resolution.outcome !== resolutionOf(outcome) ||
    resolution.reason_category !== body.reason_category ||
    resolution.reason_text.normalize('NFC') !== (body.reason_text ?? '').normalize('NFC')
  )
    return null;
  return {
    classification_id: resolution.resolution_id,
    sequence_in_subject: 0,
    outcome,
    lifecycle_state: detail.lifecycle_state,
    current_outcome: outcomeOf(detail),
    overtaken: false,
  };
}
