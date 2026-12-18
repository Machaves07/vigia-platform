/**
 * 7E (O-99) · Las dudosas con sus fotos, en la pantalla de cuatro pasos. Una dudosa no está en el día
 * medido: se abre con su detalle por sí solo y no suma nada. Se responde como las demás, ninguna
 * desaparece sola y de una se pasa a otra. Cada garantía lleva el nombre de su mutación.
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { beforeEach, describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { fill, longDay } from '@/pages/scr13/metrics/format';
import { stateName } from '@/pages/scr13/metrics/marks';
import type { FindingDetail } from '@/ports/scr09Classify';
import { text } from '@/texts';

import { apiError } from '../../msw/handlers';
import { server } from '../../msw/server';
import { findingId, MEASURED_DAY } from '../../support/measured';
import { USER_A, USER_B } from '../../support/session';
import { row } from '../coordinator/lists_support';
import { detail } from '../scr09/classify_support';
import { ASSIGNEES, noAnswer } from './loop_server';
import {
  beat,
  COORDINATOR as BASE,
  need,
  one,
  part,
  scene,
  search,
  shown,
  submit,
  textarea,
  title,
  type Scene,
  type View,
} from './review_support';
import { API, OTHER, PLANT, WAIT, ZONE } from './support';

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});

const COORDINATOR = [...BASE, 'review_queue.resolve'];
const IDS = [501, 502, 503] as const;
const detectionOf = (id: string) => `0190a1b2-0000-7000-8000-d${id.slice(-11)}`;
const SENTENCE = 'En la segunda foto se ve a una persona dentro de la zona.';

type Doubt = NonNullable<FindingDetail['doubt']>;

interface Options extends Omit<Scene, 'before' | 'detail'> {
  readonly doubt?: Partial<Doubt>;
  readonly photos?: number;
  readonly changes?: Parameters<typeof detail>[0];
  /** Las que esperan, por orden. */
  readonly ids?: readonly number[];
}

const at = (n: number, rest = '&dudosa=1') =>
  `?z=${ZONE}&d=${MEASURED_DAY}&ver=${findingId(n)}${rest}`;
const stop = (n: number, zoneId = ZONE) => ({
  id: findingId(n),
  zoneId,
  day: MEASURED_DAY,
  doubtful: true,
});
const queue = (...ids: readonly number[]) => ({
  origin: {
    from: 'pending',
    view: 't=doubtful',
    queue: { kind: 'doubtful', stops: ids.map((n) => stop(n)) },
  },
});

const CLIP: FindingDetail['records'][number]['clips'][number] = {
  evidence_id: findingId(830),
  clip_id: findingId(831),
  camera_id: findingId(832),
  segment: 'single',
  media_kind: 'video',
  content_type: 'video/mp4',
  size_bytes: 1_024,
  sha256: 'b'.repeat(64),
  duration_ms: 4_000,
  starts_at: `${MEASURED_DAY}T13:20:00.000Z`,
  ends_at: `${MEASURED_DAY}T13:20:04.000Z`,
  read_url: null,
};

/** El registro de la detección, con su señal y sus fotos. */
function record(photos: number): FindingDetail['records'][number] {
  const occurred = `${MEASURED_DAY}T13:20:00.000Z`;
  return {
    record_id: findingId(800),
    record_type: 'detection_for_review_received',
    chain_sequence: 7,
    content_hash: 'a'.repeat(64),
    segment_index: 0,
    received_at: `${MEASURED_DAY}T13:21:00.000Z`,
    occurred_at: occurred,
    signals: [
      {
        signal_id: findingId(801),
        role: 'hazardous_energy',
        value: 'asserted',
        valid: true,
        read_at: occurred,
        code: 'S-SINT',
        description_es: 'Motor en marcha',
      },
    ],
    clips: [],
    process_context: null,
    photos: Array.from({ length: photos }, (_, index) => ({
      photo_id: findingId(810 + index),
      photo_index: index,
      photo_role: index === 0 ? 'peak' : 'burst',
      segment_index: 0,
      classified_as: 'detection_for_review',
      camera_id: null,
      camera_code: 'CAM-SINT',
      frame_at: occurred,
      family: 'coexistence',
      standard: { standard_id: findingId(820), version: 1, title_es: 'Estándar sintético' },
      max_confidence: 0.41,
      started_at: occurred,
      ended_at: occurred,
      episode_duration_ms: 4_000,
      condition_duration_ms: 4_000,
      received_at: occurred,
      kept_until: '2031-12-17',
      kept_rule: 'unanswered',
      has_image: true,
      image_absent_reason: null,
      width: 320,
      height: 240,
    })),
  };
}

/** Un servidor con dudosas: recuerda lo que se responde y cuenta lo que se le pide. */
async function doubts({
  doubt = {},
  photos = 2,
  changes = {},
  ids = IDS,
  ...options
}: Options = {}) {
  const calls = { detail: [] as string[], list: [] as URLSearchParams[], photos: [] as string[] };
  const sent: { id: string; body: Record<string, string> }[] = [];
  const answers = new Map<string, NonNullable<Doubt['resolution']>>();
  const trouble: { lost: boolean; refuse: string | null } = { lost: false, refuse: null };
  let states = new Map<string, string>();
  const resolve = (id: string, body: Record<string, string>, user = USER_A) => {
    answers.set(id, {
      resolution_id: findingId(700),
      outcome: body.outcome ?? '',
      reason_category: body.reason_category ?? '',
      reason_text: body.reason_text ?? '',
      resolved_at: '2026-03-11T15:00:00.000Z',
      resolved_by_user_id: user,
    });
    states.set(id, body.outcome === 'review_confirmed' ? 'open' : 'discarded');
  };
  const view = await scene({
    route: at(501),
    permissions: COORDINATOR,
    role: 'coordinator_sst',
    state: queue(...ids),
    ...options,
    before: (loop) => {
      // El mismo lazo que lleva la acción: confirmada, queda abierta.
      ({ states } = loop);
      for (const n of ids) states.set(findingId(n), 'in_review');
      const stateOf = (id: string) => states.get(id) ?? '';
      server.use(
        http.get(`${API}/loop/findings/:id`, ({ params }) => {
          const id = String(params.id);
          if (!states.has(id)) return undefined;
          calls.detail.push(id);
          return HttpResponse.json(
            detail({
              finding_state_id: id,
              subject_kind: 'detection',
              subject_id: detectionOf(id),
              plant_id: PLANT,
              zone_id: ZONE,
              lifecycle_state: stateOf(id),
              occurred_at: `${MEASURED_DAY}T13:20:00.000Z`,
              time_aggregated: false,
              aggregation_window_minutes: null,
              episode: null,
              actions: loop.actionsOf(id),
              analyses: [],
              notices: [],
              classification_outcome: null,
              classification_count: 0,
              classifications: [],
              records: [record(photos)],
              doubt: {
                review_reason: 'low_confidence',
                max_confidence: 0.41,
                review_threshold: 0.35,
                publication_threshold: 0.6,
                resolution: answers.get(id) ?? null,
                ...doubt,
              },
              ...changes,
            }),
          );
        }),
        http.get(`${API}/loop/findings`, ({ request }) => {
          const { searchParams } = new URL(request.url);
          calls.list.push(searchParams);
          return HttpResponse.json({
            items: ids
              .filter((n) => stateOf(findingId(n)) === 'in_review')
              .map((n) =>
                row(n, `${MEASURED_DAY}T08:20`, {
                  subject_kind: 'detection',
                  lifecycle_state: 'in_review',
                }),
              ),
            zones: [],
            partitions: [],
            next_cursor: null,
          });
        }),
        http.get(`${API}/loop/findings/:id/photos/*`, ({ params }) => {
          calls.photos.push(String(params.id));
          return apiError('not_found', 404);
        }),
        http.post(`${API}/loop/review-queue/:id/resolution`, async ({ params, request }) => {
          const id = need(
            [...states.keys()].find((each) => detectionOf(each) === String(params.id)),
          );
          const body = (await request.json()) as Record<string, string>;
          sent.push({ id, body });
          if (trouble.refuse !== null)
            return apiError('conflict', 409, { detailCode: trouble.refuse });
          resolve(id, body);
          if (trouble.lost) return noAnswer('network');
          return HttpResponse.json(
            {
              detection_id: params.id,
              resolution_id: findingId(700),
              record_id: findingId(701),
              outcome: body.outcome,
              reason_category: body.reason_category,
              lifecycle_state: stateOf(id),
              resolved_at: '2026-03-11T15:00:00.000Z',
            },
            { status: 201 },
          );
        }),
      );
    },
  });
  return { ...view, calls, sent, trouble, resolve };
}

/** Espera a que se pueda responder la dudosa `n`. */
async function asking(view: View, n: number) {
  await waitFor(() => {
    expect(search().get('ver')).toBe(findingId(n));
    expect(view.container.querySelector('[data-answer]')).not.toBeNull();
  }, WAIT);
}

function answer(view: View, outcome: string, help?: string) {
  fireEvent.click(one(view, `[data-answer="${outcome}"]`));
  fireEvent.click(
    help === undefined ? one(view, '[data-help]') : one(view, `[data-help="${help}"]`),
  );
  if (help === undefined) fireEvent.change(textarea(view), { target: { value: SENTENCE } });
  fireEvent.click(submit(view));
}

const left = (view: View) => part(view, 'left')?.dataset.value;

describe('7E · abrir una dudosa', { timeout: 60_000 }, () => {
  it('m_dudosa_sin_el_dia: se abre con su detalle, aunque el día medido falle, y con sus fotos', async () => {
    const view = await doubts({ down: { detail: true } });
    view.down.day = true;
    await asking(view, 501);
    expect(title(view)).toBe(text('scr13_review.ask.title'));
    expect(part(view, 'doubt')?.textContent).toContain(text('scr13_doubt.low_confidence'));
    expect(view.container.querySelector('[data-part="queue"] h2')?.textContent).toContain(
      `${longDay(MEASURED_DAY)}, 08:20`,
    );
    expect(part(view, 'state')?.textContent).toBe(text('scr13_doubt.state'));
    expect(part(view, 'finding_photo')).not.toBeNull();
    await waitFor(() => {
      expect(view.calls.photos).toContain(findingId(501));
    }, WAIT);
    // Ni se pide el día: no está en él.
    expect(view.asked.day).toBe(0);
    expect(view.calls.detail).toEqual([findingId(501)]);
    expect((await axe(view.container)).violations).toEqual([]);
  });

  it.each([
    ['ambiguous', 'scr13_doubt.ambiguous'],
    ['no_bounding_box', 'scr13_doubt.no_bounding_box'],
    ['other', 'scr13_doubt.other'],
    ['algo_nuevo', 'scr13_doubt.other'],
  ])('m_motivo_tecnico: «%s» se dice en claro', async (review_reason, key) => {
    const view = await doubts({ doubt: { review_reason } });
    await asking(view, 501);
    const said = need(part(view, 'doubt')).textContent;
    expect(said).toContain(text(key));
    expect(said).not.toContain(review_reason);
  });

  it('m_dudosa_suma_exposicion: no dice ninguna exposición ni ofrece la respuesta de otra', async () => {
    const view = await doubts();
    await asking(view, 501);
    expect(part(view, 'doubt')?.textContent).toContain(text('scr13_doubt.not_measured'));
    for (const fact of ['exposure', 'entries', 'speed', 'more'])
      expect(view.container.querySelector(`[data-fact="${fact}"]`)).toBeNull();
    expect(part(view, 'around_fold')).toBeNull();
    expect(part(view, 'same_as')).toBeNull();
  });

  it('m_umbrales_a_la_vista: lo segura que estaba y las señales, plegados y con nombres claros', async () => {
    const view = await doubts();
    await asking(view, 501);
    const fold = need(part(view, 'why_doubtful')) as HTMLDetailsElement;
    expect(fold.open).toBe(false);
    const fact = (name: string) => one(view, `[data-fact="${name}"]`);
    expect(fact('confidence').querySelector('dd')?.textContent).toBe('41 %');
    expect(fact('review_threshold').querySelector('dd')?.textContent).toBe('35 %');
    expect(fact('publication_threshold').querySelector('dd')?.textContent).toBe('60 %');
    expect(fact('confidence').querySelector('dt')?.textContent).toBe(
      text('scr13_doubt.confidence'),
    );
    expect(fold.textContent).toContain('Motor en marcha');
    expect(fold.contains(fact('confidence'))).toBe(true);
  });

  it('m_hora_exacta_dudosa: en una zona unipersonal, la ventana; el minuto, en ningún sitio', async () => {
    const view = await doubts({
      changes: {
        occurred_at: `${MEASURED_DAY}T13:00:00.000Z`,
        time_aggregated: true,
        aggregation_window_minutes: 60,
      },
    });
    await asking(view, 501);
    const heading = need(view.container.querySelector('[data-part="queue"] h2')).textContent;
    expect(heading).toContain('08:00–09:00');
    expect(part(view, 'single')?.textContent).toBe(text('scr13_doubt.window'));
    answer(view, 'false_positive', text('scr13_doubt.unseen'));
    await asking(view, 502);
    expect(part(view, 'registered')?.textContent).toContain('08:00–09:00');
  });

  it.each([
    [
      'expired',
      { deleted: 2, deleted_at: `${MEASURED_DAY}T15:00:00.000Z`, due: 0 },
      `${MEASURED_DAY}T13:21:00.000Z`,
    ],
    ['due', { deleted: 0, deleted_at: null, due: 2 }, `${MEASURED_DAY}T13:21:00.000Z`],
    ['missing', null, `${MEASURED_DAY}T13:21:00.000Z`],
    ['coming', null, '2026-03-11T14:50:00.000Z'],
  ])('m_sin_fotos_callado: sin fotos dice por qué (%s)', async (why, photos_gone, received_at) => {
    const view = await doubts({
      changes: { photos_gone, records: [{ ...record(0), received_at }] },
    });
    await asking(view, 501);
    const note = need(part(view, 'no_photos'));
    expect(note.dataset.why).toBe(why);
    expect(note.textContent).toContain(text(`scr13_doubt.photos.${why}`));
    // Ni le pide que mire lo que no hay.
    expect(view.container.textContent).not.toContain('Mira las fotos');
    expect(view.calls.photos).toEqual([]);
    // Solo lo que todavía puede llegar se puede volver a mirar.
    const again = within(note).queryByRole('button');
    expect(again === null).toBe(why !== 'coming');
    if (again === null) return;
    fireEvent.click(again);
    await waitFor(() => {
      expect(view.calls.detail).toHaveLength(2);
    }, WAIT);
  });

  it('m_otro_sitio: si la dirección dice otra zona u otro día, manda su detalle, sin leerla otra vez', async () => {
    const view = await doubts({ route: `?z=${OTHER}&d=2026-03-02&ver=${findingId(501)}&dudosa=1` });
    await asking(view, 501);
    await waitFor(() => {
      expect(search().get('z')).toBe(ZONE);
      expect(search().get('d')).toBe(MEASURED_DAY);
    }, WAIT);
    expect(view.calls.detail).toHaveLength(1);
    expect(left(view)).toBe('3');
  });

  it('m_medida_como_dudosa: una observación medida con la dirección de una dudosa vuelve a su día', async () => {
    const view = await doubts({
      changes: { subject_kind: 'finding', lifecycle_state: 'received', doubt: null },
    });
    await waitFor(() => {
      expect(search().get('dudosa')).toBeNull();
      expect(view.asked.day).toBeGreaterThan(0);
    }, WAIT);
  });

  it('sin permiso para resolverlas, se mira y no se responde', async () => {
    const view = await doubts({ permissions: BASE });
    const read = await shown(view, 'read');
    expect(read.dataset.standing).toBe('in_review');
    expect(view.container.querySelector('[data-answer]')).toBeNull();
  });
});

describe('7E · responder y seguir', { timeout: 60_000 }, () => {
  it('m_dudosa_sola: abrirla y pasar a otra no la resuelve ni la saca de la cola', async () => {
    const view = await doubts();
    await asking(view, 501);
    expect(left(view)).toBe('3');
    const next = need(part(view, 'skip'));
    expect(next.textContent).toContain(text('scr13_doubt.next'));
    fireEvent.click(next);
    await asking(view, 502);
    expect(left(view)).toBe('3');
    fireEvent.click(need(part(view, 'skip')));
    await asking(view, 503);
    // Después de la última, otra vez la primera que sigue esperando.
    fireEvent.click(need(part(view, 'skip')));
    await asking(view, 501);
    expect(left(view)).toBe('3');
    expect(view.sent).toEqual([]);
  });

  it('m_confirmada_se_va: confirmada, pasa a su acción aquí mismo; con la acción, a la siguiente', async () => {
    const view = await doubts();
    await asking(view, 501);
    answer(view, 'confirmed');
    await waitFor(() => {
      expect(part(view, 'panel')?.dataset.step).toBe('action');
      expect(title(view)).toBe(text('scr13_steps.action.title_todo'));
    }, WAIT);
    expect(search().get('ver')).toBe(findingId(501));
    expect(view.sent).toHaveLength(1);
    expect(view.sent[0]?.body.outcome).toBe('review_confirmed');
    expect(view.sent[0]?.body.reason_text).toBe(SENTENCE);
    expect(part(view, 'registered')?.textContent).toContain('08:20');
    // Ya no es una dudosa: quedan las otras dos.
    expect(left(view)).toBe('2');
    expect(part(view, 'state')?.textContent).not.toBe(text('scr13_doubt.state'));

    fireEvent.click(one(view, '[data-action-type="process"]'));
    fireEvent.click(need(part(view, 'suggestion')));
    await waitFor(() => {
      fireEvent.click(one(view, '[data-days="15"]'));
      const picker = one(view, 'select[name="assignee_user_id"]') as HTMLSelectElement;
      expect([...picker.options].map((each) => each.value)).toContain(ASSIGNEES[1].user_id);
    }, WAIT);
    fireEvent.change(one(view, 'select[name="assignee_user_id"]'), {
      target: { value: ASSIGNEES[1].user_id },
    });
    fireEvent.click(submit(view));
    await asking(view, 502);
    expect(left(view)).toBe('2');
  });

  it('m_vuelve_la_respondida: tras confirmar, «Siguiente» va a las que faltan y nunca a ella', async () => {
    const view = await doubts({ route: at(502) });
    await asking(view, 502);
    answer(view, 'confirmed');
    await waitFor(() => {
      expect(part(view, 'panel')?.dataset.step).toBe('action');
    }, WAIT);
    fireEvent.click(need(part(view, 'skip')));
    await asking(view, 503);
    expect(left(view)).toBe('2');
    fireEvent.click(need(part(view, 'skip')));
    await asking(view, 501);
    fireEvent.click(need(part(view, 'skip')));
    await asking(view, 503);
  });

  it.each([
    ['false_positive', undefined],
    ['authorized_operation', undefined],
    ['false_positive', 'unseen'],
  ] as const)(
    'm_descartada_sin_motivo: «%s» (%s) se descarta con su porqué y sigue',
    async (outcome, help) => {
      const view = await doubts();
      await asking(view, 501);
      // Sin elegir el porqué no sale nada.
      fireEvent.click(one(view, `[data-answer="${outcome}"]`));
      fireEvent.click(submit(view));
      await beat();
      expect(view.sent).toEqual([]);
      expect(part(view, 'missing_why')).not.toBeNull();
      answer(view, outcome, help === undefined ? undefined : text('scr13_doubt.unseen'));
      await asking(view, 502);
      expect(left(view)).toBe('2');
      const [first] = view.sent;
      expect(view.sent).toHaveLength(1);
      expect(first?.id).toBe(findingId(501));
      expect(first?.body.outcome).toBe('review_discarded');
      expect(first?.body.reason_text).toBe(
        help === undefined ? SENTENCE : text('scr13_doubt.unseen_sentence'),
      );
      expect(first?.body.reason_category).not.toBe('');
    },
  );

  it('m_fotos_que_no_hay: sin fotos, la razón que queda escrita no habla de unas fotos', async () => {
    const view = await doubts({ photos: 0 });
    await asking(view, 501);
    fireEvent.click(one(view, '[data-answer="false_positive"]'));
    const offered = [...view.container.querySelectorAll<HTMLElement>('[data-help]')];
    expect(offered.map((each) => each.dataset.help)).not.toContain(text('scr13_doubt.unseen'));
    answer(view, 'false_positive', text('scr13_doubt.unproven'));
    await asking(view, 502);
    expect(view.sent[0]?.body.reason_text).toBe(text('scr13_doubt.unproven_sentence'));
  });

  // Las dos frases son constantes: con ellas se apartarán estas respuestas al medir el verificador.
  // Cambiar una letra deja sin reconocer las que ya están en el expediente.
  it.each([
    [2, 'unseen', 'En las fotos no se alcanza a ver si había una persona en la zona.'],
    [0, 'unproven', 'No hay fotos con que comprobar si había una persona en la zona.'],
  ])(
    'm_frase_cambiada: con %i fotos, «%s» queda escrita tal cual',
    async (photos, key, sentence) => {
      expect(text(`scr13_doubt.${key}_sentence`)).toBe(sentence);
      const view = await doubts({ photos });
      await asking(view, 501);
      // Lo que la persona llevaba escrito no se mezcla ni se pierde.
      fireEvent.click(one(view, '[data-answer="false_positive"]'));
      fireEvent.click(one(view, '[data-help="other"]'));
      fireEvent.change(textarea(view), { target: { value: SENTENCE } });
      fireEvent.click(one(view, `[data-help="${text(`scr13_doubt.${key}`)}"]`));
      expect(part(view, 'fixed_reason')?.textContent).toContain(sentence);
      expect(view.container.querySelector('textarea')).toBeNull();
      fireEvent.click(one(view, '[data-help="other"]'));
      expect(textarea(view).value).toBe(SENTENCE);
      answer(view, 'false_positive', text(`scr13_doubt.${key}`));
      await asking(view, 502);
      expect(view.sent[0]?.body).toEqual({
        outcome: 'review_discarded',
        reason_category: 'other_false_positive',
        reason_text: sentence,
      });
    },
  );

  it('m_foto_sin_imagen: si todas llegaron sin imagen, no hay fotos que mirar ni que citar', async () => {
    const blank = record(2);
    const photos = blank.photos.map((photo) => ({
      ...photo,
      has_image: false,
      image_absent_reason: 'pending_cap',
    }));
    const view = await doubts({ changes: { records: [{ ...blank, photos }] } });
    await asking(view, 501);
    const note = need(part(view, 'no_photos'));
    expect(note.dataset.why).toBe('without_image');
    expect(note.textContent).toContain('El nodo había llegado al tope de fotos pendientes');
    expect(view.container.textContent).not.toContain('Mira las fotos');
    expect(view.calls.photos).toEqual([]);
    answer(view, 'false_positive', text('scr13_doubt.unproven'));
    await asking(view, 502);
    expect(view.sent[0]?.body.reason_text).toBe(text('scr13_doubt.unproven_sentence'));
  });

  it('m_video_callado: sin fotos pero con video, dice dónde está', async () => {
    const view = await doubts({ changes: { records: [{ ...record(0), clips: [CLIP] }] } });
    await asking(view, 501);
    const note = need(part(view, 'no_photos')).textContent;
    expect(note).toContain(text('scr13_doubt.photos.clip'));
    expect(note).not.toContain(text('scr13_doubt.photos.without'));
  });

  it('m_siguiente_sin_cola: abierta desde un aviso o el inicio, sigue con las que esperan', async () => {
    const view = await doubts({ state: { origin: { from: 'notices' } } });
    await asking(view, 501);
    await waitFor(() => {
      expect(left(view)).toBe('3');
    }, WAIT);
    expect(view.calls.list[0]?.getAll('lifecycle_state')).toEqual(['in_review']);
    expect(view.calls.list[0]?.get('order')).toBe('oldest_first');
    answer(view, 'false_positive');
    await asking(view, 502);
    expect(part(view, 'back')?.textContent).toContain(text('coordinator.notices'));
    expect(left(view)).toBe('2');
  });

  it('m_orden_perdido: sin cola propia, tras confirmar sigue con la de detrás, no con la primera', async () => {
    const view = await doubts({ route: at(502), state: { origin: { from: 'notices' } } });
    await asking(view, 502);
    await waitFor(() => {
      expect(left(view)).toBe('3');
    }, WAIT);
    const read = view.calls.list.length;
    answer(view, 'confirmed');
    await waitFor(() => {
      expect(part(view, 'panel')?.dataset.step).toBe('action');
      // La lista nueva ya llegó, y no trae la respondida.
      expect(view.calls.list.length).toBeGreaterThan(read);
    }, WAIT);
    await beat();
    fireEvent.click(need(part(view, 'skip')));
    await asking(view, 503);
  });

  it('m_cola_acabada: acabadas las que traía, sigue con las demás; sin ninguna, vuelve a su lista', async () => {
    const view = await doubts({ state: queue(501), ids: [501, 502] });
    await asking(view, 501);
    await waitFor(() => {
      expect(left(view)).toBe('2');
    }, WAIT);
    answer(view, 'false_positive');
    await asking(view, 502);
    expect(left(view)).toBe('1');
    expect(part(view, 'skip')).toBeNull();
    answer(view, 'false_positive');
    await waitFor(() => {
      expect(screen.getByTestId('where').textContent).toBe(
        `/pending?t=doubtful&obs=${findingId(502)}`,
      );
    }, WAIT);
  });

  it('m_sin_origen: guardada en los favoritos, se vuelve a «Pendientes», a las dudosas', async () => {
    const view = await doubts({ state: null });
    await asking(view, 501);
    fireEvent.click(need(part(view, 'back')));
    expect(screen.getByTestId('where').textContent).toBe(
      `/pending?t=doubtful&obs=${findingId(501)}`,
    );
    expect(view.sent).toEqual([]);
  });

  it('m_dudosa_dos_veces: si se pierde la respuesta, la reconoce en el detalle y no la envía otra vez', async () => {
    const view = await doubts();
    await asking(view, 501);
    view.trouble.lost = true;
    answer(view, 'false_positive');
    await asking(view, 502);
    expect(view.sent).toHaveLength(1);
    expect(part(view, 'registered')).not.toBeNull();
  });

  it('m_choque_dudosa: si otra persona la respondió antes, lo dice y enseña esa respuesta', async () => {
    const view = await doubts();
    await asking(view, 501);
    view.resolve(
      findingId(501),
      {
        outcome: 'review_discarded',
        reason_category: 'cleaning_or_setup',
        reason_text: 'Estaban limpiando con la máquina bloqueada, con permiso.',
      },
      USER_B,
    );
    view.trouble.refuse = 'loop_transition_not_allowed';
    answer(view, 'confirmed');
    await shown(view, 'clash');
    await waitFor(() => {
      expect(part(view, 'state')?.textContent).toBe(stateName('authorized'));
    }, WAIT);
    expect(view.sent).toHaveLength(1);
    expect(view.container.textContent).toContain('Estaban limpiando con la máquina bloqueada');
  });

  it('m_comprobante_dudosa: el comprobante dice que es la respuesta de una dudosa y con qué rol', async () => {
    const view = await doubts();
    server.use(
      http.get(`${API}/loop/findings/:id/classifications`, ({ params }) =>
        HttpResponse.json({
          finding_state_id: params.id,
          time_aggregated: false,
          aggregation_window_minutes: null,
          classifications: [],
          review_resolutions: [
            {
              resolution_id: findingId(700),
              record_id: findingId(701),
              outcome: 'review_discarded',
              reason_category: 'no_person_present',
              reason_text: SENTENCE,
              resolved_at: '2026-03-11T15:00:00.000Z',
              resolved_by: {
                user_id: USER_A,
                display_name: 'Persona sintética',
                role_in_use: 'coordinator_sst',
              },
            },
          ],
        }),
      ),
    );
    await asking(view, 501);
    answer(view, 'false_positive');
    await asking(view, 502);
    fireEvent.click(need(part(view, 'receipt_toggle')));
    await waitFor(() => {
      expect(one(view, '[data-role-in-use]').getAttribute('data-role-in-use')).toBe(
        'coordinator_sst',
      );
    }, WAIT);
    expect(part(view, 'registered')?.textContent).toContain(
      fill('scr13_doubt.record', { state: 'falsa alarma' }),
    );
    // «Corregir» vuelve a ella, no a un día en el que no está.
    fireEvent.click(need(part(view, 'change_answer')));
    await waitFor(() => {
      expect(search().get('ver')).toBe(findingId(501));
      expect(search().get('dudosa')).toBe('1');
    }, WAIT);
    await act(async () => {
      await Promise.resolve();
    });
  });
});
