/**
 * Referencia de conexión de las cámaras de la zona (O-70). No viaja en el catálogo firmado: la
 * lee `GET /zones/{zone_id}/cameras` (`catalog.manage`, el mismo permiso que la escribe) para
 * prellenar el formulario, y la comprobación espejo dice qué cámara tiene la referencia mal escrita
 * o repetida antes de enviar. Si el servidor la rechaza igual, el aviso se ancla a la cámara de lo
 * enviado que tiene ese problema.
 */
import type { Camera, CameraReferences } from '@/ports/scr04Parameters';

/** `STREAM_REFERENCE_PATTERN` del servidor (`catalog/domain/zone_camera.py`): sin credenciales. */
const STREAM_REFERENCE = /^[a-z][a-z0-9_.-]{0,63}$/;

export type CameraIssue = 'invalid' | 'repeated';

const ISSUE_BY_DETAIL_CODE: Readonly<Record<string, CameraIssue>> = {
  catalog_camera_stream_reference_invalid: 'invalid',
  catalog_camera_stream_reference_repeated: 'repeated',
};

/** `camera_id` → `stream_reference` guardada (vacío si la lectura no llegó). */
export function referenceMap(data: CameraReferences | undefined): Readonly<Record<string, string>> {
  return Object.fromEntries(
    (data?.cameras ?? []).map((camera) => [camera.camera_id, camera.stream_reference]),
  );
}

/**
 * El problema de la referencia de cada cámara, por posición: la que no es un identificador
 * técnico y la que repite la de una cámara anterior (la primera que la usa no se marca).
 */
export function cameraIssues(
  cameras: readonly Pick<Camera, 'stream_reference'>[],
): ReadonlyMap<number, CameraIssue> {
  const issues = new Map<number, CameraIssue>();
  const seen = new Set<string>();
  cameras.forEach((camera, index) => {
    const reference = camera.stream_reference;
    if (!STREAM_REFERENCE.test(reference)) issues.set(index, 'invalid');
    else if (seen.has(reference)) issues.set(index, 'repeated');
    seen.add(reference);
  });
  return issues;
}

/** La cámara de lo enviado a la que se ancla el rechazo `detailCode` del servidor, si la hay. */
export function rejectedCamera(
  detailCode: string | null | undefined,
  sent: readonly Pick<Camera, 'stream_reference'>[],
): { readonly index: number; readonly issue: CameraIssue } | null {
  const wanted =
    detailCode !== null &&
    detailCode !== undefined &&
    Object.hasOwn(ISSUE_BY_DETAIL_CODE, detailCode)
      ? ISSUE_BY_DETAIL_CODE[detailCode]
      : undefined;
  if (wanted === undefined) return null;
  for (const [index, issue] of cameraIssues(sent)) {
    if (issue === wanted) return { index, issue };
  }
  return null;
}
