/**
 * Reproductor de la secuencia de fotos del hallazgo (TASK-624; V3.4; A-128 §6; UI-26; BR-LAZ-06):
 * MSW, el transporte real, el reloj falso y JPEG **sintéticos** (nunca una foto real, P3).
 *
 * MSW cuenta cada petición: la secuencia de un tramo es **una** lectura auditada y ninguna imagen
 * se pide aparte. Las aserciones van por `data-part`, `data-text-key` y textos exactos del
 * catálogo; nunca por subcadena.
 *
 * Mutaciones con nombre que estas pruebas detectan (ver el PR):
 * - `m_una_peticion_por_foto` (el reproductor vuelve a pedir cada imagen con `readFindingPhotoImage`):
 *   «una lectura»;
 * - `m_reproduce_en_bucle` (al acabar vuelve a la primera foto): «se detiene en la 21»;
 * - `m_ignora_movimiento_reducido` (empieza reproduciendo siempre): «movimiento reducido»;
 * - `m_no_salta_sin_imagen` (la reproducción se queda en la foto sin imagen): «foto sin imagen»;
 * - `m_secuencia_sin_permiso_pide` (la secuencia se pide sin `evidence.read`): «sin permiso»;
 * - `m_secuencia_reintenta` (la secuencia se vuelve a pedir sola tras un 503): «503 sin reintentos»;
 * - `m_img_src` con el reproductor (un `<img>`, una URL `blob:` o un enlace de descarga): «sin
 *   descarga»;
 * - `orden_por_indice` (O-77; la consola vuelve a ordenar por `photo_index`): «orden
 *   cronológico».
 *
 * «Varios tramos» comprueba además que un tramo se pide solo al llegar a él (ninguna lectura por
 * adelantado) y que volver a un tramo ya leído no lo pide otra vez.
 */
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { StrictMode, type ReactElement } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { axe } from 'vitest-axe';

import { FindingPhoto } from '@/components/EpisodePhotoPanel/FindingPhoto';
import type { SequenceSegment } from '@/components/EpisodePhotoPanel/PhotoSequencePlayer';
import { FindingEvidence } from '@/pages/scr09/classify/Evidence';
import { createPortConnection, createTransport, installTransport } from '@/ports/base';
import type { FindingPhoto as Photo, SequencePhoto } from '@/ports/findingPhotos';
import type { FindingDetail } from '@/ports/scr08Detail';
import { label } from '@/texts/labels';
import { text } from '@/texts';
import { formatDuration } from '@/texts/duration';

import { apiError, mswPath } from '../msw/handlers';
import { server } from '../msw/server';
import { FakeClock } from '../support/fakeClock';
import { detail as detailFixture } from './scr08/detail_support';

const WAIT = { timeout: 10_000 };
const TEST_TIMEOUT = 30_000;
const TIME_ZONE = 'America/Bogota';
const FINDING = '0190a1b2-2222-7000-8000-000000000624';
const STANDARD = '0190a1b2-3333-7000-8000-000000000624';
const CAMERA = '0190a1b2-0000-7000-8000-000000000624';
const NOW = Date.parse('2026-11-23T15:00:00.000Z');
const START = Date.parse('2026-11-23T13:40:00.000Z');
const SEQUENCE_PATH = '/loop/findings/{finding_state_id}/photos/sequence';
const IMAGE_PATH = '/loop/findings/{finding_state_id}/photos/{photo_id}/image';
/** JPEG sintético mínimo (SOI + EOI) en base64: nunca una foto real (P3). */
const JPEG_BASE64 = '/9j/2Q==';

function recordId(segment: number): string {
  return `0190a1b2-4444-7000-8000-${String(segment).padStart(12, '0')}`;
}

function photoId(segment: number, index: number): string {
  return `0190a1b2-5900-7000-8000-${String(segment * 100 + index).padStart(12, '0')}`;
}

/** Metadatos sintéticos de la foto `index` del tramo `segment`: la `0` es el cuadro de mayor confianza. */
function photo(segment: number, index: number): Photo {
  return {
    photo_id: photoId(segment, index),
    photo_index: index,
    photo_role: index === 0 ? 'peak' : 'burst',
    segment_index: segment - 1,
    classified_as: 'finding',
    camera_id: CAMERA,
    camera_code: 'CAM102',
    frame_at: new Date(START + 2_000 + index * 3_000).toISOString(),
    family: 'coexistence',
    standard: { standard_id: STANDARD, version: 2, title_es: 'Condición de prueba' },
    max_confidence: 0.91,
    started_at: new Date(START).toISOString(),
    ended_at: new Date(START + 64_000).toISOString(),
    episode_duration_ms: 64_000,
    condition_duration_ms: 34_000,
    received_at: new Date(START + 65_000).toISOString(),
    kept_until: '2031-12-17',
    kept_rule: 'unanswered',
    has_image: true,
    image_absent_reason: null,
    width: 64,
    height: 48,
  };
}

function segment(number: number, count: number): SequenceSegment {
  // Llegan en el orden del servidor (cronológico, O-77): la consola no reordena.
  return {
    recordId: recordId(number),
    segment: number,
    photos: Array.from({ length: count }, (_, index) => photo(number, index)),
  };
}

function sequencePhoto(metadata: Photo, changes: Partial<SequencePhoto> = {}): SequencePhoto {
  return {
    photo_id: metadata.photo_id,
    photo_index: metadata.photo_index,
    photo_role: metadata.photo_role,
    camera_id: metadata.camera_id,
    frame_at: metadata.frame_at,
    width: 64,
    height: 48,
    sha256: null,
    image_base64: JPEG_BASE64,
    image_absent_reason: null,
    integrity_failed: false,
    ...changes,
  };
}

interface Traffic {
  readonly sequence: { finding: string; record: string }[];
  readonly image: string[];
}

/** La plataforma simulada: la secuencia de cada registro (con cambios por posición) y las imágenes. */
function serve(
  segments: readonly SequenceSegment[],
  options: {
    readonly changes?: Readonly<Record<number, Partial<SequencePhoto>>>;
    readonly aggregated?: boolean;
    /** Respuesta de la secuencia en lugar de la normal (un 503, por ejemplo). */
    readonly failure?: () => Response | null;
  } = {},
): Traffic {
  const traffic: Traffic = { sequence: [], image: [] };
  server.use(
    http.get(mswPath(SEQUENCE_PATH), ({ params, request }) => {
      const record = new URL(request.url).searchParams.get('record_id') ?? '';
      traffic.sequence.push({ finding: String(params.finding_state_id), record });
      const failed = options.failure?.() ?? null;
      if (failed !== null) return failed;
      const found = segments.find((item) => item.recordId === record);
      if (found === undefined) return apiError('not_found', 404);
      return HttpResponse.json(
        {
          record_id: record,
          time_aggregated: options.aggregated ?? false,
          photos: found.photos.map((item) =>
            sequencePhoto(item, options.changes?.[item.photo_index] ?? {}),
          ),
        },
        { headers: { 'cache-control': 'private, no-store' } },
      );
    }),
    http.get(mswPath(IMAGE_PATH), ({ params }) => {
      traffic.image.push(String(params.photo_id));
      return new HttpResponse(new Uint8Array([0xff, 0xd8, 0xff, 0xd9]), {
        headers: { 'content-type': 'image/jpeg' },
      });
    }),
  );
  return traffic;
}

let clock: FakeClock;

beforeEach(() => {
  clock = new FakeClock(NOW);
  installTransport(
    createTransport({ clock, connection: createPortConnection(clock), devLog: () => undefined }),
  );
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(
    () => ({ drawImage: vi.fn() }) as unknown as CanvasRenderingContext2D,
  );
  vi.stubGlobal(
    'createImageBitmap',
    vi.fn(() => Promise.resolve({ width: 64, height: 48, close: vi.fn() })),
  );
});

afterEach(() => {
  installTransport(null);
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function mount(element: ReactElement) {
  return render(
    <StrictMode>
      <MemoryRouter>{element}</MemoryRouter>
    </StrictMode>,
  );
}

async function settle(): Promise<void> {
  await act(async () => {
    for (let round = 0; round < 8; round += 1) await Promise.resolve();
  });
}

/** Avanza el reloj falso de segundo en segundo, dejando que cada efecto programe el siguiente. */
async function seconds(count: number): Promise<void> {
  for (let second = 0; second < count; second += 1) {
    act(() => {
      clock.advance(1_000);
    });
    await settle();
  }
}

/** El detalle de la clasificación (SCR-09) con un solo registro: el tramo dado. */
function classificationDetail(one: SequenceSegment): FindingDetail {
  const base = detailFixture();
  const [template] = base.records;
  if (template === undefined) throw new Error('Sin registro sintético.');
  return {
    ...base,
    finding_state_id: FINDING,
    records: [
      {
        ...template,
        record_id: one.recordId,
        segment_index: 0,
        clips: [],
        photos: [...one.photos],
      },
    ],
  };
}

function player(
  segments: readonly SequenceSegment[],
  aggregated = false,
  layout: 'controls' | 'stage' = 'controls',
) {
  const [first] = segments;
  if (first === undefined) throw new Error('Sin tramos.');
  return mount(
    <FindingPhoto
      findingStateId={FINDING}
      recordId={first.recordId}
      photos={first.photos}
      segment={first.segment}
      episode={segments}
      canView
      request="on_mount"
      timeZone={TIME_ZONE}
      aggregated={aggregated}
      clock={clock}
      headingLevel={2}
      layout={layout}
    />,
  );
}

const of = () => text('episode_photo_panel.finding.of');
const position = () => text('episode_photo_panel.finding.position');

function count(root: ParentNode): string | null | undefined {
  return root.querySelector('[data-part="photo_count"]')?.textContent;
}

function photoText(n: number, total: number): string {
  return `${position()} ${String(n)} ${of()} ${String(total)}`;
}

function playButton(root: HTMLElement): HTMLButtonElement {
  const button = root.querySelector<HTMLButtonElement>('[data-part="play_pause"]');
  if (button === null) throw new Error('Sin el botón de reproducir.');
  return button;
}

async function ready(view: ReturnType<typeof mount>): Promise<HTMLElement> {
  await screen.findByRole('img', { name: text('episode_photo_panel.finding.alt_peak') }, WAIT);
  await settle();
  return view.container;
}

describe('reproductor de la secuencia', { timeout: TEST_TIMEOUT }, () => {
  it('una lectura: 21 fotos en la clasificación, una petición también en StrictMode (m_una_peticion_por_foto)', async () => {
    const one = segment(1, 21);
    const traffic = serve([one]);
    const base = detailFixture();
    const [template] = base.records;
    if (template === undefined) throw new Error('Sin registro sintético.');
    const detail: FindingDetail = {
      ...base,
      finding_state_id: FINDING,
      records: [
        {
          ...template,
          record_id: one.recordId,
          segment_index: 0,
          clips: [],
          photos: [...one.photos],
        },
      ],
    };
    const view = mount(
      <FindingEvidence detail={detail} zone={null} timeZone={TIME_ZONE} canViewClips />,
    );
    await ready(view);
    expect(traffic.sequence).toEqual([{ finding: FINDING, record: one.recordId }]);
    expect(traffic.image).toEqual([]);
    // Enfocar la ventana no vuelve a pedirla.
    act(() => {
      window.dispatchEvent(new Event('focus'));
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await settle();
    expect(traffic.sequence).toHaveLength(1);
  });

  it('controles: una foto por segundo, se detiene en la 21, pausa, paso a paso y teclado (m_reproduce_en_bucle)', async () => {
    serve([segment(1, 21)]);
    const root = await ready(player([segment(1, 21)]));
    const time = () => root.querySelector('[data-part="photo_time"]')?.textContent;
    expect(count(root)).toBe(photoText(1, 21));
    // 13:40:02 UTC es 08:40:02 en Bogotá (UTC−05:00).
    expect(time()).toBe('08:40:02');
    expect(playButton(root).textContent).toBe(text('episode_photo_panel.sequence.pause'));
    await seconds(1);
    expect(count(root)).toBe(photoText(2, 21));
    expect(time()).toBe('08:40:05');
    await seconds(19);
    expect(count(root)).toBe(photoText(21, 21));
    await seconds(5);
    expect(count(root)).toBe(photoText(21, 21));
    expect(playButton(root).textContent).toBe(text('episode_photo_panel.sequence.play'));
    // Reproducir al final vuelve al principio; pausar congela.
    fireEvent.click(playButton(root));
    await settle();
    expect(count(root)).toBe(photoText(1, 21));
    await seconds(2);
    expect(count(root)).toBe(photoText(3, 21));
    fireEvent.click(playButton(root));
    await seconds(5);
    expect(count(root)).toBe(photoText(3, 21));
    // Paso a paso.
    fireEvent.click(
      within(root).getByRole('button', { name: text('episode_photo_panel.finding.next') }),
    );
    expect(count(root)).toBe(photoText(4, 21));
    expect(time()).toBe('08:40:11');
    fireEvent.click(
      within(root).getByRole('button', { name: text('episode_photo_panel.finding.previous') }),
    );
    expect(count(root)).toBe(photoText(3, 21));
    // Teclado: igual que los botones.
    const toolbar = within(root).getByRole('toolbar', {
      name: text('episode_photo_panel.finding.navigation'),
    });
    fireEvent.keyDown(toolbar, { key: 'ArrowRight' });
    expect(count(root)).toBe(photoText(4, 21));
    fireEvent.keyDown(toolbar, { key: 'ArrowLeft' });
    fireEvent.keyDown(toolbar, { key: 'ArrowLeft' });
    expect(count(root)).toBe(photoText(2, 21));
    fireEvent.keyDown(toolbar, { key: ' ' });
    await settle();
    expect(playButton(root).getAttribute('data-playing')).toBe('true');
    await seconds(1);
    expect(count(root)).toBe(photoText(3, 21));
    fireEvent.keyDown(toolbar, { key: ' ' });
    await seconds(3);
    expect(count(root)).toBe(photoText(3, 21));
  });

  it('varios tramos: del primero al segundo en orden, una lectura por tramo al llegar a él (m_pide_todos_los_tramos)', async () => {
    const segments = [segment(1, 3), segment(2, 2)];
    const traffic = serve(segments);
    const root = await ready(player(segments));
    const segmentCount = () => root.querySelector('[data-part="segment_count"]')?.textContent;
    const segmentText = (t: number) =>
      `${text('episode_photo_panel.sequence.segment')} ${String(t)} ${of()} 2`;
    expect(segmentCount()).toBe(segmentText(1));
    expect(traffic.sequence.map((entry) => entry.record)).toEqual([recordId(1)]);
    await seconds(2);
    expect(count(root)).toBe(photoText(3, 3));
    expect(traffic.sequence).toHaveLength(1);
    await seconds(1);
    expect(segmentCount()).toBe(segmentText(2));
    expect(traffic.sequence.map((entry) => entry.record)).toEqual([recordId(1), recordId(2)]);
    expect(count(root)).toBe(photoText(1, 2));
    expect(root.querySelector('[data-part="fact_segment"] dd')?.textContent).toBe('2');
    await seconds(1);
    expect(count(root)).toBe(photoText(2, 2));
    await seconds(3);
    expect(count(root)).toBe(photoText(2, 2));
    expect(traffic.sequence).toHaveLength(2);
    expect(traffic.image).toEqual([]);
    // Volver atrás al tramo ya leído no lo pide otra vez.
    fireEvent.click(
      within(root).getByRole('button', { name: text('episode_photo_panel.finding.previous') }),
    );
    fireEvent.click(
      within(root).getByRole('button', { name: text('episode_photo_panel.finding.previous') }),
    );
    await settle();
    expect(segmentCount()).toBe(segmentText(1));
    expect(count(root)).toBe(photoText(3, 3));
    expect(traffic.sequence).toHaveLength(2);
  });

  it('orden cronológico: la de mayor confianza en su sitio y con su etiqueta (orden_por_indice)', async () => {
    // Las horas del ensayo del 11-12 (20:09, O-77), en el orden del servidor: la peak, la tercera.
    const order: readonly (readonly [number, string])[] = [
      [1, '09.326'],
      [2, '23.427'],
      [0, '23.579'],
      [3, '26.581'],
      [4, '29.590'],
      [5, '32.601'],
      [6, '35.612'],
    ];
    const one: SequenceSegment = {
      recordId: recordId(1),
      segment: 1,
      photos: order.map(([index, second]) => ({
        ...photo(1, index),
        frame_at: `2026-12-12T01:09:${second}Z`,
      })),
    };
    serve([one]);
    const view = player([one]);
    await screen.findByRole('img', { name: text('episode_photo_panel.finding.alt_burst') }, WAIT);
    await settle();
    const root = view.container;
    const shown = () =>
      ['photo_count', 'photo_time', 'photo_role'].map(
        (part) => root.querySelector(`[data-part="${part}"]`)?.textContent,
      );
    const peak = text('episode_photo_panel.finding.role_peak');
    const burst = text('episode_photo_panel.finding.role_burst');
    const expected = order.map(([index, second], at) => [
      photoText(at + 1, 7),
      `20:09:${second.slice(0, 2)}`,
      index === 0 ? peak : burst,
    ]);
    const played = [shown()];
    for (let step = 0; step < 6; step += 1) {
      await seconds(1);
      played.push(shown());
    }
    expect(played).toEqual(expected);
    // Anterior y el teclado recorren el mismo orden; la región anuncia en pausa.
    const toolbar = within(root).getByRole('toolbar', {
      name: text('episode_photo_panel.finding.navigation'),
    });
    for (let step = 0; step < 4; step += 1) fireEvent.keyDown(toolbar, { key: 'ArrowLeft' });
    expect(shown()).toEqual(expected[2]);
    fireEvent.click(
      within(root).getByRole('button', { name: text('episode_photo_panel.finding.previous') }),
    );
    expect(shown()).toEqual(expected[1]);
    expect(root.querySelector('[data-part="photo_position"]')?.getAttribute('aria-live')).toBe(
      'polite',
    );
    // Los datos del panel son los de la foto que se ve, con sus dos duraciones (O-76).
    expect(
      ['condition_duration', 'duration'].map(
        (part) => root.querySelector(`[data-part="fact_${part}"] dd`)?.firstChild?.textContent,
      ),
    ).toEqual([formatDuration(34_000), formatDuration(64_000)]);
    expect(root.querySelector('[data-part="fact_frame_at"] time')?.getAttribute('datetime')).toBe(
      '2026-12-12T01:09:23.427Z',
    );
  });

  it('m_ampliar_pide_otra: ampliar es el mismo lienzo, detiene la secuencia y no pide nada más', async () => {
    const traffic = serve([segment(1, 5)]);
    const outside = vi.fn();
    const root = await ready(player([segment(1, 5)], false, 'stage'));
    document.addEventListener('keydown', outside);
    const stage = root.querySelector<HTMLElement>('[data-part="photo_stage"]');
    const canvas = root.querySelector('canvas');
    if (stage === null || canvas === null) throw new Error('Sin la foto.');
    // La foto va primero; los mandos, debajo.
    expect(
      stage.compareDocumentPosition(playButton(root)) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    fireEvent.click(
      within(root).getByRole('button', { name: text('episode_photo_panel.finding.enlarge') }),
    );
    const dialog = within(root).getByRole('dialog');
    expect(dialog.querySelector('canvas')).toBe(canvas);
    expect(playButton(root).textContent).toBe(text('episode_photo_panel.sequence.play'));
    expect(document.body.style.overflow).toBe('hidden');
    fireEvent.keyDown(document.activeElement ?? dialog, { key: 'Tab' });
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(await axe(root)).toHaveNoViolations();
    outside.mockClear();
    fireEvent.keyDown(document.activeElement ?? dialog, { key: 'Escape' });
    // Cierra la foto, no lo que hay debajo.
    expect(outside.mock.calls.every(([event]) => (event as Event).defaultPrevented)).toBe(true);
    expect(within(root).queryByRole('dialog')).toBeNull();
    expect(document.body.style.overflow).toBe('');
    expect(traffic.sequence).toHaveLength(1);
    expect(traffic.image).toEqual([]);
    document.removeEventListener('keydown', outside);
  });

  it('movimiento reducido: empieza en pausa (m_ignora_movimiento_reducido)', async () => {
    vi.stubGlobal(
      'matchMedia',
      vi.fn((query: string) => ({ matches: query === '(prefers-reduced-motion: reduce)' })),
    );
    serve([segment(1, 5)]);
    const root = await ready(player([segment(1, 5)]));
    expect(playButton(root).textContent).toBe(text('episode_photo_panel.sequence.play'));
    await seconds(3);
    expect(count(root)).toBe(photoText(1, 5));
  });

  it('foto sin imagen: su aviso en su posición y la reproducción la salta (m_no_salta_sin_imagen)', async () => {
    serve([segment(1, 5)], {
      changes: {
        1: { image_base64: null, image_absent_reason: 'frame_unavailable' },
        2: { image_base64: null, integrity_failed: true },
      },
    });
    const root = await ready(player([segment(1, 5)]));
    await seconds(1);
    expect(count(root)).toBe(photoText(4, 5));
    fireEvent.click(playButton(root));
    const previous = within(root).getByRole('button', {
      name: text('episode_photo_panel.finding.previous'),
    });
    fireEvent.click(previous);
    expect(count(root)).toBe(photoText(3, 5));
    expect(
      root.querySelector('[data-text-key="episode_photo_panel.sequence.integrity_failed"]')
        ?.textContent,
    ).toBe(text('episode_photo_panel.sequence.integrity_failed'));
    fireEvent.click(previous);
    expect(count(root)).toBe(photoText(2, 5));
    expect(root.querySelector('[data-part="absent_reason"]')?.textContent).toBe(
      label('image_absent_reason', 'frame_unavailable'),
    );
  });

  it('zona unipersonal: las horas como las entrega el servidor, marcadas como agregadas', async () => {
    const windowStart = new Date(START).toISOString();
    const one = segment(1, 3);
    serve([one], {
      aggregated: true,
      changes: {
        0: { frame_at: windowStart },
        1: { frame_at: windowStart },
        2: { frame_at: windowStart },
      },
    });
    const root = await ready(player([one], true));
    expect(root.querySelector('[data-part="photo_time"]')?.textContent).toBe('08:40');
    expect(
      root.querySelector('[data-part="photo_time_aggregated"]')?.getAttribute('data-text-key'),
    ).toBe('episode_photo_panel.aggregated');
  });

  it('accesibilidad: axe sin violaciones, botones con nombre y la posición en aria-live educada', async () => {
    serve([segment(1, 3), segment(2, 2)]);
    const root = await ready(player([segment(1, 3), segment(2, 2)]));
    expect(await axe(root)).toHaveNoViolations();
    // Cada botón tiene su nombre accesible del catálogo.
    for (const key of [
      'episode_photo_panel.finding.previous',
      'episode_photo_panel.sequence.pause',
      'episode_photo_panel.finding.next',
    ]) {
      expect(within(root).getByRole('button', { name: text(key) })).toBeDefined();
    }
    // En pausa la posición se anuncia en una región educada (reproduciendo, en silencio).
    fireEvent.click(playButton(root));
    await settle();
    expect(root.querySelector('[data-part="photo_position"]')?.getAttribute('aria-live')).toBe(
      'polite',
    );
    expect(root.querySelector('[data-part="overlay"]')?.getAttribute('data-text-key')).toBe(
      'media.episode_photo.blurred_automatically',
    );
  });

  it('sin permiso: el aviso del rol y ni la secuencia ni imágenes (m_secuencia_sin_permiso_pide)', async () => {
    const one = segment(1, 5);
    const traffic = serve([one]);
    const view = mount(
      <FindingEvidence
        detail={classificationDetail(one)}
        zone={null}
        timeZone={TIME_ZONE}
        canViewClips={false}
      />,
    );
    await settle();
    expect(
      view.container.querySelector('[data-text-key="episode_photo_panel.finding.no_permission"]')
        ?.textContent,
    ).toBe(text('episode_photo_panel.finding.no_permission'));
    await seconds(3);
    expect(traffic.sequence).toEqual([]);
    expect(traffic.image).toEqual([]);
    expect(view.container.querySelector('canvas')).toBeNull();
  });

  it('503 sin reintentos: la pila de UI-19 y «Volver a pedir las fotos» como gesto (m_secuencia_reintenta)', async () => {
    let failing = true;
    const traffic = serve([segment(1, 3)], {
      failure: () =>
        failing ? apiError('temporarily_unavailable', 503, { retryAfterSeconds: 2 }) : null,
    });
    const view = player([segment(1, 3)]);
    const again = await screen.findByRole(
      'button',
      { name: text('episode_photo_panel.sequence.request_again') },
      WAIT,
    );
    const codes = () =>
      [...view.container.querySelectorAll('li[data-code]')].map((item) =>
        item.getAttribute('data-code'),
      );
    expect(codes()).toEqual(['temporarily_unavailable']);
    // Sin reintentos automáticos: 20 s del reloj y sigue habiendo una sola petición.
    await seconds(20);
    expect(traffic.sequence).toHaveLength(1);
    failing = false;
    fireEvent.click(again);
    await ready(view);
    expect(traffic.sequence).toHaveLength(2);
    expect(count(view.container)).toBe(photoText(1, 3));
  });

  it('sin <img>, sin blob:, sin descarga, sin arrastre y sin menú contextual con el reproductor (m_img_src)', async () => {
    serve([segment(1, 3)]);
    const root = await ready(player([segment(1, 3)]));
    expect(root.querySelectorAll('img')).toHaveLength(0);
    expect(root.innerHTML.includes('blob:')).toBe(false);
    expect(root.querySelectorAll('[download]')).toHaveLength(0);
    expect(root.querySelectorAll('a')).toHaveLength(0);
    const canvas = root.querySelector('canvas');
    expect(canvas?.getAttribute('draggable')).toBe('false');
    const frame = root.querySelector('[data-part="photo_frame"]');
    if (frame === null) throw new Error('Sin el marco de la foto.');
    expect(fireEvent.contextMenu(frame)).toBe(false);
  });

  it('la posición se anuncia en pausa y en silencio mientras se reproduce', async () => {
    serve([segment(1, 3)]);
    const root = await ready(player([segment(1, 3)]));
    const live = () =>
      root.querySelector('[data-part="photo_position"]')?.getAttribute('aria-live');
    expect(live()).toBe('off');
    fireEvent.click(playButton(root));
    await settle();
    expect(live()).toBe('polite');
    fireEvent.click(
      within(root).getByRole('button', { name: text('episode_photo_panel.finding.next') }),
    );
    expect(live()).toBe('polite');
  });

  it('un tramo que ya no está muestra su aviso y la reproducción sigue con el siguiente', async () => {
    const segments = [segment(1, 2), segment(2, 2)];
    // El primer tramo responde not_found: la plataforma solo conoce el segundo.
    const traffic = serve([segments[1] ?? segment(2, 2)]);
    const view = player(segments);
    await screen.findByText(text('episode_photo_panel.finding.gone'), {}, WAIT);
    act(() => {
      clock.advance(0);
    });
    await ready(view);
    expect(traffic.sequence.map((entry) => entry.record)).toEqual([recordId(1), recordId(2)]);
    expect(view.container.querySelector('[data-part="segment_count"]')?.textContent).toBe(
      `${text('episode_photo_panel.sequence.segment')} 2 ${of()} 2`,
    );
    expect(playButton(view.container).getAttribute('data-playing')).toBe('true');
  });
});
