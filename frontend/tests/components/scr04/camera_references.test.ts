/** O-70: la referencia de conexión de cada cámara, comprobada y anclada a su posición. */
import { describe, expect, it } from 'vitest';
import {
  cameraIssues,
  referenceMap,
  rejectedCamera,
} from '@/pages/scr04/parameters/cameraReferences';

const refs = (...values: string[]) => values.map((stream_reference) => ({ stream_reference }));

describe('referencia de conexión de las cámaras (O-70)', () => {
  it('marca la que repite la de una cámara anterior, no la primera', () => {
    expect([...cameraIssues(refs('cam100', 'cam101', 'cam100'))]).toEqual([[2, 'repeated']]);
    expect([...cameraIssues(refs('cam100', 'cam101', 'cam102'))]).toEqual([]);
  });

  it.each([
    '',
    'Cam100',
    'con espacios',
    '1cam',
    'rtsp://usuario:clave@10.0.0.1/s',
    'cam:554',
    `c${'a'.repeat(64)}`,
  ])('«%s» no es un identificador técnico', (value) => {
    expect([...cameraIssues(refs(value))]).toEqual([[0, 'invalid']]);
  });

  it.each(['c', 'cam102', 'cam_1.a-b', `c${'a'.repeat(63)}`])('«%s» es válida', (value) => {
    expect(cameraIssues(refs(value)).size).toBe(0);
  });

  it('dos vacías: las dos inválidas, ninguna repetida (el caso de O-70)', () => {
    expect([...cameraIssues(refs('', '', ''))]).toEqual([
      [0, 'invalid'],
      [1, 'invalid'],
      [2, 'invalid'],
    ]);
  });

  it('ancla el rechazo del servidor a la primera cámara enviada con ese problema', () => {
    const sent = refs('cam100', 'cam100', 'Mal');
    expect(rejectedCamera('catalog_camera_stream_reference_repeated', sent)).toEqual({
      index: 1,
      issue: 'repeated',
    });
    expect(rejectedCamera('catalog_camera_stream_reference_invalid', sent)).toEqual({
      index: 2,
      issue: 'invalid',
    });
    expect(rejectedCamera('catalog_unsatisfiable_coverage', sent)).toBeNull();
    expect(rejectedCamera(null, sent)).toBeNull();
    expect(rejectedCamera('constructor', sent)).toBeNull();
    expect(rejectedCamera('catalog_camera_stream_reference_repeated', refs('a', 'b'))).toBeNull();
  });

  it('el mapa de referencias es por camera_id', () => {
    expect(
      referenceMap({
        zone_id: 'z',
        cameras: [
          { camera_id: 'a', stream_reference: 'cam1' },
          { camera_id: 'b', stream_reference: 'cam2' },
        ],
      }),
    ).toEqual({ a: 'cam1', b: 'cam2' });
    expect(referenceMap(undefined)).toEqual({});
  });
});
