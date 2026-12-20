/**
 * Un día sintético que se puede clasificar (A-139): un servidor que recuerda lo registrado y cuenta
 * lo que se le pide, porque cada lectura del detalle queda en la auditoría.
 */
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import type { ReactNode } from 'react';
import {
  createMemoryRouter,
  Outlet,
  RouterProvider,
  useLocation,
  useNavigate,
  type RouteObject,
} from 'react-router';
import { expect } from 'vitest';

import Page from '@/pages/scr13/metrics';
import { stateOfOutcome } from '@/pages/scr13/metrics/review/queue';
import type { MeasuredDay } from '@/ports/scr13Measured';
import type { ClassificationBody, ClassificationItem, FindingDetail } from '@/ports/scr09Classify';
import { apiError } from '../../msw/handlers';
import { server } from '../../msw/server';
import {
  findingId,
  measured,
  measuredDay,
  measuredZone,
  MEASURED_DAY,
  type DayOptions,
  type Seen,
} from '../../support/measured';
import { USER_A } from '../../support/session';
import { classification, detail } from '../scr09/classify_support';
import { ScreenQueryProvider } from '@/state/query';
import { SessionProvider } from '@/state/session';
import { loopServer, noAnswer, type LostHow } from './loop_server';
import { API, fixture, OTHER, PLANT, WAIT, ZONE } from './support';

export const COORDINATOR = [
  'metrics.read',
  'findings.read',
  'findings.classify',
  'actions.manage',
  'evidence.read',
  'findings.close_and_sign',
  'root_cause.analyze',
  'hierarchy.read',
];
export const LICENSE = 'LICENCIA-SINTETICA';
const NOW = Date.parse('2026-03-11T15:00:00.000Z');
export const ZONE_DAY = `?z=${ZONE}&d=${MEASURED_DAY}`;
export const SENTENCE = 'Se ve a una persona dentro, al lado de la máquina.';

/** Como un día de verdad: una de 2 s, otra de 8 min y respuestas de todo tipo. */
export const SEEN: readonly Seen[] = [
  { at: 8, state: 'false_alarm', seconds: 10 },
  { at: 82, state: 'pending', seconds: 2 },
  { at: 300, state: 'confirmed', seconds: 21 },
  { at: 500, state: 'pending', seconds: 12 },
  { at: 501, state: 'pending', seconds: 480 },
  { at: 900, state: 'controlled', seconds: 30 },
  { at: 1000, state: 'confirmed', seconds: 9, closed: true },
];
const LIFECYCLE: Readonly<Record<string, string>> = {
  pending: 'received',
  confirmed: 'open',
  false_alarm: 'discarded',
  authorized: 'discarded',
  controlled: 'controlled_risk',
};
const OUTCOME: Readonly<Record<string, string | null>> = {
  pending: null,
  confirmed: 'confirmed',
  false_alarm: 'false_positive',
  authorized: 'authorized_operation',
  controlled: 'controlled_risk',
};

function Elsewhere(): ReactNode {
  return <p data-testid="elsewhere">{JSON.stringify(useLocation().state)}</p>;
}

/** Dónde está la aplicación y el «atrás» del navegador, fuera de la pantalla. */
function Browser(): ReactNode {
  const location = useLocation();
  const { pathname, search } = location;
  const state: unknown = location.state;
  const navigate = useNavigate();
  return (
    <>
      <output data-testid="where">{`${pathname}${search}`}</output>
      <output data-testid="state">{JSON.stringify(state)}</output>
      <button
        type="button"
        onClick={() => {
          void navigate(-1);
        }}
      >
        {'atrás'}
      </button>
    </>
  );
}

export interface Scene {
  readonly route?: string;
  readonly permissions?: readonly string[];
  readonly seen?: readonly Seen[];
  readonly day?: Omit<DayOptions, 'seen'>;
  /** Cambia el detalle que da el servidor. */
  readonly detail?: Parameters<typeof detail>[0];
  readonly single?: boolean;
  /** La licencia del perfil. */
  readonly license?: string | null;
  /** Lo que ya pasó en el lazo antes de abrir. */
  readonly before?: (loop: ReturnType<typeof loopServer>) => void;
  /** Lecturas que fallan desde el principio. */
  readonly down?: { readonly records?: boolean; readonly detail?: boolean };
  /** Lo que trae la navegación: de dónde se abre. */
  readonly state?: unknown;
  /** Otras pantallas a las que se puede ir, y por cuál se empieza. */
  readonly extra?: readonly RouteObject[];
  readonly entry?: string;
  readonly role?: 'administrator' | 'coordinator_sst';
  /** La jerarquía puede caerse después (`down.hierarchy`). */
  readonly hierarchyFails?: boolean;
  /** Cambia los momentos de presencia del día. */
  readonly presence?: (points: MeasuredDay['presence']) => MeasuredDay['presence'];
}

export async function scene({
  route = ZONE_DAY,
  permissions = COORDINATOR,
  seen = SEEN,
  day = {},
  detail: overrides = {},
  single = false,
  license = LICENSE,
  before,
  down: fails = {},
  state = null,
  extra = [],
  entry,
  role = 'administrator',
  hierarchyFails = false,
  presence = (points) => points,
}: Scene = {}) {
  const f = await fixture([...permissions], {
    timeZone: 'America/Bogota',
    now: NOW,
    route: `/metrics${route}`,
    role,
    license,
  });
  const readable = permissions.includes('findings.read');
  const now: Seen[] = seen.map((each) => (readable ? each : { ...each, id: null }));
  const given = new Map<string, ClassificationItem[]>();
  const asked = { detail: [] as string[], history: [] as string[], day: 0 };
  /** El servidor rechaza el siguiente envío con este código. */
  const refuse: { code: string | null; status: number } = { code: null, status: 409 };
  const posted: { id: string; body: ClassificationBody }[] = [];
  /** El envío que espera en la red, y las lecturas del día que también esperan. */
  const held: {
    posts: Promise<void> | null;
    days: Promise<void> | null;
    details: Promise<void> | null;
    records: Promise<void> | null;
  } = { posts: null, days: null, details: null, records: null };
  /** Lecturas que fallan. */
  const down = { day: false, hierarchy: false, detail: false, records: false, ...fails };
  /**
   * El envío no tiene respuesta segura: se corta, no llega o llega un error de un intermediario.
   * `recorded`: aun así, el servidor lo registró.
   */
  const lost: { how: LostHow | null; recorded: boolean } = {
    how: null,
    recorded: true,
  };
  const position = (id: string) => Number(id.slice(-12));
  const answersOf = (id: string) => {
    const before = OUTCOME[now[position(id)]?.state ?? 'pending'] ?? null;
    return (
      given.get(id) ??
      (before === null || before === 'controlled_risk' ? [] : [classification(1, before)])
    );
  };
  const loop = loopServer(
    { lost, refuse, held, down },
    {
      organizationId: f.organizationId,
      user: { id: USER_A, name: 'Persona sintética' },
      lifecycleOf: (id) => {
        const found = now[position(id)];
        return found?.closed === true ? 'closed' : (LIFECYCLE[found?.state ?? 'pending'] ?? '');
      },
    },
  );
  /** Alguien registra una respuesta; con `body`, la persona en sesión la suya. */
  const answer = (id: string, outcome: string, body?: ClassificationBody) => {
    const items = answersOf(id);
    const other = classification(items.length + 1, outcome);
    const item =
      body === undefined
        ? other
        : {
            ...other,
            reason_category: body.reason_category ?? '',
            reason_text: body.reason_text ?? '',
            classified_by: { ...other.classified_by, user_id: USER_A },
          };
    given.set(id, [...items, item]);
    const at = position(id);
    const last = now[at];
    if (last !== undefined) now[at] = { ...last, state: stateOfOutcome(outcome) };
    // Con una acción en marcha, dejar de confirmarla la pone en pausa; confirmarla la retoma.
    if (loop.states.has(id))
      loop.states.set(
        id,
        outcome === 'confirmed' ? 'action_assigned' : 'suspended_by_reclassification',
      );
    return item;
  };
  server.use(
    http.get(`${API}/accreditation/measured-exposure`, async ({ request }) => {
      asked.day += 1;
      if (held.days !== null) await held.days;
      if (down.day) return apiError('internal_error', 500);
      const { searchParams } = new URL(request.url);
      const asksDay = searchParams.get('from') ?? '';
      const measuredNow = measuredDay({ ...day, seen: now, day: asksDay });
      const plain = { ...measuredNow, presence: presence(measuredNow.presence) };
      // El estado del lazo, como lo da el servidor.
      const observations = plain.observations.map((each) => ({
        ...each,
        ...(each.finding_state_id === null
          ? { lifecycle_state: LIFECYCLE[each.state] ?? '' }
          : {
              lifecycle_state: loop.stateOf(each.finding_state_id),
              closed: loop.stateOf(each.finding_state_id) === 'closed',
            }),
        ...(single ? { exposure_ms: null } : {}),
      }));
      const shown = single
        ? {
            ...plain,
            observations,
            bands: [],
            moments: [],
            presence: plain.presence.map((point) => ({ ...point, observation: null })),
          }
        : { ...plain, observations };
      const zone = measuredZone(
        ZONE,
        shown,
        single ? { single_occupancy: true, aggregation_minutes: 60 } : {},
      );
      const other = measuredZone(OTHER, measuredDay({ day: asksDay }));
      return HttpResponse.json(
        measured(searchParams.get('zone_id') === null ? [zone, other] : [zone]),
      );
    }),
    http.get(`${API}/loop/findings/:id`, async ({ params }) => {
      const id = String(params.id);
      asked.detail.push(id);
      if (down.detail) return apiError('internal_error', 500);
      const found = now[position(id)];
      const state = found?.state ?? 'pending';
      const items = answersOf(id);
      // Lo que el servidor leyó entonces, aunque llegue más tarde.
      if (held.details !== null) await held.details;
      return HttpResponse.json(
        detail({
          finding_state_id: id,
          subject_id: id,
          plant_id: PLANT,
          zone_id: ZONE,
          lifecycle_state: loop.stateOf(id),
          actions: loop.actionsOf(id),
          analyses: [],
          classification_outcome: OUTCOME[state] ?? null,
          classification_count: items.length,
          classifications: items,
          records: [],
          standard: {
            ...detail().standard,
            declared_text: 'Nadie dentro con la máquina en marcha (sintético).',
          },
          ...overrides,
        }),
      );
    }),
    ...(hierarchyFails
      ? [
          http.get(`${API}/hierarchy`, () =>
            down.hierarchy ? apiError('internal_error', 500) : undefined,
          ),
        ]
      : []),
    http.get(`${API}/loop/findings/:id/classifications`, ({ params }) => {
      const id = String(params.id);
      asked.history.push(id);
      return HttpResponse.json({
        finding_state_id: id,
        time_aggregated: false,
        aggregation_window_minutes: null,
        classifications: answersOf(id),
        review_resolutions: [],
      });
    }),
    http.post(`${API}/loop/findings/:id/classifications`, async ({ params, request }) => {
      const id = String(params.id);
      const body = (await request.json()) as ClassificationBody;
      posted.push({ id, body });
      if (held.posts !== null) await held.posts;
      if (refuse.code !== null)
        return apiError('invalid_request', refuse.status, { detailCode: refuse.code });
      if (answersOf(id).length > 0 && !body.reinforced_reason)
        return apiError('invalid_request', 400, { detailCode: 'loop_reason_required' });
      // Una confirmada no se vuelve a confirmar, y una en pausa solo se confirma.
      const from = loop.stateOf(id);
      const confirms = body.outcome === 'confirmed';
      if (
        (confirms && ['open', 'action_assigned', 'overdue'].includes(from)) ||
        (!confirms && from === 'suspended_by_reclassification')
      )
        return apiError('conflict', 409, { detailCode: 'loop_transition_not_allowed' });
      if (lost.how !== null && !lost.recorded) return noAnswer(lost.how);
      const item = answer(id, body.outcome ?? '', body);
      if (lost.how !== null) return noAnswer(lost.how);
      return HttpResponse.json(
        {
          finding_state_id: id,
          classification_id: item.classification_id,
          record_id: item.record_id,
          sequence_in_subject: item.sequence_in_subject,
          outcome: item.outcome,
          reason_category: body.reason_category,
          is_reclassification: item.is_reclassification,
          reinforced_reason: body.reinforced_reason,
          effect_on_loop: item.effect_on_loop,
          lifecycle_state: loop.stateOf(id),
          classification_count: item.sequence_in_subject,
          closed_with_later_different_classification: false,
          classified_at: item.classified_at,
          time_aggregated: false,
        },
        { status: 201 },
      );
    }),
  );
  server.use(...loop.handlers);
  before?.(loop);
  // Con enrutador de datos, como la aplicación: el asistente pide confirmar antes de salir.
  const router = createMemoryRouter(
    [
      {
        element: (
          <>
            <Outlet />
            <Browser />
          </>
        ),
        children: [
          { path: '/metrics', element: <Page /> },
          ...extra,
          { path: '*', element: <Elsewhere /> },
        ],
      },
    ],
    { initialEntries: [entry ?? { pathname: '/metrics', search: route, state }] },
  );
  const view = render(
    <SessionProvider store={f.session}>
      <ScreenQueryProvider cache={f.cache}>
        <RouterProvider router={router} />
      </ScreenQueryProvider>
    </SessionProvider>,
  );
  return { ...f, ...view, router, asked, posted, answer, held, refuse, lost, down, loop };
}

export type View = Awaited<ReturnType<typeof scene>>;

/** Deja salir lo que el último toque hubiera enviado. */
export const beat = () =>
  act(async () => {
    await new Promise((done) => {
      setTimeout(done, 60);
    });
  });

export function need<T>(found: T | null | undefined): T {
  if (found == null) throw new Error('Falta un elemento de la pantalla');
  return found;
}
export const part = (view: View, name: string) =>
  view.container.querySelector<HTMLElement>(`[data-part="${name}"]`);
export const one = (view: View, selector: string) =>
  need(view.container.querySelector<HTMLElement>(selector));
export const shown = (view: View, name: string) => waitFor(() => need(part(view, name)), WAIT);
export const search = () => new URL(screen.getByTestId('where').textContent, API).searchParams;
export const textarea = (view: View) => one(view, 'textarea') as HTMLTextAreaElement;
export const title = (view: View) => one(view, '[data-part="panel"] h2').textContent;
export const reviewing = (id: number) => `${ZONE_DAY}&ver=${findingId(id)}`;
export const submit = (view: View) => one(view, '[data-part="panel"] button[type="submit"]');

/** Espera a que el panel de `id` esté listo para responder o para leer. */
export async function ready(view: View, id: number) {
  await waitFor(() => {
    expect(search().get('ver')).toBe(findingId(id));
    expect(
      view.container.querySelector(
        '[data-part="panel"] :is([data-answer], [data-part$="read"], [data-part="fields"], [data-part="not_yours"], [data-part="cause"], [data-part="control_form"])',
      ),
    ).not.toBeNull();
  }, WAIT);
}

/** Retiene la red hasta que se suelta. */
/** Un registro de la detección con `photos` fotos que tienen imagen. */
export function withPhotos(photos: number): FindingDetail['records'][number] {
  const occurred = `${MEASURED_DAY}T13:20:00.000Z`;
  const [first] = detail().records;
  if (first === undefined) throw new Error('El ejemplo no trae ningún registro.');
  return {
    ...first,
    received_at: occurred,
    occurred_at: occurred,
    photos: Array.from({ length: photos }, (_, index) => ({
      photo_id: findingId(810 + index),
      photo_index: index,
      photo_role: index === 0 ? 'peak' : 'burst',
      segment_index: 0,
      classified_as: 'coexistence',
      camera_id: null,
      camera_code: 'CAM-SINT',
      frame_at: occurred,
      family: 'coexistence',
      standard: { standard_id: findingId(820), version: 1, title_es: 'Estándar sintético' },
      max_confidence: 0.81,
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

export function gate() {
  let open: () => void = () => undefined;
  const wait = new Promise<void>((resolve) => {
    open = resolve;
  });
  return {
    wait,
    open: () => {
      open();
    },
  };
}

/** Responde con una ayuda y cambia la frase que arma. */
export function respond(view: View, outcome = 'confirmed', help = 0) {
  fireEvent.click(one(view, `[data-answer="${outcome}"]`));
  fireEvent.click(need(view.container.querySelectorAll('[data-help]')[help]));
  fireEvent.change(textarea(view), { target: { value: SENTENCE } });
}

/** Pasa a otra de la misma zona por el teclado. */
export function press(view: View, key: string) {
  fireEvent.keyDown(need(part(view, 'panel')), { key });
}

/** El texto del botón de registrar, tras elegir una respuesta. */
export function submitTextOf(view: View, outcome: string): string {
  fireEvent.click(one(view, `[data-answer="${outcome}"]`));
  return submit(view).textContent;
}
