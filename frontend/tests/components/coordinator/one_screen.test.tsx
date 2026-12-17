/**
 * Una observación, una sola pantalla (A-141, R-1 y R-4): con el rol que responde, entre por donde
 * entre, termina en los cuatro pasos. Aquí se siguen **todos** los enlaces del código a una
 * observación y todas sus direcciones guardadas, y falla si alguno acaba en la pantalla anterior.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { Link, MemoryRouter, Route, Routes, useLocation, type RouteObject } from 'react-router';
import { beforeEach, describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { SCREENS } from '@/app/screens';
import Detail from '@/pages/scr08/detail';
import Inbox from '@/pages/scr08/inbox';
import Timeline from '@/pages/scr08/timeline';
import Classify from '@/pages/scr09/classify';
import Loop from '@/pages/scr09/loop';
import Closure from '@/pages/scr09/loop/closure';
import Reopening from '@/pages/scr09/loop/reopening';
import Unclosable from '@/pages/scr09/loop/unclosable';
import RootCause from '@/pages/scr11/root_cause';
import { FindingActions } from '@/pages/shared/FindingActions';
import type { Origin } from '@/pages/shared/observationOrigin';
import { text } from '@/texts';

import { apiError, exampleFor } from '../../msw/handlers';
import { server } from '../../msw/server';
import { findingId, MEASURED_DAY, type Seen } from '../../support/measured';
import { ASSIGNEES } from '../scr13/loop_server';
import {
  COORDINATOR,
  need,
  one,
  part,
  ready,
  respond,
  reviewing,
  scene,
  shown,
  submit,
  title,
  type Scene,
  type View,
} from '../scr13/review_support';
import { API, WAIT, ZONE } from '../scr13/support';
import { detail as full, signedAnalysis, validFinding } from '../scr08/detail_support';
import { gate as zoneGate } from '../scr08/support';
import { row } from './lists_support';

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
  server.use(
    http.get(`${API}/zones/:id/gates`, ({ params }) =>
      HttpResponse.json(zoneGate(String(params.id))),
    ),
    http.get(`${API}/zones/:id/regression`, ({ params }) =>
      HttpResponse.json({
        zone_id: params.id,
        state: 'current',
        marked_at: null,
        cause: null,
        catalog_version: null,
        model_version: null,
        affected_row_ids: null,
      }),
    ),
    http.get(`${API}/zones/:id/coverage/at`, ({ params, request }) =>
      HttpResponse.json({
        zone_id: params.id,
        instant: new URL(request.url).searchParams.get('instant'),
        state: 'observable',
        causes: [],
        layer: 'platform',
        clock_basis: 'platform',
        source_record_ids: [],
      }),
    ),
    http.get(`${API}/ledger/records/:id`, ({ params }) =>
      HttpResponse.json({ record_id: params.id, content: validFinding() }),
    ),
    // Sus otras páginas: aquí solo interesa cómo se vuelve de ellas.
    http.get(`${API}/loop/findings/:id/timeline`, () => apiError('not_found', 404)),
    http.get(`${API}/loop/findings/:id/root-cause-analyses/in-progress`, () =>
      apiError('not_found', 404),
    ),
  );
});

const PAGES: readonly RouteObject[] = [
  { path: '/findings/:finding_state_id', element: <Detail /> },
  { path: '/findings/:finding_state_id/classify', element: <Classify /> },
  { path: '/findings/:finding_state_id/loop', element: <Loop /> },
  { path: '/findings/:finding_state_id/loop/closure', element: <Closure /> },
  { path: '/findings/:finding_state_id/loop/unclosable', element: <Unclosable /> },
  { path: '/findings/:finding_state_id/loop/reopening', element: <Reopening /> },
  { path: '/findings/:finding_state_id/root-cause', element: <RootCause /> },
  { path: '/findings/:finding_state_id/timeline', element: <Timeline /> },
  { path: '/findings', element: <Inbox /> },
];
/** Las de la pantalla anterior, escritas aquí. */
const OLD = ['', '/classify', '/loop', '/loop/closure'] as const;
/** Las que son solo suyas: no repiten los pasos, y de ellas se vuelve a la observación. */
const OWN = ['/loop/unclosable', '/loop/reopening', '/root-cause', '/timeline'] as const;

const SEEN: readonly Seen[] = [
  { at: 500, state: 'pending', seconds: 12 },
  { at: 620, state: 'confirmed', seconds: 9 },
  { at: 700, state: 'confirmed', seconds: 9, closed: true },
  { at: 800, state: 'confirmed', seconds: 9 },
];
const OCCURRED = `${MEASURED_DAY}T13:20:00.000Z`;
const FOUND = { occurred_at: OCCURRED, subject_kind: 'finding' } as const;
const where = () => screen.getByTestId('where').textContent;
const back = () => {
  fireEvent.click(screen.getByRole('button', { name: 'atrás' }));
};
const ALL = [...COORDINATOR, 'catalog.read', 'labels.read', 'closure_attachments.read'];

const ACTION = {
  action_type: 'engineering',
  action_description: 'Instalar una barrera física en el acceso a la zona.',
  assignee_user_id: ASSIGNEES[0].user_id,
  deadline_days: 15,
};
const EVIDENCE = {
  description: 'Se instaló la barrera y se probó con la máquina detenida.',
  performed_by_role: 'Mantenimiento',
  performed_at: '2026-03-11T15:00:00.000Z',
  attachments: [],
};

/** Empieza en «Pendientes» de mentira, con un enlace a `to`. */
async function from(to: string, options: Scene & { readonly origin?: Origin | null } = {}) {
  const { origin = { from: 'pending', view: 't=to_review' }, ...rest } = options;
  const view = await scene({
    entry: '/pending',
    extra: [
      ...PAGES,
      {
        path: '/pending',
        element: (
          <Link to={to} state={origin === null ? null : { origin }} data-testid="door">
            {'abrir'}
          </Link>
        ),
      },
    ],
    seen: SEEN,
    permissions: ALL,
    role: 'coordinator_sst',
    ...rest,
    detail: { ...FOUND, ...rest.detail },
  });
  fireEvent.click(await screen.findByTestId('door', {}, WAIT));
  return view;
}
const steps = (id: number) => `/metrics?z=${ZONE}&d=${MEASURED_DAY}&ver=${findingId(id)}`;

/** Cada `/findings/${…}…` escrito en el código: adónde enlaza la consola. */
function linked(): ReadonlySet<string> {
  const files = (folder: string): string[] =>
    readdirSync(folder, { withFileTypes: true }).flatMap((each) =>
      each.isDirectory()
        ? files(join(folder, each.name))
        : /\.tsx?$/.test(each.name)
          ? [join(folder, each.name)]
          : [],
    );
  const found = new Set<string>();
  for (const file of files(resolve(import.meta.dirname, '../../../src')))
    for (const [, rest = ''] of readFileSync(file, 'utf8').matchAll(
      /`\/findings\/\$\{[^}]*\}([^`]*)`/g,
    ))
      found.add(rest);
  return found;
}

describe('una observación, una pantalla', { timeout: 60_000 }, () => {
  it('m_puerta_armada: ningún enlace a una observación se arma a trozos, ni lleva `whole` a mano', () => {
    const files = (folder: string): string[] =>
      readdirSync(folder, { withFileTypes: true }).flatMap((each) =>
        each.isDirectory()
          ? files(join(folder, each.name))
          : /\.tsx?$/.test(each.name)
            ? [join(folder, each.name)]
            : [],
      );
    const root = resolve(import.meta.dirname, '../../../src');
    const pieced: string[] = [];
    const marked: string[] = [];
    for (const file of files(root)) {
      const source = readFileSync(file, 'utf8');
      const name = file.slice(root.length + 1).replaceAll('\\', '/');
      if (
        /['"`]\/findings\/['"`]\s*\+|\/findings\/\$\{[^}]*\}[^`]*`\s*\+|['"]\/findings\/['"]\.concat/.test(
          source,
        )
      )
        pieced.push(name);
      // Solo la salida «Ver lo que hay de ella» lo pone; los demás enlaces lo heredan (`useWhole`).
      if (/whole:\s*true/.test(source)) marked.push(name);
    }
    expect(pieced).toEqual([]);
    expect(marked.sort()).toEqual([
      'pages/scr13/metrics/review/Review.tsx',
      'pages/shared/useWhole.ts',
    ]);
  });

  it('m_puerta_nueva: toda dirección de una observación se conoce, y los enlaces del código son esas', () => {
    const known = [...OLD, ...OWN].map((rest) => `/findings/:finding_state_id${rest}`).sort();
    const declared = SCREENS.flatMap((each) => each.route_groups.flatMap((group) => group.paths))
      .filter((path) => path.includes(':finding_state_id'))
      .sort();
    expect(declared).toEqual(known);
    const links = linked();
    expect(links.size).toBeGreaterThan(5);
    expect([...links].filter((rest) => ![...OLD, ...OWN].includes(rest as never))).toEqual([]);
  });

  it.each(OLD)('m_pantalla_anterior: /findings/:id%s abre los pasos, y se vuelve', async (rest) => {
    const view = await from(`/findings/${findingId(0)}${rest}`);
    await ready(view, 0);
    expect(where()).toBe(steps(0));
    expect(one(view, '[data-part="panel"]').dataset.step).toBe('answer');
    expect(part(view, 'back')?.textContent).toContain(text('coordinator.menu.pending'));
    // m_dos_auditorias: la lectura que dijo dónde estaba es la que se enseña.
    expect(view.asked.detail).toEqual([findingId(0)]);
    // m_bucle: «atrás» no vuelve a caer en la dirección anterior.
    back();
    await waitFor(() => {
      expect(where()).toBe('/pending');
    }, WAIT);
    await act(async () => {
      await new Promise((done) => setTimeout(done, 50));
    });
    expect(where()).toBe('/pending');
  });

  it('en el paso que toca, según esté el lazo; al volver a abrirla se vuelve a leer', async () => {
    for (const [id, step] of [
      [1, 'action'],
      [2, 'closure'],
    ] as const) {
      const view = await from(`/findings/${findingId(id)}/loop`);
      await ready(view, id);
      expect(one(view, '[data-part="panel"]').dataset.step).toBe(step);
      back();
      fireEvent.click(await screen.findByTestId('door', {}, WAIT));
      await ready(view, id);
      expect(view.asked.detail).toHaveLength(2);
      view.unmount();
    }
  });

  it('m_sin_origen: una dirección guardada vuelve al día de su zona', async () => {
    const view = await from(`/findings/${findingId(0)}`, { origin: null });
    await ready(view, 0);
    fireEvent.click(need(part(view, 'back')));
    expect(where()).toBe(`/metrics?z=${ZONE}&d=${MEASURED_DAY}&obs=${findingId(0)}`);
  });

  it.each(OWN)('m_calle_ciega: de %s se vuelve a la observación', async (rest) => {
    const view = await from(`/findings/${findingId(1)}${rest}`);
    fireEvent.click(await shown(view, 'to_steps'));
    await ready(view, 1);
    expect(where()).toBe(steps(1));
    expect(part(view, 'back')?.textContent).toContain(text('coordinator.menu.pending'));
  });

  it('m_gerente_pierde: quien no responde sigue en la pantalla de siempre', async () => {
    for (const permissions of [
      ['findings.read', 'evidence.read', 'metrics.read', 'hierarchy.read'],
      // Y quien responde pero no puede leer el día medido.
      ALL.filter((key) => key !== 'metrics.read'),
    ]) {
      const view = await from(`/findings/${findingId(0)}`, { permissions });
      await screen.findByRole('heading', { name: text('scr08.detail.summary') }, WAIT);
      expect(where()).toBe(`/findings/${findingId(0)}`);
      expect(view.asked.detail).toHaveLength(1);
      view.unmount();
    }
  });

  it('m_sin_episodio: una dudosa no está en ningún día y se abre en los mismos pasos, sin pedirlo', async () => {
    const view = await from(`/findings/${findingId(1)}/loop`, {
      detail: { occurred_at: OCCURRED, subject_kind: 'detection' },
    });
    await ready(view, 1);
    expect(where()).toBe(`${steps(1)}&dudosa=1`);
    expect(view.asked.detail).toHaveLength(1);
    expect(view.asked.day).toBe(0);
  });

  it('m_sin_salida: si en el día no está, se puede ver lo que hay de ella, sin dar vueltas', async () => {
    const lost = findingId(88);
    const view = await from(`/findings/${lost}`);
    fireEvent.click(await shown(view, 'whole'));
    await screen.findByRole('heading', { name: text('scr08.detail.summary') }, WAIT);
    expect(where()).toBe(`/findings/${lost}`);
    // Y desde ahí se puede responder: sus pasos no la devuelven al día.
    fireEvent.click(one(view, '[data-answer="confirmed"]'));
    await screen.findByRole('form', { name: text('scr09.classify.form') }, WAIT);
    expect(where()).toBe(`/findings/${lost}/classify`);
    fireEvent.click(screen.getByRole('link', { name: text('scr09.loop.title') }));
    await screen.findByRole('heading', { name: text('scr09.loop.title') }, WAIT);
    expect(where()).toBe(`/findings/${lost}/loop`);
  });

  it('m_fuga_whole: abierta a propósito, todas sus salidas siguen en la pantalla de siempre', async () => {
    const lost = findingId(88);
    // Con la causa raíz que responde, para volver desde ella.
    server.use(
      http.get(`${API}/loop/findings/:id/root-cause-analyses/in-progress`, () =>
        HttpResponse.json(
          exampleFor(
            'in_progress_loop_findings__finding_state_id__root_cause_analyses_in_progress_get',
          ) as never,
        ),
      ),
    );
    const view = await from(`/findings/${lost}`, {
      detail: { ...FOUND, analyses: [signedAnalysis()], lifecycle_state: 'closed' },
    });
    fireEvent.click(await shown(view, 'whole'));
    await screen.findByRole('heading', { name: text('scr08.detail.summary') }, WAIT);
    const stays = async (selector: string, path: string) => {
      fireEvent.click(await waitFor(() => one(view, selector), WAIT));
      await waitFor(() => {
        expect(where()).toBe(path);
      }, WAIT);
      // Un momento después sigue ahí: ninguna puerta la devolvió al día.
      await act(async () => {
        await new Promise((done) => setTimeout(done, 50));
      });
      expect(where()).toBe(path);
    };
    await stays('[data-part="timeline_link"]', `/findings/${lost}/timeline`);
    await stays('[data-part="to_steps"]', `/findings/${lost}`);
    await stays('[data-part="root_cause_link"]', `/findings/${lost}/root-cause`);
    await stays('[data-part="to_steps"]', `/findings/${lost}`);
    await stays('[data-part="loop_link"]', `/findings/${lost}/loop`);
    for (const rest of ['/loop/closure', '/loop/reopening']) {
      act(() => {
        void view.router.navigate(`/findings/${lost}${rest}`, { state: { whole: true } });
      });
      await stays(`a[href="/findings/${lost}/loop"]`, `/findings/${lost}/loop`);
    }
  });

  it('m_fuga_whole: los accesos de la cola llevan el modo, y sin él no lo llevan', () => {
    const Probe = () => <output data-testid="state">{JSON.stringify(useLocation().state)}</output>;
    for (const whole of [true, false]) {
      const view = render(
        <MemoryRouter
          initialEntries={[{ pathname: '/aqui', state: whole ? { whole: true } : null }]}
        >
          <Routes>
            <Route
              path="/aqui"
              element={
                <FindingActions findingId={findingId(1)} state="open" permissions={new Set(ALL)} />
              }
            />
            <Route path="*" element={<Probe />} />
          </Routes>
        </MemoryRouter>,
      );
      fireEvent.click(view.container.querySelector('a[data-access="loop"]') ?? document.body);
      expect(JSON.parse(screen.getByTestId('state').textContent) as unknown).toEqual(
        whole ? { whole: true } : {},
      );
      view.unmount();
    }
  });

  it('m_lectura_cedida: si la pantalla a la que lleva no se abre, la lectura no sirve a otra apertura', async () => {
    const view = await scene({
      entry: '/pending',
      extra: [
        ...PAGES,
        { path: '/pending', element: <Link to={`/findings/${findingId(0)}`} data-testid="door" /> },
      ],
      seen: SEEN,
      permissions: ALL,
      role: 'coordinator_sst',
      detail: FOUND,
    });
    view.down.day = true;
    fireEvent.click(await screen.findByTestId('door', {}, WAIT));
    await waitFor(() => {
      expect(where()).toBe(steps(0));
    }, WAIT);
    expect(view.asked.detail).toHaveLength(1);
    act(() => {
      view.clock.advance(6_000);
    });
    view.down.day = false;
    act(() => {
      void view.router.navigate('/pending');
    });
    act(() => {
      void view.router.navigate(steps(0));
    });
    await ready(view, 0);
    expect(view.asked.detail).toHaveLength(2);
  });

  it('m_lectura_vieja: la lectura que dijo dónde estaba vale una vez; al volver a abrirla se vuelve a leer', async () => {
    const view = await from(`/findings/${findingId(0)}`);
    await ready(view, 0);
    back();
    await screen.findByTestId('door', {}, WAIT);
    act(() => {
      void view.router.navigate(steps(0));
    });
    await ready(view, 0);
    expect(view.asked.detail).toHaveLength(2);
  });

  it('m_bandeja_anterior: la búsqueda abre los pasos desde cada enlace de la fila y se vuelve a ella', async () => {
    server.use(
      http.get(`${API}/loop/findings`, () =>
        HttpResponse.json({
          items: [
            row(0, `${MEASURED_DAY}T08:20`),
            row(1, `${MEASURED_DAY}T10:20`, {
              lifecycle_state: 'open',
              classification_outcome: 'confirmed',
            }),
            row(5, `${MEASURED_DAY}T11:20`, { subject_kind: 'detection', lifecycle_state: 'open' }),
            row(6, `${MEASURED_DAY}T11:30`, {
              subject_kind: 'detection',
              lifecycle_state: 'in_review',
            }),
          ],
          zones: [],
          partitions: [],
          next_cursor: null,
        }),
      ),
    );
    const view = await from('/findings');
    const table = within(await screen.findByRole('table', {}, WAIT));
    const links = table.getAllByRole('link').map((each) => each.getAttribute('href'));
    expect(links).toEqual([
      ...[0, 0, 1, 1, 1].map(steps),
      ...[5, 5, 5, 6, 6].map((id) => `${steps(id)}&dudosa=1`),
    ]);
    expect(one(view, '[data-part="labels_link"]').getAttribute('href')).toBe('/findings/labels');
    fireEvent.click(one(view, `[href="${steps(1)}"][data-access="reclassify"]`));
    await ready(view, 1);
    // Ya para cambiar la respuesta.
    expect(title(view)).toBe(text('scr13_review.adjust.title'));
    expect(part(view, 'back')?.textContent).toContain(text('scr09.one_screen.place.search'));
    fireEvent.click(need(part(view, 'back')));
    expect(where()).toBe('/findings');
  });

  it('m_busqueda_muda: al volver a la búsqueda dice lo que quedó registrado, una sola vez', async () => {
    server.use(
      http.get(`${API}/loop/findings`, () =>
        HttpResponse.json({
          items: [row(0, `${MEASURED_DAY}T08:20`)],
          zones: [],
          partitions: [],
          next_cursor: null,
        }),
      ),
    );
    const view = await from('/findings', { seen: SEEN.slice(0, 1) });
    const open = async () => {
      fireEvent.click(
        await waitFor(() => need(view.container.querySelector(`a[href="${steps(0)}"]`)), WAIT),
      );
      await ready(view, 0);
    };
    await open();
    respond(view);
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(where()).toBe('/findings');
    }, WAIT);
    expect((await shown(view, 'registered')).dataset.kind).toBe('answer');
    await open();
    fireEvent.click(need(part(view, 'back')));
    await screen.findByRole('table', {}, WAIT);
    expect(part(view, 'registered')).toBeNull();
  });
});

describe('nada de la pantalla anterior se pierde', { timeout: 60_000 }, () => {
  /** Cada dato con su nombre, sin las fotos, que en los pasos están arriba. */
  const data = (root: Element) =>
    [...root.querySelectorAll('dt')]
      .filter((each) => each.closest('[data-part="episode_photo_panel"]') === null)
      .map((each) => `${each.textContent}=${each.nextElementSibling?.textContent ?? ''}`);
  const headings = (root: Element) =>
    [...root.querySelectorAll('h2, h3, h4')]
      .filter((each) => each.closest('[data-part="finding_photo"]') === null)
      .map((each) => each.textContent);

  it('m_dato_perdido: el desplegable tiene cada dato y cada sección del detalle de siempre', async () => {
    const extra = { ...FOUND, records: full().records, analyses: [signedAnalysis()] };
    const old = await from(`/findings/${findingId(1)}`, {
      detail: extra,
      permissions: ['findings.read', 'evidence.read', 'coverage.read', 'hierarchy.read'],
    });
    await screen.findByRole('heading', { name: text('scr08.detail.summary') }, WAIT);
    await waitFor(() => {
      expect(part(old, 'contract')).not.toBeNull();
      expect(part(old, 'reason_text')).not.toBeNull();
    }, WAIT);
    const main = need(old.container.querySelector('main'));
    const expected = data(main);
    const sections = headings(main).filter((each) => each !== text('scr08.detail.history'));
    expect(expected.length).toBeGreaterThan(15);
    const reason = part(old, 'reason_text')?.textContent ?? '';
    old.unmount();

    const view = await scene({
      route: reviewing(1),
      seen: SEEN,
      detail: extra,
      permissions: [...ALL, 'coverage.read'],
      role: 'coordinator_sst',
    });
    await ready(view, 1);
    // m_audita_de_mas: cerrado, no pide nada.
    expect(view.asked.history).toHaveLength(0);
    expect(part(view, 'full_detail')).toBeNull();
    fireEvent.click(one(view, '[data-part="technical"] > summary'));
    const fold = await shown(view, 'technical_content');
    await waitFor(() => {
      expect(part(view, 'contract')).not.toBeNull();
      expect(within(fold).getByText(reason)).not.toBeNull();
    }, WAIT);
    // Los de la respuesta se dicen con las palabras del lazo, en su sección.
    const told = new Set(data(fold));
    const answer = new Set(
      ['reason', 'classified_at', 'classified_by', 'role'].map((key) =>
        text(`scr08.detail.${key}`),
      ),
    );
    expect(
      expected.filter((each) => !told.has(each) && !answer.has(each.split('=')[0] ?? '')),
    ).toEqual([]);
    expect(sections.filter((each) => !headings(fold).includes(each))).toEqual([]);
    expect(fold.textContent).toContain(text('scr09.classify.history'));
    expect(fold.textContent).toContain(text('scr09.closure.history'));
    expect(view.asked.detail).toHaveLength(1);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_plazo_escondido: en el paso 3, quién responde y el último día, con su aviso', async () => {
    const open = async (changes: NonNullable<Scene['detail']> = {}) => {
      const view = await scene({
        route: reviewing(1),
        seen: SEEN,
        detail: changes,
        before: (loop) => {
          loop.assign(findingId(1), ACTION);
        },
      });
      await ready(view, 1);
      return view;
    };
    const calm = await open();
    const owed = need(part(calm, 'owed'));
    expect(owed.textContent).toContain(`Responde ${ASSIGNEES[0].display_name}`);
    // El fin exclusivo es la medianoche del 25: el último día es el 24.
    expect(owed.textContent).toContain('vence el martes 24 de marzo');
    expect(owed.querySelector('[data-icon]')?.getAttribute('data-icon')).toBe('open');
    calm.unmount();
    const late = await open({ lifecycle_state: 'overdue', overdue_days: 2 });
    expect(part(late, 'owed')?.textContent).toContain('venció el martes 24 de marzo');
    expect(part(late, 'owed')?.querySelector('[data-icon]')?.getAttribute('data-icon')).toBe(
      'overdue',
    );
  });

  const EVIDENCES = async (view: View) => {
    await ready(view, 1);
    expect(one(view, '[data-part="panel"]').dataset.step).toBe('closure');
    fireEvent.click(one(view, '[data-step="evidence"]'));
    return shown(view, 'more_evidence');
  };
  const proven = (loop: View['loop']) => {
    loop.assign(findingId(1), ACTION);
    loop.prove(findingId(1), EVIDENCE);
  };

  it('m_una_sola_evidencia: se puede añadir otra, con su nota, y si es igual se avisa antes', async () => {
    const view = await scene({ route: reviewing(1), seen: SEEN, before: proven });
    fireEvent.click(await EVIDENCES(view));
    const field = (name: string) => one(view, `[name="${name}"]`);
    const write = (name: string, value: string) => {
      fireEvent.change(field(name), { target: { value } });
    };
    expect(title(view)).toBe(text('scr13_steps.evidence.title_more'));
    write('description', 'Se volvió a probar una semana después y sigue en su sitio.');
    write('performed_by_role', 'Mantenimiento');
    write('verification_note', 'Se comprobó en los dos turnos con la máquina detenida.');
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.loop.posted.filter((each) => each.kind === 'evidence')).toHaveLength(1);
    }, WAIT);
    expect(view.loop.posted.at(-1)?.body).toMatchObject({
      verification_note: 'Se comprobó en los dos turnos con la máquina detenida.',
    });
    // Con dos registradas, sigue la firma.
    await waitFor(() => {
      expect(one(view, '[data-part="panel"]').dataset.step).toBe('closure');
    }, WAIT);
  });

  it('m_resultado_perdido: lo que se espera de la acción y la nota del cierre, plegados y opcionales', async () => {
    const expected = 'Que nadie pueda entrar con la máquina en marcha.';
    const view = await scene({ route: reviewing(1), seen: SEEN.slice(0, 2) });
    await ready(view, 1);
    fireEvent.click(one(view, '[data-action-type="engineering"]'));
    expect(one(view, '[data-part="more_expected_outcome"]').hasAttribute('open')).toBe(false);
    const write = (name: string, value: string) => {
      fireEvent.change(one(view, `[name="${name}"]`), { target: { value } });
    };
    write('action_description', ACTION.action_description);
    // En dos líneas no se puede: se dice, y no sale.
    write('expected_outcome', 'Que nadie entre.\nNunca.');
    fireEvent.click(one(view, '[data-days="15"]'));
    await waitFor(() => {
      expect(one(view, `option[value="${ACTION.assignee_user_id}"]`)).not.toBeNull();
    }, WAIT);
    write('assignee_user_id', ACTION.assignee_user_id);
    fireEvent.click(submit(view));
    expect(view.loop.posted).toHaveLength(0);
    write('expected_outcome', expected);
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.loop.posted.at(-1)?.body).toMatchObject({ expected_outcome: expected });
    }, WAIT);
    view.unmount();

    const closing = await scene({ route: reviewing(1), seen: SEEN, before: proven });
    await ready(closing, 1);
    fireEvent.change(one(closing, '[name="verification_note"]'), {
      target: { value: 'Se comprobó en los dos turnos de la semana.' },
    });
    fireEvent.click(submit(closing));
    await waitFor(() => {
      expect(closing.loop.posted.at(-1)?.body).toMatchObject({
        verification_note: 'Se comprobó en los dos turnos de la semana.',
      });
    }, WAIT);
  });

  it('m_evidencia_repetida: la igual a la última no sale al primer toque', async () => {
    const view = await scene({ route: reviewing(1), seen: SEEN, before: proven });
    fireEvent.click(await EVIDENCES(view));
    for (const [name, value] of [
      ['description', EVIDENCE.description],
      ['performed_by_role', EVIDENCE.performed_by_role],
    ] as const)
      fireEvent.change(one(view, `[name="${name}"]`), { target: { value } });
    fireEvent.click(submit(view));
    expect(await shown(view, 'repeated')).not.toBeNull();
    expect(view.loop.posted.filter((each) => each.kind === 'evidence')).toHaveLength(0);
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.loop.posted.filter((each) => each.kind === 'evidence')).toHaveLength(1);
    }, WAIT);
  });
});
