/**
 * Puerto de la foto del hallazgo (TASK-590; A-128 §6; A-112 «Precisiones del 13-11»; BR-APP-58).
 *
 * Los metadatos de las fotos llegan con el detalle (SCR-08 y SCR-09) y la ficha de vida
 * (`RecordOut.photos` y `TimelineMilestoneOut.photos`, TASK-589): sin bytes, suma, tamaño ni URL,
 * con las horas agregadas en una zona unipersonal. La imagen se pide aparte:
 *
 * - `GET /loop/findings/{finding_state_id}/photos/{photo_id}/image`: el JPEG difuminado, del mismo
 *   origen y `no-store`, con `findings.read` y `evidence.read` en la zona del hallazgo. Cada
 *   petición deja **una** entrada `finding_photo_read`: la lectura se declara sin reintentos
 *   (`retry: false`), sin caché ni recarga al enfocar, y solo la pide UI-26 (`BlurredEpisodePhoto`)
 *   una vez por apertura o por gesto de la persona.
 *
 * - `GET /loop/findings/{finding_state_id}/photos/sequence?record_id=` (TASK-621): la secuencia
 *   entera de un registro (tramo), hasta 21 fotos con su imagen JPEG en base64, en **una** petición
 *   que deja **una** entrada `finding_photo_sequence`. Sin reintentos ni caché (`UNCACHED_READS`):
 *   la pide el reproductor (TASK-624) una vez por tramo y apertura.
 *
 * Una foto vencida, purgada, ajena o sin permiso responde `not_found` (nunca `forbidden`); sin
 * compuerta legible, 503. El bloque de la foto lo muestra sin sacar de la pantalla el hallazgo.
 */
import type { components } from '@/client/schema';

import { defineScreenPort } from './base';

/** Una foto del hallazgo: solo metadatos (`FindingPhotoOut`). */
export type FindingPhoto = components['schemas']['FindingPhotoOut'];

/** La secuencia de fotos de un registro (`FindingPhotoSequenceOut`). */
export type FindingPhotoSequence = components['schemas']['FindingPhotoSequenceOut'];

/** Una foto de la secuencia, con su imagen en base64 o el motivo por el que no la trae. */
export type SequencePhoto = components['schemas']['SequencePhotoOut'];

export const findingPhotosPort = defineScreenPort('SCR-08', {
  /** `GET /loop/findings/{finding_state_id}/photos/{photo_id}/image`: una petición por apertura. */
  findingPhotoImage: {
    kind: 'read',
    status: 'fixed',
    operationId: 'finding_photo_image_loop_findings__finding_state_id__photos__photo_id__image_get',
    permission: 'evidence.read',
    retry: false,
  },
  /** `GET /loop/findings/{finding_state_id}/photos/sequence`: una petición por tramo y apertura. */
  findingPhotoSequence: {
    kind: 'read',
    status: 'fixed',
    operationId: 'finding_photo_sequence_loop_findings__finding_state_id__photos_sequence_get',
    permission: 'evidence.read',
    retry: false,
  },
});

/** La imagen difuminada de una foto del hallazgo (`image/jpeg`): una petición, sin reintentos. */
export function readFindingPhotoImage(
  findingStateId: string,
  photoId: string,
  signal?: AbortSignal,
): Promise<Blob> {
  return findingPhotosPort.findingPhotoImage.read(
    { path: { finding_state_id: findingStateId, photo_id: photoId } },
    signal,
  );
}

/** La secuencia entera de un registro del hallazgo: una petición, sin reintentos ni caché. */
export function readFindingPhotoSequence(
  findingStateId: string,
  recordId: string,
  signal?: AbortSignal,
): Promise<FindingPhotoSequence> {
  return findingPhotosPort.findingPhotoSequence.read(
    { path: { finding_state_id: findingStateId }, query: { record_id: recordId } },
    signal,
  );
}
