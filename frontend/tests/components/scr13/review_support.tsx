/**
 * Un día sintético que se puede clasificar (A-139): un servidor que recuerda lo registrado y cuenta
 * lo que se le pide, porque cada lectura del detalle queda en la auditoría.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import type { ReactNode } from 'react';
import { Route, Routes, useLocation, useNavigate } from 'react-router';
import { expect } from 'vitest';

import Page from '@/pages/scr13/metrics';
import { stateOfOutcome } from '@/pages/scr13/metrics/review/queue';
import type { MeasuredDay } from '@/ports/scr13Measured';
import type { ClassificationBody, ClassificationItem } from '@/ports/scr09Classify';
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
import { API, fixture, OTHER, WAIT, ZONE } from './support';

export const COORDINATOR = [
  'metrics.read',
  'findings.read',
  'findings.classify',
  'actions.manage',
  'evidence.read',
];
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
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output data-testid="where">{`${pathname}${search}`}</output>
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
  readonly role?: 'administrator' | 'coordinator_sst';
  /** La jerarquía puede caerse después (`down.hierarchy`). */
  readonly hierarchyFails?: boolean;
  /** Cambia los momentos de presencia del día. */
  readonly presence?: (points: MeasuredDay['presence']) => MeasuredDay['presence'];
}

/** Lo que le llega a la consola cuando la respuesta del servidor se pierde. */
async function noAnswer(how: 'network' | 'timeout' | 500 | 502 | 504) {
  if (how === 'timeout') await new Promise(() => undefined);
  return typeof how === 'number'
    ? new HttpResponse('<html>Bad Gateway</html>', {
        status: how,
        headers: { 'content-type': 'text/html' },
      })
    : HttpResponse.error();
}

export async function scene({
  route = ZONE_DAY,
  permissions = COORDINATOR,
  seen = SEEN,
  day = {},
  detail: overrides = {},
  single = false,
  role = 'administrator',
  hierarchyFails = false,
  presence = (points) => points,
}: Scene = {}) {
  const f = await fixture([...permissions], {
    timeZone: 'America/Bogota',
    now: NOW,
    route: `/metrics${route}`,
    role,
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
  } = { posts: null, days: null, details: null };
  /** Lecturas que fallan. */
  const down = { day: false, hierarchy: false, detail: false };
  /**
   * El envío no tiene respuesta segura: se corta, no llega o llega un error de un intermediario.
   * `recorded`: aun así, el servidor lo registró.
   */
  const lost: { how: 'network' | 'timeout' | 500 | 502 | 504 | null; recorded: boolean } = {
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
        lifecycle_state: each.closed ? 'closed' : (LIFECYCLE[each.state] ?? ''),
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
          lifecycle_state: found?.closed === true ? 'closed' : (LIFECYCLE[state] ?? ''),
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
          lifecycle_state: LIFECYCLE[stateOfOutcome(body.outcome ?? '')] ?? '',
          classification_count: item.sequence_in_subject,
          closed_with_later_different_classification: false,
          classified_at: item.classified_at,
          time_aggregated: false,
        },
        { status: 201 },
      );
    }),
  );
  const view = render(
    <>
      <Routes>
        <Route path="/metrics" element={<Page />} />
        <Route path="*" element={<Elsewhere />} />
      </Routes>
      <Browser />
    </>,
    { wrapper: f.Wrapper },
  );
  return { ...f, ...view, asked, posted, answer, held, refuse, lost, down };
}

export type View = Awaited<ReturnType<typeof scene>>;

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
      view.container.querySelector('[data-part="panel"] :is([data-answer], [data-part="read"])'),
    ).not.toBeNull();
  }, WAIT);
}

/** Retiene la red hasta que se suelta. */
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

export function respond(view: View, outcome = 'confirmed', category = 'real_coexistence') {
  fireEvent.click(one(view, `[data-answer="${outcome}"]`));
  fireEvent.click(one(view, `[data-category="${category}"]`));
  fireEvent.change(textarea(view), { target: { value: SENTENCE } });
}

/** El texto del botón de registrar, tras elegir una respuesta. */
export function submitTextOf(view: View, outcome: string): string {
  fireEvent.click(one(view, `[data-answer="${outcome}"]`));
  return submit(view).textContent;
}
