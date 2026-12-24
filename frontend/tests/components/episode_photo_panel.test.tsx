/**
 * La foto del hallazgo con el aspecto de SCR-06 (TASK-590; A-128; UI-26; BR-APP-58, 77): el panel
 * compartido en SCR-06 (`commissioning`) y en la clasificación, el detalle y la ficha de vida
 * (`finding`), con MSW, el transporte real y JPEG **sintéticos** generados aquí (nunca una foto
 * real, P3).
 *
 * MSW cuenta cada petición de imagen (cada una es una lectura auditada): la clasificación pide una
 * al montar, el detalle la del registro ancla, la ficha ninguna hasta «Ver foto», y el doble
 * montaje de `StrictMode` no repite ninguna. Las aserciones van por `data-part`, `data-text-key` y
 * textos exactos del catálogo; nunca por subcadena.
 *
 * Con más de una foto, el reproductor de TASK-624 pide la secuencia del tramo en **una** lectura
 * (`photo_sequence_player.test.tsx` prueba sus controles); aquí se comprueba que ninguna imagen se
 * pide aparte. Las pruebas que navegan empiezan en pausa (`prefers-reduced-motion`): la
 * clasificación usa el reloj del sistema y la reproducción no debe correr durante la prueba.
 *
 * Mutaciones con nombre que estas pruebas detectan (ver el PR): `m_aviso_de_puesta_en_marcha_en_hallazgo`,
 * `m_pide_al_montar_en_la_ficha`, `m_una_peticion_por_foto`, `m_img_src`, `m_sin_permiso_pide`,
 * `m_not_found_saca_de_la_pantalla`; de O-76, `duracion_total_como_tiempo_real`,
 * `inventa_el_tiempo_sin_dato`, `tramo_desconocido_en_la_ficha` y `uuid_antes_que_el_codigo`; de
 * O-77, `portada_por_posicion`; de A-153 (tiempo en zona), `m_total_del_tramo_con_tiempo_en_zona`,
 * `m_sin_marca_aproximada`, `m_reproductor_sin_tiempo_en_zona` y `m_revision_sin_tiempo_en_zona`;
 * de la ronda 2, `m_episodio_despues_del_tramo` (las filas del episodio entre las del tramo) y
 * `m_abierto_sin_hasta_ahora` (con `continues_open`, «sin la espera de cierre»).
 */
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { StrictMode, type ReactElement } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { axe } from 'vitest-axe';

import { BlurredEpisodePhoto } from '@/components/BlurredEpisodePhoto/BlurredEpisodePhoto';
import {
  EpisodePhotoPanel,
  type PanelPhoto,
} from '@/components/EpisodePhotoPanel/EpisodePhotoPanel';
import { PhotoKeeping, PhotosGone } from '@/components/EpisodePhotoPanel/PhotoKeeping';
import type { TimeInZone } from '@/components/EpisodePhotoPanel/TimeInZone';
import { formatDuration } from '@/texts/duration';
import { DetailView } from '@/pages/scr08/detail/DetailView';
import { Pair } from '@/pages/scr08/timeline/LifeSheet';
import { TimelineView } from '@/pages/scr08/timeline/TimelineView';
import { Photos } from '@/pages/scr13/metrics/review/Photos';
import { FindingEvidence } from '@/pages/scr09/classify/Evidence';
import { createPortConnection, createTransport, installTransport } from '@/ports/base';
import type { FindingPhoto } from '@/ports/findingPhotos';
import type { FindingDetail } from '@/ports/scr08Detail';
import type { FindingTimeline, TimelineMilestone } from '@/ports/scr08Timeline';
import { label } from '@/texts/labels';
import { text } from '@/texts';

import { apiError, mswPath } from '../msw/handlers';
import { server } from '../msw/server';
import { FakeClock } from '../support/fakeClock';
import { detail as detailFixture } from './scr08/detail_support';

const WAIT = { timeout: 10_000 };
const TEST_TIMEOUT = 30_000;
const TIME_ZONE = 'America/Bogota';
const FINDING = '0190a1b2-2222-7000-8000-000000000001';
const STANDARD = '0190a1b2-3333-7000-8000-000000000001';
const TITLE = 'Condición 4 · Persona en la zona de prueba';
const CAMERA = '0190a1b2-0000-7000-8000-000000000590';
const NOW = Date.parse('2026-11-23T15:00:00.000Z');
const START = Date.parse('2026-11-23T13:40:00.000Z');
const IMAGE_PATH = '/loop/findings/{finding_state_id}/photos/{photo_id}/image';
const SEQUENCE_PATH = '/loop/findings/{finding_state_id}/photos/sequence';
/** JPEG sintético mínimo (SOI + EOI) en base64: nunca una foto real (P3). */
const JPEG_BASE64 = '/9j/2Q==';

function photoId(index: number): string {
  return `0190a1b2-5900-7000-8000-${String(index).padStart(12, '0')}`;
}

/** Foto sintética del hallazgo: la `0` es el cuadro de mayor confianza; las demás, ráfaga cada 3 s. */
function photo(index: number, overrides: Partial<FindingPhoto> = {}): FindingPhoto {
  return {
    photo_id: photoId(index),
    photo_index: index,
    photo_role: index === 0 ? 'peak' : 'burst',
    segment_index: 0,
    classified_as: 'finding',
    camera_id: CAMERA,
    camera_code: 'CAM102',
    frame_at: new Date(START + 2_000 + index * 3_000).toISOString(),
    family: 'dwell',
    standard: { standard_id: STANDARD, version: 3, title_es: TITLE },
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
    ...overrides,
  };
}

function burst(count: number): FindingPhoto[] {
  // Llegan en el orden del servidor (cronológico, O-77): la consola no reordena.
  return Array.from({ length: count }, (_, index) => photo(index));
}

type DetailRecord = FindingDetail['records'][number];

function findingDetail(
  photosBySegment: readonly (readonly FindingPhoto[])[],
  changes: Partial<FindingDetail> = {},
): FindingDetail {
  const base = detailFixture();
  const [template] = base.records;
  if (template === undefined) throw new Error('Sin registro sintético.');
  const records: DetailRecord[] = photosBySegment.map((photos, segment) => ({
    ...template,
    record_id: `0190a1b2-4444-7000-8000-${String(segment + 1).padStart(12, '0')}`,
    chain_sequence: 7 + segment,
    segment_index: segment,
    clips: [],
    photos: [...photos],
  }));
  // El ancla es el primer tramo aunque llegue después (orden por tramo).
  return { ...base, finding_state_id: FINDING, records: records.reverse(), ...changes };
}

const NO_DETAILS: TimelineMilestone['details'] = {
  outcome: null,
  reason_category: null,
  reason_text: null,
  action_type: null,
  description: null,
  expected_outcome: null,
  assignee_display_name: null,
  due_at: null,
  performed_at: null,
  performed_by_role: null,
  verification_note: null,
  days_overdue: null,
  escalation_level: null,
  professional_license: null,
  root_cause_category: null,
  root_cause_statement: null,
  conclusion: null,
  from_state: null,
  compensatory_measure: null,
  review_due_at: null,
  review_note: null,
};

function milestone(
  index: number,
  kind: TimelineMilestone['kind'],
  photos: readonly FindingPhoto[],
): TimelineMilestone {
  return {
    kind,
    record_type: kind,
    record_id: `0190a1b2-7777-7000-8000-${String(index).padStart(12, '0')}`,
    chain_sequence: 100 + index,
    at: new Date(START + index * 60_000).toISOString(),
    elapsed_ms_since_previous: null,
    actor: null,
    details: NO_DETAILS,
    deadline: null,
    photos: [...photos],
    process: [],
    attachments: [],
  };
}

function timeline(milestones: TimelineMilestone[]): FindingTimeline {
  return {
    finding_state_id: FINDING,
    subject_kind: 'finding',
    plant_id: '0190a1b2-0000-7000-8000-000000000001',
    zone_id: '0190a1b2-1111-7000-8000-000000000001',
    family: 'dwell',
    lifecycle_state: 'open',
    occurred_at: '2026-01-01T12:00:00.000Z',
    time_aggregated: false,
    aggregation_window_minutes: null,
    truncated: false,
    trial: false,
    summary: {
      received_at: new Date(START).toISOString(),
      closed_at: null,
      business_days_to_close: null,
      every_day_counted: false,
      classification_met: null,
      action_met: null,
    },
    milestones,
  };
}

/** JPEG sintético mínimo (SOI + EOI): nunca una foto real (P3). */
function syntheticJpeg(): Uint8Array<ArrayBuffer> {
  return new Uint8Array([0xff, 0xd8, 0xff, 0xd9]);
}

interface Traffic {
  readonly image: { finding: string; photo: string }[];
  readonly sequence: { finding: string; record: string }[];
}

/** El registro sintético del tramo `segment` (0, 1…) de `findingDetail`. */
function recordOf(segment: number): string {
  return `0190a1b2-4444-7000-8000-${String(segment + 1).padStart(12, '0')}`;
}

/**
 * La plataforma simulada: la imagen de cada foto y, con `sequences`, la secuencia de cada registro
 * (TASK-621), con las horas agregadas si `aggregated`.
 */
function serve(
  image?: () => Response,
  sequences: Readonly<Record<string, readonly FindingPhoto[]>> = {},
  aggregated = false,
): Traffic {
  const traffic: Traffic = { image: [], sequence: [] };
  server.use(
    http.get(mswPath(SEQUENCE_PATH), ({ params, request }) => {
      const record = new URL(request.url).searchParams.get('record_id') ?? '';
      traffic.sequence.push({ finding: String(params.finding_state_id), record });
      const photos = sequences[record];
      if (photos === undefined) return apiError('not_found', 404);
      return HttpResponse.json({
        record_id: record,
        time_aggregated: aggregated,
        photos: photos.map((item) => ({
          photo_id: item.photo_id,
          photo_index: item.photo_index,
          photo_role: item.photo_role,
          camera_id: item.camera_id,
          frame_at: item.frame_at,
          width: item.width,
          height: item.height,
          sha256: null,
          image_base64: item.has_image ? JPEG_BASE64 : null,
          image_absent_reason: item.image_absent_reason,
          integrity_failed: false,
        })),
      });
    }),
    http.get(mswPath(IMAGE_PATH), ({ params }) => {
      traffic.image.push({
        finding: String(params.finding_state_id),
        photo: String(params.photo_id),
      });
      if (image !== undefined) return image();
      return new HttpResponse(syntheticJpeg(), {
        headers: { 'content-type': 'image/jpeg', 'cache-control': 'private, no-store' },
      });
    }),
  );
  return traffic;
}

const drawImage = vi.fn();
let clock: FakeClock;

beforeEach(() => {
  drawImage.mockReset();
  clock = new FakeClock(NOW);
  installTransport(
    createTransport({
      clock,
      connection: createPortConnection(clock),
      devLog: () => undefined,
    }),
  );
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(
    () => ({ drawImage }) as unknown as CanvasRenderingContext2D,
  );
  // jsdom no decodifica imágenes: el mapa de bits sintético tiene el tamaño declarado.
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

/** `prefers-reduced-motion`: el reproductor empieza en pausa (la prueba navega a mano). */
function reducedMotion(): void {
  vi.stubGlobal(
    'matchMedia',
    vi.fn((query: string) => ({ matches: query === '(prefers-reduced-motion: reduce)' })),
  );
}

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

function classify(detail: FindingDetail, canView = true) {
  return mount(
    <FindingEvidence detail={detail} zone={null} timeZone={TIME_ZONE} canViewClips={canView} />,
  );
}

function openDetail(detail: FindingDetail, canView = true) {
  return mount(
    <DetailView
      detail={detail}
      zone={null}
      timeZone={TIME_ZONE}
      now={{ kind: 'hidden' }}
      records={{ kind: 'ready', records: [] }}
      clock={clock}
      canViewClips={canView}
      rootCauseHref={null}
    />,
  );
}

function openTimeline(value: FindingTimeline, canView = true) {
  return mount(
    <TimelineView
      timeline={value}
      timeZone={TIME_ZONE}
      canViewPhoto={canView}
      canReadAttachments={false}
      clock={clock}
    />,
  );
}

const ALT_PEAK = () => text('episode_photo_panel.finding.alt_peak');
const SHOW = () => text('episode_photo_panel.finding.show');

function blocks(container: HTMLElement): HTMLElement[] {
  return [...container.querySelectorAll<HTMLElement>('[data-part="finding_photo"]')];
}

function fail(): never {
  throw new Error('Falta el elemento esperado.');
}

function must<T>(value: T | null | undefined): T {
  return value ?? fail();
}

/** El primer bloque de la foto del hallazgo. */
function first(container: HTMLElement): HTMLElement {
  return blocks(container)[0] ?? fail();
}

function parts(panel: Element): (string | null)[] {
  return [...panel.querySelectorAll('[data-part^="fact_"]')].map((row) =>
    row.getAttribute('data-part'),
  );
}

function keys(panel: Element): (string | null)[] {
  return [...panel.querySelectorAll('[data-part^="fact_"] > dt')].map((name) =>
    name.getAttribute('data-text-key'),
  );
}

function byKey(root: ParentNode, key: string): Element | null {
  return root.querySelector(`[data-text-key="${key}"]`);
}

function noticeCodes(root: ParentNode): (string | null)[] {
  return [...root.querySelectorAll('li[data-code]')].map((item) => item.getAttribute('data-code'));
}

const FINDING_ROWS = [
  'fact_frame_at',
  'fact_camera',
  'fact_classified_as',
  'fact_family',
  'fact_standard',
  'fact_max_confidence',
  'fact_segment',
  'fact_condition_duration',
  'fact_duration',
  'fact_started_at',
  'fact_ended_at',
  'fact_received_at',
  'fact_photo',
];

describe('panel compartido', { timeout: TEST_TIMEOUT }, () => {
  function commissioningPhoto(): PanelPhoto {
    return { ...photo(0), expires_at: new Date(START + 30 * 86_400_000).toISOString() };
  }

  it('SCR-06 (commissioning): las 13 filas, sin la duración de la condición, que la sombra no trae', () => {
    const view = render(
      <EpisodePhotoPanel
        mode="commissioning"
        photo={commissioningPhoto()}
        segment={1}
        durationMs={4_000}
        conditionMs={null}
        instant={(value) => <time dateTime={value}>{value}</time>}
        media={<p>foto</p>}
      />,
    );
    const panel = view.container.querySelector('[data-part="episode_photo_panel"]');
    expect(panel).not.toBeNull();
    expect(keys(must(panel))).toEqual([
      'episode_photo_panel.frame_at',
      'episode_photo_panel.camera',
      'episode_photo_panel.would_have_been',
      'episode_photo_panel.family',
      'episode_photo_panel.standard',
      'episode_photo_panel.max_confidence',
      'episode_photo_panel.segment',
      'episode_photo_panel.duration',
      'episode_photo_panel.started_at',
      'episode_photo_panel.ended_at',
      'episode_photo_panel.received_at',
      'episode_photo_panel.expires_at',
      'episode_photo_panel.photo',
    ]);
    expect([...view.container.querySelectorAll('dt')].map((name) => name.textContent)).toEqual([
      'Hora del cuadro',
      'Cámara',
      'Habría sido',
      'Familia',
      'Estándar',
      'Confianza máxima',
      'Tramo del episodio',
      'Duración total del tramo',
      'Inicio del tramo',
      'Cierre del tramo',
      'Recibido en la plataforma',
      'Vencimiento',
      'Foto',
    ]);
    expect(screen.getByRole('region', { name: text('episode_photo_panel.facts') })).toBeDefined();
  });

  it('finding: «Clasificado como», sin vencimiento entre los datos: se dice aparte y a la vista', () => {
    const view = render(
      <EpisodePhotoPanel
        mode="finding"
        segment={1}
        durationMs={64_000}
        conditionMs={34_000}
        instant={(value) => <time dateTime={value}>{value}</time>}
        media={<p>foto</p>}
        photo={photo(0)}
      />,
    );
    expect(parts(view.container)).toEqual(FINDING_ROWS);
    expect(
      within(view.container).getByText(label('record_kind', 'finding'), {
        selector: '[data-part="fact_classified_as"] dd',
      }),
    ).toBeDefined();
  });

  describe('hasta cuándo se conservan (R-3)', () => {
    const STAYS = 'El caso, la respuesta y la firma no se borran.';

    it.each([
      ['confirmed', '2031-12-17', 'Estas fotos se conservan hasta el 17 de diciembre de 2031.'],
      ['unanswered', '2031-12-17', 'Estas fotos se conservan hasta el 17 de diciembre de 2031.'],
      ['not_confirmed', '2027-01-01', 'Estas fotos se conservan hasta el 1 de enero de 2027.'],
      ['while_open', null, 'Estas fotos se conservan hasta que se cierre el caso.'],
      ['unknown', null, 'Estas fotos se conservan sin fecha de borrado.'],
    ] as const)('%s: el día que da el servidor, por qué y qué queda', (rule, until, said) => {
      const view = render(<PhotoKeeping photo={{ kept_until: until, kept_rule: rule }} />);
      const [when, why] = [...view.container.querySelectorAll('p')].map((p) => p.textContent);
      expect(when).toBe(said);
      expect(why).toBe(`${text(`episode_photo_panel.keeping.why.${rule}`)} ${STAYS}`);
    });

    it.each([
      ['un día ilegible', 'mañana', 'confirmed'],
      ['una regla que no conoce', '2031-12-17', 'otra_regla'],
    ])('m_fecha_inventada: %s se dice sin fecha', (_case, until, rule) => {
      const view = render(<PhotoKeeping photo={{ kept_until: until, kept_rule: rule } as never} />);
      expect(view.container.querySelector('p')?.textContent).toBe(
        'Estas fotos se conservan sin fecha de borrado.',
      );
    });

    it('borradas: cuándo, en la hora de la planta, por qué y qué queda', () => {
      const view = render(
        <PhotosGone deletedAt="2028-01-04T04:00:00.000Z" timeZone="America/Bogota" />,
      );
      expect(view.container.textContent).toContain('Las fotos se borraron el');
      // Las 04:00 UTC del 4 son, en la planta, la noche del 3.
      expect(view.container.querySelector('time')?.textContent).toMatch(/\b0?3\b/);
      expect(view.container.textContent).toContain(STAYS);
    });

    it('m_borrada_hoy: sin constancia del borrado dice «se borrarán», sin fecha', () => {
      const view = render(<PhotosGone deletedAt={null} timeZone="America/Bogota" />);
      expect(view.container.textContent).toContain('se borrarán en el próximo borrado diario');
      expect(view.container.querySelector('time')).toBeNull();
      expect(view.container.textContent).not.toContain('se borraron');
    });
  });

  describe('tiempo real, duración total y nombres (O-76)', () => {
    function facts(changes: Partial<FindingPhoto>, segment: number | null = 1) {
      const shown = photo(0, changes);
      const view = render(
        <EpisodePhotoPanel
          mode="finding"
          photo={shown}
          segment={segment}
          durationMs={shown.episode_duration_ms}
          conditionMs={shown.condition_duration_ms}
          instant={(value) => <time dateTime={value}>{value}</time>}
          media={<p>foto</p>}
        />,
      );
      return new Map(
        [...view.container.querySelectorAll('[data-part^="fact_"]')].map((row) => [
          row.querySelector('dt')?.textContent ?? '',
          row.querySelector('dd')?.textContent ?? '',
        ]),
      );
    }
    /** El caso del ensayo del 11-12: 1,4 s en la zona y 30 s de espera antes de cerrar. */
    const REAL = {
      episode_duration_ms: 31_500,
      condition_duration_ms: 1_400,
      ended_at: '2026-11-23T13:40:31.500Z',
    };

    it('primero el tiempo real (1,4 s) y después el total (31,5 s) con su aclaración', () => {
      const rows = facts(REAL);
      expect(rows.get('Duración de la condición')).toBe(
        `${formatDuration(1400) ?? ''} · tiempo real en la zona con la condición`,
      );
      expect(rows.get('Duración total del tramo')).toBe(
        `${formatDuration(31_500) ?? ''} · puede incluir la espera antes de cerrar`,
      );
      const names = [...rows.keys()];
      expect(names.indexOf('Duración de la condición')).toBeLessThan(
        names.indexOf('Duración total del tramo'),
      );
      expect(rows.get('Cierre del tramo')).toBe(
        '2026-11-23T13:40:31.500Z · no es la salida de la persona',
      );
    });

    it('sin el dato de la condición, solo el total con su aclaración: nada inventado', () => {
      const rows = facts({ ...REAL, condition_duration_ms: null });
      expect(rows.has('Duración de la condición')).toBe(false);
      expect(rows.get('Duración total del tramo')).toBe(
        `${formatDuration(31_500) ?? ''} · puede incluir la espera antes de cerrar`,
      );
      cleanup();
      // Cero es un dato, no su ausencia.
      expect(facts({ ...REAL, condition_duration_ms: 0 }).get('Duración de la condición')).toBe(
        `${formatDuration(0) ?? ''} · tiempo real en la zona con la condición`,
      );
    });

    it('la cámara por su código y la condición por su título; si no se conocen, lo de antes', () => {
      const rows = facts(REAL);
      expect(rows.get('Cámara')).toBe('CAM102');
      expect(rows.get('Estándar')).toBe(`${TITLE} · Versión 3`);
      cleanup();
      const unknown = facts({
        camera_code: null,
        standard: { standard_id: STANDARD, version: 3, title_es: null },
      });
      expect(unknown.get('Cámara')).toBe(CAMERA);
      expect(unknown.get('Estándar')).toBe('Versión 3');
      cleanup();
      expect(facts({ camera_code: null, camera_id: null }).get('Cámara')).toBe(
        text('episode_photo_panel.no_camera'),
      );
    });

    it('sin el número del tramo no hay fila «Desconocido»', () => {
      const rows = facts(REAL, null);
      expect(rows.has('Tramo del episodio')).toBe(false);
      expect([...rows.values()]).not.toContain(text('common.unknown'));
    });
  });

  it('UI-26 en el hallazgo: sin el aviso de puesta en marcha y con la superposición', async () => {
    const requestImage = vi.fn(() =>
      Promise.resolve(new Blob([syntheticJpeg()], { type: 'image/jpeg' })),
    );
    render(
      <BlurredEpisodePhoto
        photoId={photoId(0)}
        hasImage
        absentReason={null}
        alt={ALT_PEAK()}
        notice="finding"
        requestImage={requestImage}
      />,
    );
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    expect(byKey(document, 'media.episode_photo.commissioning_notice')).toBeNull();
    const overlay = byKey(document, 'media.episode_photo.blurred_automatically');
    expect(overlay?.textContent).toBe(text('media.episode_photo.blurred_automatically'));
  });
});

describe('clasificación (SCR-09)', { timeout: TEST_TIMEOUT }, () => {
  it('el panel arriba con la foto 0 del ancla: una petición al montar y ninguna más', async () => {
    const traffic = serve();
    // Un solo tramo con una sola foto: la imagen sola, como en TASK-590 (más fotos: el reproductor).
    const view = classify(findingDetail([[photo(0)]]));
    const canvas = await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    expect(canvas.tagName).toBe('CANVAS');
    await settle();
    expect(traffic.image).toEqual([{ finding: FINDING, photo: photoId(0) }]);
    const block = first(view.container);
    expect(block).toBeDefined();
    // Arriba: antes del resumen del hallazgo.
    const summary = view.container.querySelector('[data-part="finding_evidence"]');
    expect(
      block.compareDocumentPosition(summary as Node) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(parts(block)).toEqual(FINDING_ROWS);
    // Sin aviso de puesta en marcha (m_aviso_de_puesta_en_marcha_en_hallazgo).
    expect(byKey(view.container, 'media.episode_photo.commissioning_notice')).toBeNull();
    expect(byKey(view.container, 'media.episode_photo.blurred_automatically')).not.toBeNull();
    // Enfocar la ventana no vuelve a pedirla.
    act(() => {
      window.dispatchEvent(new Event('focus'));
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await settle();
    expect(traffic.image).toHaveLength(1);
  });

  it('con ráfaga, una lectura de la secuencia al montar y ninguna imagen aparte (m_una_peticion_por_foto)', async () => {
    reducedMotion();
    const traffic = serve(undefined, { [recordOf(0)]: burst(3) });
    const view = classify(findingDetail([burst(3)]));
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    await settle();
    expect(traffic.sequence).toEqual([{ finding: FINDING, record: recordOf(0) }]);
    const block = first(view.container);
    const navigation = within(block).getByRole('toolbar', {
      name: text('episode_photo_panel.finding.navigation'),
    });
    expect(navigation.querySelector('[data-part="photo_count"]')?.textContent).toBe(
      `${text('episode_photo_panel.finding.position')} 1 ${text('episode_photo_panel.finding.of')} 3`,
    );
    fireEvent.click(
      within(navigation).getByRole('button', { name: text('episode_photo_panel.finding.next') }),
    );
    await screen.findByRole('img', { name: text('episode_photo_panel.finding.alt_burst') }, WAIT);
    await settle();
    expect(traffic.image).toEqual([]);
    expect(traffic.sequence).toHaveLength(1);
  });

  it('sin evidence.read: el aviso del rol y ninguna petición (m_sin_permiso_pide)', async () => {
    const traffic = serve();
    const view = classify(findingDetail([[photo(0)]]), false);
    const block = first(view.container);
    const notice = byKey(block, 'episode_photo_panel.finding.no_permission');
    expect(notice?.textContent).toBe(text('episode_photo_panel.finding.no_permission'));
    // Los metadatos sí (findings.read).
    expect(parts(block)).toEqual(FINDING_ROWS);
    await settle();
    expect(traffic.image).toEqual([]);
    expect(view.container.querySelector('canvas')).toBeNull();
  });

  it('sin <img>, sin blob:, sin descarga, sin arrastre y sin menú contextual (m_img_src)', async () => {
    serve();
    const view = classify(findingDetail([[photo(0)]]));
    const canvas = await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    expect(view.container.querySelectorAll('img')).toHaveLength(0);
    expect(view.container.innerHTML.includes('blob:')).toBe(false);
    expect(view.container.querySelectorAll('[download]')).toHaveLength(0);
    const block = first(view.container);
    expect(block.querySelectorAll('a')).toHaveLength(0);
    expect(canvas.getAttribute('draggable')).toBe('false');
    const frame = block.querySelector('[data-part="photo_frame"]');
    expect(fireEvent.contextMenu(must(frame))).toBe(false);
  });

  it('sin fotos en el registro: el aviso en el bloque y ninguna petición', async () => {
    const traffic = serve();
    const view = classify(findingDetail([[]]));
    const block = first(view.container);
    expect(byKey(block, 'episode_photo_panel.finding.none')?.textContent).toBe(
      text('episode_photo_panel.finding.none'),
    );
    await settle();
    expect(traffic.image).toEqual([]);
  });

  it('foto sin imagen: el motivo etiquetado y ninguna petición', async () => {
    const traffic = serve();
    classify(
      findingDetail([
        [photo(0, { has_image: false, image_absent_reason: 'disk_pressure', frame_at: null })],
      ]),
    );
    expect(
      await screen.findByText(
        label('image_absent_reason', 'disk_pressure'),
        { selector: 'figure [data-part="absent_reason"]' },
        WAIT,
      ),
    ).toBeDefined();
    await settle();
    expect(traffic.image).toEqual([]);
  });

  it('not_found de la imagen: «La foto ya no está disponible» y el hallazgo sigue (m_not_found_saca_de_la_pantalla)', async () => {
    const traffic = serve(() => apiError('not_found', 404));
    const view = classify(findingDetail([[photo(0)]]));
    const gone = await screen.findByText(text('episode_photo_panel.finding.gone'), {}, WAIT);
    expect(gone.getAttribute('data-text-key')).toBe('episode_photo_panel.finding.gone');
    expect(view.container.querySelector('[data-part="finding_evidence"]')).not.toBeNull();
    expect(view.container.querySelector('[data-part="episode_signals"]')).not.toBeNull();
    expect(
      screen.queryByRole('heading', { level: 1, name: text('errors.not_available_in_scope') }),
    ).toBeNull();
    expect(traffic.image).toHaveLength(1);
  });

  it('error transitorio: la pila de UI-19 y «Volver a pedir la imagen» como gesto', async () => {
    let fail = true;
    const traffic = serve(() =>
      fail
        ? apiError('temporarily_unavailable', 503, { retryAfterSeconds: 2 })
        : new HttpResponse(syntheticJpeg(), { headers: { 'content-type': 'image/jpeg' } }),
    );
    const view = classify(findingDetail([[photo(0)]]));
    const again = await screen.findByRole(
      'button',
      { name: text('media.episode_photo.request_again') },
      WAIT,
    );
    const block = first(view.container);
    expect(noticeCodes(block)).toEqual(['temporarily_unavailable']);
    // Sin reintentos automáticos.
    for (let second = 0; second < 20; second += 1) {
      act(() => {
        clock.advance(1_000);
      });
      await settle();
    }
    expect(traffic.image).toHaveLength(1);
    fail = false;
    fireEvent.click(again);
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    expect(traffic.image).toHaveLength(2);
  });

  it('fase 2: 21 fotos (0 peak y 20 burst cada 3 s) en una sola lectura de la secuencia', async () => {
    reducedMotion();
    const traffic = serve(undefined, { [recordOf(0)]: burst(21) });
    const view = classify(findingDetail([burst(21)]));
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    const block = first(view.container);
    const navigation = within(block).getByRole('toolbar', {
      name: text('episode_photo_panel.finding.navigation'),
    });
    const count = () => navigation.querySelector('[data-part="photo_count"]')?.textContent;
    const time = () => navigation.querySelector('[data-part="photo_time"]')?.textContent;
    const role = () =>
      navigation.querySelector('[data-part="photo_role"]')?.getAttribute('data-text-key');
    const of = text('episode_photo_panel.finding.of');
    const position = text('episode_photo_panel.finding.position');
    expect(count()).toBe(`${position} 1 ${of} 21`);
    // 13:40:02 UTC es 08:40:02 en Bogotá (UTC−05:00).
    expect(time()).toBe('08:40:02');
    expect(role()).toBe('episode_photo_panel.finding.role_peak');
    const previous = within(navigation).getByRole('button', {
      name: text('episode_photo_panel.finding.previous'),
    });
    expect((previous as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(
      within(navigation).getByRole('button', { name: text('episode_photo_panel.finding.next') }),
    );
    expect(count()).toBe(`${position} 2 ${of} 21`);
    expect(time()).toBe('08:40:05');
    expect(role()).toBe('episode_photo_panel.finding.role_burst');
    await settle();
    expect(traffic.image).toEqual([]);
    expect(traffic.sequence).toHaveLength(1);
  });

  it('con una sola foto no hay navegación', async () => {
    serve();
    const view = classify(findingDetail([[photo(0)]]));
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    expect(view.container.querySelector('[data-part="photo_navigation"]')).toBeNull();
  });

  it('zona unipersonal: las horas con la marca de agregada, también la de cada foto', async () => {
    reducedMotion();
    serve(undefined, { [recordOf(0)]: burst(2) }, true);
    const view = classify(findingDetail([burst(2)], { time_aggregated: true }));
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    const block = first(view.container);
    // La hora de la foto, marcada como aproximada y sin segundos, que no tiene (BR-LAZ-06).
    // m_segundos_aproximados.
    expect(block.querySelector('[data-part="photo_time"]')?.textContent).toBe('08:40');
    expect(block.querySelector('[data-part="fact_received_at"] time')?.textContent).toMatch(
      /^\d\d\/\d\d\/\d{4}, \d\d:\d\d$/,
    );
    expect(
      block.querySelector('[data-part="photo_time_aggregated"]')?.getAttribute('data-text-key'),
    ).toBe('episode_photo_panel.aggregated');
    const marked = block.querySelectorAll(
      '[data-part="fact_received_at"] [data-text-key="episode_photo_panel.aggregated"]',
    );
    expect(marked).toHaveLength(1);
  });

  it('axe sin violaciones', async () => {
    reducedMotion();
    serve(undefined, { [recordOf(0)]: burst(2) });
    const view = classify(findingDetail([burst(2)]));
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    expect(await axe(view.container)).toHaveNoViolations();
  });
});

describe('detalle (SCR-08)', { timeout: TEST_TIMEOUT }, () => {
  it('el ancla pide al montar; los demás tramos, solo con «Ver foto»', async () => {
    const traffic = serve();
    const view = openDetail(findingDetail([[photo(0)], [photo(0, { photo_id: photoId(50) })]]));
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    await settle();
    expect(traffic.image.map((entry) => entry.photo)).toEqual([photoId(0)]);
    const found = blocks(view.container);
    expect(found).toHaveLength(2);
    for (const block of found) expect(parts(block)).toEqual(FINDING_ROWS);
    // Los registros llegan en orden inverso: el ancla (tramo 1) es el segundo de la lista.
    const later = found[0] ?? fail();
    fireEvent.click(within(later).getByRole('button', { name: SHOW() }));
    await settle();
    await screen.findAllByRole('img', { name: ALT_PEAK() }, WAIT);
    expect(traffic.image.map((entry) => entry.photo)).toEqual([photoId(0), photoId(50)]);
    expect(byKey(view.container, 'media.episode_photo.commissioning_notice')).toBeNull();
  });

  it('el tramo se numera como el registro («Registro 2» → 2)', () => {
    serve();
    const view = openDetail(findingDetail([[photo(0)], [photo(0, { photo_id: photoId(50) })]]));
    const values = blocks(view.container).map(
      (block) => block.querySelector('[data-part="fact_segment"] dd')?.textContent,
    );
    expect(values).toEqual(['2', '1']);
  });

  it('axe sin violaciones', async () => {
    serve();
    const view = openDetail(findingDetail([[photo(0)], [photo(0, { photo_id: photoId(50) })]]));
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    expect(await axe(view.container)).toHaveNoViolations();
  });
});

describe('ficha de vida (SCR-08)', { timeout: TEST_TIMEOUT }, () => {
  function cycle(): FindingTimeline {
    return timeline([
      milestone(1, 'finding_received', [photo(0)]),
      milestone(2, 'late_segment_attached', [
        photo(0, { photo_id: photoId(60), segment_index: 1 }),
      ]),
      milestone(3, 'classification', []),
    ]);
  }

  it('ninguna petición al montar y una por «Ver foto» (m_pide_al_montar_en_la_ficha)', async () => {
    const traffic = serve();
    const view = openTimeline(cycle());
    await settle();
    expect(traffic.image).toEqual([]);
    const found = blocks(view.container);
    // «Hallazgo recibido» y el tramo tardío; la clasificación no lleva foto.
    expect(found).toHaveLength(2);
    for (const block of found) {
      expect(block.querySelector('[data-part="episode_photo_panel"]')).toBeNull();
      const show = within(block).getByRole('button', { name: SHOW() });
      expect(show.getAttribute('aria-expanded')).toBe('false');
    }
    const received = found[0] ?? fail();
    fireEvent.click(within(received).getByRole('button', { name: SHOW() }));
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    await settle();
    expect(traffic.image.map((entry) => entry.photo)).toEqual([photoId(0)]);
    expect(parts(received)).toEqual(FINDING_ROWS);
    // El tiempo con la condición y el total, cada uno con su dato (O-76).
    expect(
      ['condition_duration', 'duration'].map(
        (part) => received.querySelector(`[data-part="fact_${part}"] dd`)?.firstChild?.textContent,
      ),
    ).toEqual([formatDuration(34_000), formatDuration(64_000)]);
    // El tramo de cada hito, como se numera en el detalle (salía «Desconocido»: O-76).
    fireEvent.click(within(found[1] ?? fail()).getByRole('button', { name: SHOW() }));
    await settle();
    expect(
      found.map((block) => block.querySelector('[data-part="fact_segment"] dd')?.textContent),
    ).toEqual(['1', '2']);
  });

  it('la portada es la de mayor confianza esté donde esté, no la primera (portada_por_posicion)', () => {
    const traffic = serve();
    // La peak se tomó la tercera: el servidor la manda en su sitio.
    const photos = [
      photo(1, { frame_at: '2026-11-23T13:40:00.326Z' }),
      photo(2, { frame_at: '2026-11-23T13:40:14.427Z' }),
      photo(0, { frame_at: '2026-11-23T13:40:14.579Z', max_confidence: 0.97 }),
    ];
    const view = openTimeline(timeline([milestone(1, 'finding_received', photos)]), false);
    const received = first(view.container);
    fireEvent.click(
      within(received).getByRole('button', { name: text('episode_photo_panel.sequence.show') }),
    );
    // Sin reproductor (sin permiso), los datos son los de la portada.
    expect(
      received.querySelector('[data-part="fact_frame_at"] time')?.getAttribute('datetime'),
    ).toBe('2026-11-23T13:40:14.579Z');
    expect(traffic.image).toEqual([]);
  });

  it('sin evidence.read: al abrir, el aviso del rol y ninguna petición', async () => {
    const traffic = serve();
    const view = openTimeline(cycle(), false);
    const received = first(view.container);
    fireEvent.click(within(received).getByRole('button', { name: SHOW() }));
    expect(byKey(received, 'episode_photo_panel.finding.no_permission')).not.toBeNull();
    await settle();
    expect(traffic.image).toEqual([]);
  });

  it('«Hallazgo recibido» sin fotos: el aviso, sin botón', () => {
    serve();
    const view = openTimeline(timeline([milestone(1, 'finding_received', [])]));
    const received = first(view.container);
    expect(byKey(received, 'episode_photo_panel.finding.none')).not.toBeNull();
    expect(within(received).queryByRole('button', { name: SHOW() })).toBeNull();
  });

  it('axe sin violaciones, plegada y abierta', async () => {
    serve();
    const view = openTimeline(cycle());
    expect(await axe(view.container)).toHaveNoViolations();
    const received = first(view.container);
    fireEvent.click(within(received).getByRole('button', { name: SHOW() }));
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('el mismo botón abre y repliega sin perder el foco ni volver a pedir la imagen', async () => {
    const traffic = serve();
    const view = openTimeline(cycle());
    const received = first(view.container);
    const toggle = within(received).getByRole('button', { name: SHOW() });
    toggle.focus();
    fireEvent.click(toggle);
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    await settle();
    // El botón sigue montado (el foco no se pierde) y ahora repliega.
    expect(toggle.isConnected).toBe(true);
    expect(document.activeElement).toBe(toggle);
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(toggle.textContent).toBe(text('episode_photo_panel.finding.hide'));
    fireEvent.click(toggle);
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(toggle.textContent).toBe(SHOW());
    expect(received.querySelector('[data-part="photo_fold"]')?.hasAttribute('hidden')).toBe(true);
    fireEvent.click(toggle);
    await settle();
    expect(received.querySelector('[data-part="photo_fold"]')?.hasAttribute('hidden')).toBe(false);
    expect(traffic.image.map((entry) => entry.photo)).toEqual([photoId(0)]);
  });
});

describe('«Ver foto» de un tramo sin ancla (SCR-08)', { timeout: TEST_TIMEOUT }, () => {
  it('al pulsarlo, el foco pasa a la zona de la foto y no al documento', async () => {
    serve();
    const view = openDetail(findingDetail([[photo(0)], [photo(0, { photo_id: photoId(50) })]]));
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    const later = blocks(view.container)[0] ?? fail();
    fireEvent.click(within(later).getByRole('button', { name: SHOW() }));
    await settle();
    expect(document.activeElement).toBe(later.querySelector('[data-part="photo_media"]'));
  });
});

describe(
  'la hoja de vida pide las fotos al abrir, como los cuatro pasos (A-141)',
  { timeout: TEST_TIMEOUT },
  () => {
    const EPISODE = burst(3);
    const RECEIVED = milestone(1, 'finding_received', EPISODE);
    const sheet = (canView = true) =>
      mount(
        <Pair
          timeline={timeline([RECEIVED, milestone(2, 'classification', [])])}
          timeZone={TIME_ZONE}
          canViewPhoto={canView}
          canReadAttachments={false}
          exposureMs={null}
          clock={clock}
        />,
      );
    const steps = () =>
      mount(
        <Photos
          detail={findingDetail([EPISODE])}
          timeZone={TIME_ZONE}
          permissions={['evidence.read']}
        />,
      );

    it('m_hoja_fotos_al_abrir: la secuencia llega al abrir, se reproduce y los datos siguen plegados', async () => {
      reducedMotion();
      const traffic = serve(undefined, { [RECEIVED.record_id]: EPISODE });
      const view = sheet();
      // Sin tocar nada: el reproductor, con su «Reproducir».
      await screen.findByRole('button', { name: text('episode_photo_panel.sequence.play') }, WAIT);
      await settle();
      expect(traffic.sequence).toEqual([{ finding: FINDING, record: RECEIVED.record_id }]);
      expect(traffic.image).toEqual([]);
      expect(
        screen.queryByRole('button', { name: text('episode_photo_panel.sequence.show') }),
      ).toBeNull();
      // «Datos del episodio», plegado como en los cuatro pasos.
      for (const facts of view.container.querySelectorAll<HTMLDetailsElement>(
        '[data-part="what_happened"] details',
      ))
        expect(facts.open).toBe(false);
      // Ni el paso del tiempo ni volver a pintar piden otra vez.
      for (let minute = 0; minute < 5; minute += 1) {
        await act(async () => {
          clock.advance(60_000);
          await Promise.resolve();
        });
      }
      await settle();
      expect(traffic.sequence).toHaveLength(1);
    });

    it('m_auditoria_igual: abrir la hoja pide a las fotos lo mismo que abrir los cuatro pasos', async () => {
      reducedMotion();
      // Cada lectura de fotos deja una entrada de auditoría: se cuentan las de cada pantalla.
      const inSteps = serve(undefined, { [recordOf(0)]: EPISODE });
      const first = steps();
      await screen.findByRole('button', { name: text('episode_photo_panel.sequence.play') }, WAIT);
      await settle();
      first.unmount();
      const inSheet = serve(undefined, { [RECEIVED.record_id]: EPISODE });
      sheet();
      await screen.findByRole('button', { name: text('episode_photo_panel.sequence.play') }, WAIT);
      await settle();
      // Una lectura de la secuencia del primer tramo en cada una, ninguna imagen suelta. La lectura
      // de la pantalla (la ficha o el detalle) es una en cada una (`timeline.test.tsx`).
      expect(inSteps.sequence).toHaveLength(1);
      expect(inSheet.sequence).toHaveLength(inSteps.sequence.length);
      expect(inSheet.image).toHaveLength(inSteps.image.length);
    });

    it('sin evidence.read: el aviso del rol y ninguna petición, como hoy', async () => {
      const traffic = serve(undefined, { [RECEIVED.record_id]: EPISODE });
      sheet(false);
      await screen.findByText(text('episode_photo_panel.finding.no_permission'), {}, WAIT);
      await settle();
      expect(traffic.sequence).toEqual([]);
      expect(traffic.image).toEqual([]);
    });
  },
);

describe('tiempo en zona del episodio (A-153)', { timeout: TEST_TIMEOUT }, () => {
  /** Episodio sintético: 42 s en la zona y 30 s de espera antes del cierre. */
  const ENTERED = '2026-11-23T13:40:00.000Z';
  const LAST_SEEN = '2026-11-23T13:40:42.000Z';
  const CLOSED = '2026-11-23T13:41:12.000Z';
  const IN_ZONE: TimeInZone = {
    enteredAt: ENTERED,
    lastSeenAt: LAST_SEEN,
    ms: 42_000,
    approximate: false,
    continues: false,
  };
  const EPISODE: NonNullable<FindingDetail['episode']> = {
    episode_id: '0190a1b2-1530-7000-8000-000000000001',
    segment_record_ids: [recordOf(0)],
    segment_count: 1,
    expected_segment_count: 1,
    missing_segment_indexes: [],
    started_at: ENTERED,
    ended_at: CLOSED,
    total_episode_duration_ms: 72_000,
    total_condition_duration_ms: 12_500,
    continues_open: false,
    entered_at: ENTERED,
    last_seen_at: LAST_SEEN,
    time_in_zone_ms: 42_000,
    time_in_zone_approximate: false,
  };
  const IN_ZONE_ROWS = [
    'fact_frame_at',
    'fact_camera',
    'fact_classified_as',
    'fact_family',
    'fact_standard',
    'fact_max_confidence',
    'fact_entered_at',
    'fact_last_seen_at',
    'fact_time_in_zone',
    'fact_segment',
    'fact_condition_duration',
    'fact_started_at',
    'fact_ended_at',
    'fact_received_at',
    'fact_photo',
  ];
  const exact = () =>
    `${formatDuration(42_000) ?? fail()} · ${text('episode_photo_panel.time_in_zone_hint')}`;
  const approximate = () =>
    `${text('episode_photo_panel.approximate_mark')} ${formatDuration(42_000) ?? fail()} · ${text(
      'episode_photo_panel.time_in_zone_approximate',
    )}`;

  function panel(inZone: TimeInZone | null) {
    const shown = photo(0, { episode_duration_ms: 72_000, condition_duration_ms: 12_500 });
    return render(
      <EpisodePhotoPanel
        mode="finding"
        photo={shown}
        segment={1}
        durationMs={shown.episode_duration_ms}
        conditionMs={shown.condition_duration_ms}
        inZone={inZone}
        instant={(value) => <time dateTime={value}>{value}</time>}
        media={<p>foto</p>}
      />,
    );
  }

  function value(root: ParentNode, part: string): Element {
    return root.querySelector(`[data-part="fact_${part}"] dd`) ?? fail();
  }

  it('entró, última vez vista y tiempo en zona; la condición aparte y sin la total (m_total_del_tramo_con_tiempo_en_zona)', () => {
    const view = panel(IN_ZONE);
    const facts = view.container.querySelector('[data-part="episode_photo_panel"]') ?? fail();
    expect(parts(facts)).toEqual(IN_ZONE_ROWS);
    expect(keys(facts)).not.toContain('episode_photo_panel.duration');
    expect(value(facts, 'entered_at').querySelector('time')?.getAttribute('dateTime')).toBe(
      ENTERED,
    );
    expect(value(facts, 'last_seen_at').querySelector('time')?.getAttribute('dateTime')).toBe(
      LAST_SEEN,
    );
    expect(value(facts, 'time_in_zone').textContent).toBe(exact());
    expect(
      value(facts, 'time_in_zone')
        .querySelector('[data-part="time_in_zone"]')
        ?.getAttribute('data-approximate'),
    ).toBe('false');
    expect(value(facts, 'time_in_zone').querySelector('[data-part="approximate_mark"]')).toBeNull();
    expect(value(facts, 'condition_duration').textContent).toBe(
      `${formatDuration(12_500) ?? fail()} · ${text('episode_photo_panel.condition_duration_secondary_hint')}`,
    );
  });

  it('aproximado: «≈» oculto al lector de pantalla y la aclaración en palabras (m_sin_marca_aproximada)', async () => {
    const view = panel({ ...IN_ZONE, approximate: true });
    const shown = value(view.container, 'time_in_zone');
    expect(shown.textContent).toBe(approximate());
    expect(
      shown.querySelector('[data-part="time_in_zone"]')?.getAttribute('data-approximate'),
    ).toBe('true');
    expect(shown.querySelector('[data-part="approximate_mark"]')?.getAttribute('aria-hidden')).toBe(
      'true',
    );
    expect(shown.querySelector('[data-part="hint"]')?.getAttribute('data-text-key')).toBe(
      'episode_photo_panel.time_in_zone_approximate',
    );
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('las filas del episodio van antes del tramo y lo dicen; la condición es «este tramo» (m_episodio_despues_del_tramo)', () => {
    const view = panel(IN_ZONE);
    const facts = view.container.querySelector('[data-part="episode_photo_panel"]') ?? fail();
    expect(keys(facts).slice(6, 11)).toEqual([
      'episode_photo_panel.entered_at',
      'episode_photo_panel.last_seen_at',
      'episode_photo_panel.time_in_zone',
      'episode_photo_panel.segment',
      'episode_photo_panel.condition_duration_segment',
    ]);
  });

  it('episodio abierto: «hasta ahora» y lo último recibido, sin «≈» (m_abierto_sin_hasta_ahora)', () => {
    const view = panel({
      ...IN_ZONE,
      lastSeenAt: '2026-11-23T13:41:12.000Z',
      ms: 72_000,
      continues: true,
    });
    expect(value(view.container, 'time_in_zone').textContent).toBe(
      `${formatDuration(72_000) ?? fail()} · ${text('episode_photo_panel.time_in_zone_open')}`,
    );
    const seen = value(view.container, 'last_seen_at');
    expect(seen.querySelector('[data-part="hint"]')?.getAttribute('data-text-key')).toBe(
      'episode_photo_panel.last_seen_open',
    );
    expect(view.container.querySelector('[data-part="approximate_mark"]')).toBeNull();
  });

  it('aproximada, la última vez vista del panel lleva «≈» y su aclaración', () => {
    const view = panel({ ...IN_ZONE, approximate: true });
    const seen = value(view.container, 'last_seen_at');
    expect(seen.querySelector('[data-part="approximate_mark"]')?.getAttribute('aria-hidden')).toBe(
      'true',
    );
    expect(seen.querySelector('[data-part="hint"]')?.getAttribute('data-text-key')).toBe(
      'episode_photo_panel.last_seen_approximate',
    );
  });

  it('sin el tiempo en zona, las filas y las aclaraciones de antes', () => {
    const view = panel(null);
    const facts = view.container.querySelector('[data-part="episode_photo_panel"]') ?? fail();
    expect(parts(facts)).toEqual(FINDING_ROWS);
    expect(value(facts, 'duration').textContent).toBe(
      `${formatDuration(72_000) ?? fail()} · ${text('episode_photo_panel.duration_hint')}`,
    );
    expect(value(facts, 'condition_duration').textContent).toBe(
      `${formatDuration(12_500) ?? fail()} · ${text('episode_photo_panel.condition_duration_hint')}`,
    );
  });

  function review(detail: FindingDetail) {
    return mount(<Photos detail={detail} timeZone={TIME_ZONE} permissions={['evidence.read']} />);
  }

  it('revisión con una foto: los datos plegados llevan el tiempo en zona del detalle (m_revision_sin_tiempo_en_zona)', async () => {
    serve();
    const view = review(findingDetail([[photo(0)]], { episode: EPISODE }));
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    const block = first(view.container);
    expect(parts(block)).toEqual(IN_ZONE_ROWS);
    expect(value(block, 'time_in_zone').textContent).toBe(exact());
    expect(value(block, 'entered_at').querySelector('time')?.getAttribute('dateTime')).toBe(
      ENTERED,
    );
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('revisión con la secuencia: el reproductor también los lleva, aproximado (m_reproductor_sin_tiempo_en_zona)', async () => {
    reducedMotion();
    const episode = burst(3);
    serve(undefined, { [recordOf(0)]: episode });
    const view = review(
      findingDetail([episode], { episode: { ...EPISODE, time_in_zone_approximate: true } }),
    );
    await screen.findByRole('button', { name: text('episode_photo_panel.sequence.play') }, WAIT);
    await settle();
    const block = first(view.container);
    expect(parts(block)).toEqual(IN_ZONE_ROWS);
    expect(value(block, 'time_in_zone').textContent).toBe(approximate());
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('revisión con dos tramos: el tiempo en zona es del episodio entero en cada tramo', async () => {
    reducedMotion();
    const one = burst(2);
    const second = [
      photo(0, { photo_id: photoId(60), segment_index: 1, condition_duration_ms: 3_000 }),
      photo(1, { photo_id: photoId(61), segment_index: 1, condition_duration_ms: 3_000 }),
    ];
    serve(undefined, { [recordOf(0)]: one, [recordOf(1)]: second });
    const view = review(
      findingDetail([one, second], {
        episode: { ...EPISODE, segment_count: 2, expected_segment_count: 2 },
      }),
    );
    await screen.findByRole('button', { name: text('episode_photo_panel.sequence.play') }, WAIT);
    await settle();
    const block = first(view.container);
    expect(parts(block)).toEqual(IN_ZONE_ROWS);
    expect(value(block, 'segment').textContent).toBe('1');
    expect(value(block, 'time_in_zone').textContent).toBe(exact());
    expect(keys(block)).toContain('episode_photo_panel.condition_duration_segment');
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('revisión con una respuesta anterior a A-153: lo de antes, sin inventar', async () => {
    serve();
    const old: Record<string, unknown> = { ...EPISODE };
    delete old.entered_at;
    delete old.last_seen_at;
    delete old.time_in_zone_ms;
    delete old.time_in_zone_approximate;
    const view = review(
      findingDetail([[photo(0)]], { episode: old as unknown as FindingDetail['episode'] }),
    );
    await screen.findByRole('img', { name: ALT_PEAK() }, WAIT);
    expect(parts(first(view.container))).toEqual(FINDING_ROWS);
  });
});
