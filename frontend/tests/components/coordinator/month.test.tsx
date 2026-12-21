/**
 * «Informes» y «Reunión del mes» del coordinador SST (R-16). Datos sintéticos: cinco zonas, dos en
 * uso, y meses con y sin informe sellado.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { createMemoryRouter, Link, Outlet, RouterProvider, useLocation } from 'react-router';
import { describe, expect, it, vi } from 'vitest';
import { axe } from 'vitest-axe';

import Reports from '@/pages/scr12/reports';
import { descriptor } from '@/pages/scr12/descriptor';
import Month from '@/pages/scr12/month';
import { meetingZones, monthAt, monthsOf, shiftMonth } from '@/pages/scr12/month/months';
import Metrics from '@/pages/scr13/metrics';
import { duration, fill, percent } from '@/pages/scr13/metrics/format';
import type { PendingWork } from '@/ports/scr08Pending';
import type { SealedMonth } from '@/ports/scr12Monthly';
import type { MeasuredSummaryZone } from '@/ports/scr13Measured';
import type { ZoneStanding } from '@/ports/zoneStanding';
import { ScreenQueryProvider } from '@/state/query';
import { SessionProvider } from '@/state/session';
import { screenTextFiles, text } from '@/texts';

import { apiError, exampleFor } from '../../msw/handlers';
import { server } from '../../msw/server';
import { changeDate } from '../../support/dateFields';
import {
  band,
  datesBetween,
  futureDay,
  summary,
  summaryDay,
  summaryZone,
} from '../../support/measured_summary';
import { API, fixture, PLANT, WAIT } from '../scr13/support';
import { COORDINATOR, workOf, ZONES } from './support';

const NOW = Date.parse('2026-03-11T15:00:00.000Z');
const [FIRST = '', SECOND = '', THIRD = ''] = ZONES;
const zoneName = (index: number) => `Zona sintética ${String(index + 1)}`;
const PERSON = '0190a1b2-0000-7000-8000-0000000000e1';

function zoneOf(zone_id: string, changes: Partial<ZoneStanding> = {}): ZoneStanding {
  return {
    plant_id: PLANT,
    zone_id,
    in_use: true,
    not_in_use: null,
    mounting_status: 'approved',
    mounting_decided_at: null,
    usage_status: 'approved',
    usage_decided_at: null,
    node_assigned: true,
    last_heartbeat_at: '2026-03-11T14:59:00.000Z',
    reporting: true,
    catalog_version: 7,
    scope_record: false,
    site_test_closed_at: null,
    site_test_repeat: false,
    usage_basis: 'unrecorded',
    agreement_approved_at: null,
    ...changes,
  };
}
const UNUSED = {
  in_use: false,
  not_in_use: 'usage_not_approved',
  usage_status: 'pending',
  usage_basis: null,
} as const;
/** La primera y la segunda, en uso; las demás, no. */
const STANDINGS = ZONES.map((id, index) => zoneOf(id, index < 2 ? {} : UNUSED));

function sealedMonth(zone: string, period: string, more: Partial<SealedMonth> = {}): SealedMonth {
  const index = ZONES.indexOf(zone);
  return {
    package_id: `0190a1b2-0000-7000-8000-0000${period.replace('-', '')}0${String(index)}`,
    plant_id: PLANT,
    zone_id: zone,
    period,
    generated_at: '2026-02-01T10:35:00.000Z',
    findings_summary: {
      received: 40,
      classified: 38,
      confirmed: 11,
      discarded: 5,
      closed: 7,
      overdue: 2,
      unclosable: 0,
      reopened: 0,
    },
    open_commitments: 0,
    ...more,
  };
}

const groups = (zone_id: string, changes: Partial<PendingWork['zones'][number]> = {}) => ({
  zone_id,
  to_review: 0,
  doubtful: 0,
  without_action: 0,
  in_progress: 0,
  overdue: 0,
  ...changes,
});
/** 17 sin acción en las dos zonas en uso y 4 más en una que no entra. */
const WORK = workOf({
  without_action: 21,
  to_review: 5,
  doubtful: 1,
  overdue: 2,
  in_progress: 1,
  zones: [
    groups(FIRST, { without_action: 12, to_review: 5, overdue: 1, doubtful: 1 }),
    groups(SECOND, { without_action: 5, overdue: 1, in_progress: 1 }),
    groups(THIRD, { without_action: 4 }),
  ],
});

/** El mes de una zona: `missing` días sin dato y, en los demás, `seconds` de exposición. */
function measuredMonth(
  zone: string,
  from: string,
  to: string,
  { seconds = 30, missing = 0, confirmed = 1 } = {},
): MeasuredSummaryZone {
  const today = '2026-03-11';
  return summaryZone(
    zone,
    datesBetween(from, to).map((day, index) =>
      day > today
        ? futureDay(day)
        : index < missing
          ? summaryDay(day, { received: 0 })
          : summaryDay(day, { seconds, confirmed }),
    ),
    { bands: [band('06:00', '14:00', 95, 40), band('14:00', '06:00', 215, 80)] },
  );
}

interface Options {
  readonly route?: string;
  readonly standings?: readonly ZoneStanding[] | 'fails';
  readonly reviews?: readonly SealedMonth[];
  readonly work?: PendingWork | 'fails';
  /** Los meses con datos en el resumen de exposición. */
  readonly measured?: readonly string[];
  readonly missing?: number;
  /** Lecturas que fallan desde que se pone a `true`. */
  readonly failing?: { now: boolean };
  /** Cuántas se cerraron y cuántas acciones hay abiertas; 1 y 2 si no se dice. */
  readonly many?: number;
  readonly partitions?: boolean;
  readonly truncated?: boolean;
  /** Las zonas de la organización; las cinco de siempre si no se dice. */
  readonly all?: readonly string[];
  /** Lecturas que esperan a que se resuelva su promesa. */
  readonly held?: Partial<Record<'before' | 'pending' | 'exposure' | 'actions', Promise<void>>>;
  /** El resumen que pide esta zona no llega. */
  readonly unreadable?: string;
  /** Desde qué día cuenta cada zona (A-152). */
  readonly since?: Readonly<Record<string, string>>;
}

function Where() {
  const { pathname, search } = useLocation();
  return (
    <>
      <output data-testid="where">{`${pathname}${search}`}</output>
      <Link to="/reports/month" data-testid="to_month">
        {'Mes'}
      </Link>
    </>
  );
}

async function open({
  route = '/reports/month',
  standings = STANDINGS,
  reviews = [],
  work = WORK,
  measured = ['2026-03'],
  missing = 0,
  failing = { now: false },
  many,
  partitions = false,
  truncated = false,
  all = ZONES,
  held = {},
  unreadable,
  since = {},
}: Options = {}) {
  const unread = partitions ? [{ plant_id: PLANT, notice: 'projection_rebuilding' }] : [];
  const f = await fixture([...COORDINATOR], {
    timeZone: 'America/Bogota',
    now: NOW,
    route,
    zones: all,
    role: 'coordinator_sst',
  });
  const asked = {
    summary: [] as string[],
    closed: [] as string[],
    closedZones: [] as string[][],
    people: [] as string[],
  };
  const written: { path: string; body: unknown }[] = [];
  const commitments: Record<string, unknown>[] = [];
  const example = exampleFor('list_closed_findings_loop_closed_findings_get') as {
    items: Record<string, unknown>[];
  };
  const inbox = exampleFor('list_findings_loop_findings_get') as {
    items: Record<string, unknown>[];
  };
  const action = { summary: 'Poner un tope a la guarda', assignee_role: 'line_manager' };
  server.use(
    http.get(`${API}/zones/standing`, () =>
      standings === 'fails'
        ? apiError('internal_error', 500)
        : HttpResponse.json({ zones: standings }),
    ),
    http.get(`${API}/loop/pending`, async () => {
      await held.pending;
      return work === 'fails' ? apiError('internal_error', 500) : HttpResponse.json(work);
    }),
    http.get(`${API}/accreditation/monthly-reviews`, () =>
      failing.now ? apiError('internal_error', 500) : HttpResponse.json(reviews),
    ),
    http.get(`${API}/accreditation/measured-exposure/summary`, async ({ request }) => {
      await held.exposure;
      if (new URL(request.url).searchParams.get('from') === '2026-02-01') await held.before;
      const { searchParams } = new URL(request.url);
      const [from, to] = [searchParams.get('from') ?? '', searchParams.get('to') ?? ''];
      const wanted = searchParams.getAll('zone_id');
      asked.summary.push(`${from}/${to}/${wanted.join(',') || 'todas'}`);
      // Como el servidor: 155 zona-días entre las que se piden.
      if ((wanted.length || all.length) * datesBetween(from, to).length > 155)
        return apiError('period_too_long', 400);
      if (unreadable !== undefined && wanted.includes(unreadable))
        return apiError('internal_error', 500);
      const has = measured.includes(from.slice(0, 7));
      return HttpResponse.json(
        summary(
          from,
          to,
          (wanted.length === 0 ? all : wanted).map((zone) => {
            const index = all.indexOf(zone);
            const first = since[zone] ?? null;
            const starts = first !== null && first > from && first <= to ? first : from;
            const month = measuredMonth(zone, starts, to, {
              seconds: 30 * (index + 1),
              confirmed: index + 1,
              missing: has ? (index === 0 ? missing : 0) : 31,
            });
            return { ...month, counts_from: first };
          }),
        ),
      );
    }),
    http.get(`${API}/loop/closed-findings/summary`, ({ request }) => {
      asked.closed.push(new URL(request.url).searchParams.get('closed_in') ?? '');
      return HttpResponse.json({
        zones: [],
        closed_in_month: partitions
          ? []
          : [
              { zone_id: FIRST, closed: many ?? 2 },
              { zone_id: THIRD, closed: 9 },
            ],
        controlled_days: [],
        next_before: null,
        partitions: unread,
      });
    }),
    http.get(`${API}/loop/closed-findings`, ({ request }) => {
      // Solo las de las zonas de la reunión: las pide el puerto.
      asked.closedZones.push(new URL(request.url).searchParams.getAll('zone_id'));
      return HttpResponse.json({
        items: Array.from({ length: partitions ? 0 : (many ?? 1) }, (_, index) => ({
          ...example.items[0],
          finding_state_id: `0190a1b2-0000-7000-8000-000000009${String(100 + index)}`,
          zone_id: FIRST,
          lifecycle_state: 'closed',
          closed_at: '2026-03-10T04:30:00.000Z',
          action: { ...action, has_evidence: true },
        })),
        partitions: unread,
        next_cursor: null,
      });
    }),
    http.get(`${API}/loop/findings`, async ({ request }) => {
      await held.actions;
      const states = new URL(request.url).searchParams.getAll('lifecycle_state');
      return HttpResponse.json({
        items: (partitions
          ? []
          : many === undefined
            ? states
            : Array.from({ length: many }, () => 'action_assigned')
        ).map((lifecycle_state, index) => ({
          ...inbox.items[0],
          finding_state_id: `0190a1b2-0000-7000-8000-000000008${String(100 + index)}`,
          zone_id: FIRST,
          lifecycle_state,
          due_at: lifecycle_state === 'overdue' ? '2026-03-09T05:00:00Z' : '2026-03-21T05:00:00Z',
          action: {
            ...action,
            has_evidence: false,
            control_review_due_at: lifecycle_state === 'overdue' ? '2026-03-20T15:00:00Z' : null,
          },
        })),
        zones: [],
        partitions: unread,
        next_cursor: null,
      });
    }),
    http.get(`${API}/accreditation/commitments`, ({ request }) => {
      if (failing.now) return apiError('internal_error', 500);
      const zone = new URL(request.url).searchParams.get('zone_id');
      return HttpResponse.json(commitments.filter((item) => item.zone_id === zone));
    }),
    http.get(`${API}/accreditation/monthly-packages/:id/responsibles`, ({ params }) => {
      asked.people.push(String(params.id));
      return HttpResponse.json({
        items: [{ user_id: PERSON, display_name: 'Persona sintética', roles: ['line_manager'] }],
        truncated,
      });
    }),
    http.post(`${API}/accreditation/monthly-packages/:id/commitments`, async ({ request }) => {
      const body = (await request.json()) as { commitments: Record<string, unknown>[] };
      const path = new URL(request.url).pathname;
      written.push({ path, body });
      const row = reviews.find((each) => path.includes(each.package_id));
      const made = {
        ...body.commitments[0],
        commitment_id: '0190a1b2-0000-7000-8000-000000000a01',
        package_id: row?.package_id,
        zone_id: row?.zone_id,
        period: row?.period,
        state: 'open',
        recorded_at: '2026-03-11T15:00:00.000Z',
        record_id: '0190a1b2-0000-7000-8000-000000000a02',
        closed_note: null,
        closed_at: null,
      };
      commitments.push(made);
      return HttpResponse.json(
        {
          commitment_batch_id: '0190a1b2-0000-7000-8000-000000000a03',
          record_id: made.record_id,
          package_id: made.package_id,
          zone_id: made.zone_id,
          commitments: [made],
        },
        { status: 201 },
      );
    }),
  );
  // El enrutador de datos, como en la aplicación: es el que sabe detener una salida.
  const router = createMemoryRouter(
    [
      {
        element: (
          <>
            <Outlet />
            <Where />
          </>
        ),
        children: [
          { path: '/reports', element: <Reports /> },
          { path: '/reports/month', element: <Month /> },
          { path: '/metrics', element: <Metrics /> },
          { path: '*', element: null },
        ],
      },
    ],
    { initialEntries: [route] },
  );
  const view = render(
    <SessionProvider store={f.session}>
      <ScreenQueryProvider cache={f.cache}>
        <RouterProvider router={router} />
      </ScreenQueryProvider>
    </SessionProvider>,
  );
  const part = (name: string) => view.container.querySelector<HTMLElement>(`[data-part="${name}"]`);
  const shown = (name: string) =>
    waitFor(() => {
      const found = part(name);
      if (found === null) throw new Error(`falta ${name}`);
      return found;
    }, WAIT);
  const figure = (id: string) => view.container.querySelector(`[data-figure="${id}"]`)?.textContent;
  return { ...view, asked, written, part, shown, figure, clock: f.clock, cache: f.cache };
}

const months = () =>
  within(screen.getByLabelText(text('scr12_month.month')))
    .getAllByRole('option')
    .map((option) => option.textContent);

describe('Informes del coordinador', { timeout: 60_000 }, () => {
  it('m_dos_entradas: la reunión del mes y el expediente, sin el resumen ni los indicadores', async () => {
    const view = await open({ route: '/reports' });
    await screen.findByRole('heading', { name: text('coordinator.menu.reports'), level: 1 }, WAIT);
    const entries = [...view.container.querySelectorAll('a[data-slot]')].map((link) => [
      link.getAttribute('data-slot'),
      link.getAttribute('href'),
    ]);
    expect(entries).toEqual([
      ['SCR-12:month', '/reports/month'],
      ['SCR-14:exports', '/exports'],
    ]);
    expect(await axe(view.container)).toHaveNoViolations();
  });
});

describe('Reunión del mes · el mes en curso', { timeout: 60_000 }, () => {
  it('m_primero_sin_accion: lo primero son los confirmados sin acción, y lleva a ellos', async () => {
    const view = await open();
    const first = await view.shown('first');
    await view.shown('zones_table');
    expect(view.container.querySelector('section')).toBe(first);
    expect(within(first).getByRole('heading').textContent).toBe('17 confirmados sin acción');
    expect(
      within(first)
        .getAllByRole('link')
        .map((link) => [link.textContent, link.getAttribute('href')]),
    ).toEqual([
      [text('scr12_month.first.open'), '/pending?t=without_action'],
      [`${zoneName(0)}: 12`, `/pending?t=without_action&z=${FIRST}`],
      [`${zoneName(1)}: 5`, `/pending?t=without_action&z=${SECOND}`],
      [`${zoneName(2)}: 4`, `/pending?t=without_action&z=${THIRD}`],
    ]);
    // Los 4 de la zona que no está en uso van aparte, y en lo primero.
    expect(view.part('outside')?.textContent).toContain('Y 4 más en zonas que no están en uso.');
    expect(view.part('elsewhere')).toBeNull();
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_misma_lectura_que_mes: las cifras son las de «Mes», sin pedirlas de otra forma', async () => {
    const view = await open({ route: '/metrics?v=mes&d=2026-03-11' });
    await view.shown('period_days');
    const before = [...view.asked.summary];
    expect(before).toEqual(['2026-03-01/2026-03-31/todas']);
    const inMetrics = view.container.textContent;
    fireEvent.click(screen.getByTestId('to_month'));
    const table = await view.shown('zones_table');
    // La misma entrada de la caché: no se vuelve a pedir ese mes.
    expect(view.asked.summary.filter((each) => each === before[0])).toHaveLength(1);
    const month = summaryOf('2026-03-01', '2026-03-31');
    const rows = [...table.querySelectorAll('tbody tr')].map((row) =>
      [...row.querySelectorAll('th, td')].map((cell) => cell.textContent),
    );
    expect(rows).toEqual(
      [month[0], month[1]].map((zone, index) => [
        zoneName(index),
        duration(zone?.totals.exposure_ms ?? 0),
        percent(zone?.totals.exposure_ratio ?? null),
        String(zone?.counts.confirmed),
      ]),
    );
    for (const [, , ratio = '?'] of rows) expect(inMetrics).toContain(ratio);
    expect(view.figure('confirmed')).toBe('33');
  });

  it('m_zonas_en_uso: las zonas que no están en uso no suman en ninguna cifra', async () => {
    const view = await open();
    await view.shown('zones_table');
    expect(view.part('zones')?.textContent).toBe(
      `${zoneName(0)} y ${zoneName(1)}. Las zonas que no están en uso no entran.`,
    );
    await waitFor(() => {
      expect(view.figure('closed')).toBe('2');
    }, WAIT);
    expect(['confirmed', 'closed', 'overdue', 'to_review'].map(view.figure)).toEqual([
      '33',
      '2',
      '2',
      '5',
    ]);
    expect(view.part('figures')?.textContent).toContain('Hoy, y 1 dudosa aparte');
    expect(view.asked.closed).toEqual(['2026-03']);
    expect(view.asked.closedZones).toEqual([[FIRST, SECOND]]);
    const corrected = await view.shown('corrected');
    await within(corrected).findByRole('link', {}, WAIT);
    expect(within(corrected).getAllByRole('listitem')).toHaveLength(1);
    // Las 23:30 de la planta: el 9, aunque en UTC ya era el 10.
    expect(corrected.textContent).toContain('cerrado el lunes 9 de marzo');
    // El número lleva a esas mismas, en el Historial de ese mes.
    expect(
      view.container.querySelector('[data-figure="closed"]')?.closest('a')?.getAttribute('href'),
    ).toBe('/history?t=closed&m=2026-03');
    // Con varias, allí salen las de todas las zonas: se dice.
    expect(view.part('figures')?.textContent).toContain('Al abrir, salen las de todas las zonas');
    // En papel no se abre nada: se queda en «En el mes».
    const opens = [...view.container.querySelectorAll('[data-part="figures"] span')].find((each) =>
      each.textContent.includes(text('scr12_month.figure.closed_all')),
    );
    expect(opens?.className).toContain('noPrint');
  });

  it('actualizar vuelve a pedir todas las cifras, no solo los meses', async () => {
    const view = await open();
    await view.shown('zones_table');
    expect(view.asked.summary.filter((each) => each.startsWith('2026-03'))).toHaveLength(1);
    fireEvent.click(
      await screen.findByRole('button', { name: text('components_status.refresh.button') }, WAIT),
    );
    await waitFor(() => {
      expect(view.asked.summary.filter((each) => each.startsWith('2026-03'))).toHaveLength(2);
    }, WAIT);
    await waitFor(() => {
      expect(view.asked.closed).toEqual(['2026-03', '2026-03']);
    }, WAIT);
  });

  it('m_cerrados_de_otra_zona: con una sola zona en uso, el enlace ya va filtrado por ella', async () => {
    const view = await open({ standings: ZONES.map((id, n) => zoneOf(id, n === 0 ? {} : UNUSED)) });
    await view.shown('zones_table');
    const tile = view.container.querySelector('[data-figure="closed"]')?.closest('a');
    expect(tile?.getAttribute('href')).toBe(`/history?t=closed&m=2026-03&z=${FIRST}`);
    expect(tile?.textContent).not.toContain('todas las zonas');
  });

  it('una zona aprobada que dejó de enviar datos entra: no se calla', async () => {
    const silent = zoneOf(THIRD, { in_use: false, not_in_use: 'silent', reporting: false });
    const view = await open({ standings: [...STANDINGS.slice(0, 2), silent] });
    expect((await view.shown('zones')).textContent).toContain(zoneName(2));
  });

  it('m_al_menos: si faltan días con dato, lo dice, y la exposición es «al menos»', async () => {
    const view = await open({ missing: 3 });
    const table = await view.shown('zones_table');
    const exposure = [...table.querySelectorAll('tbody tr')].map(
      (row) => row.querySelector('td')?.textContent,
    );
    expect(exposure[0]).toBe(`al menos ${duration(8 * 30_000)}`);
    expect(exposure[1]).toBe(duration(11 * 60_000));
    expect(view.part('gap')?.textContent).toBe(
      `${zoneName(0)}: faltan 3 días con dato, de 11. No sé qué pasó esos días.`,
    );
  });

  it('m_vencida_tapada: las acciones abiertas van con su vencimiento, también con control temporal', async () => {
    const view = await open();
    const list = await view.shown('open_actions');
    await within(list).findAllByRole('link', {}, WAIT);
    expect(
      [...list.querySelectorAll('li')].map((item) => [
        item.dataset.late,
        item.querySelector('small')?.textContent,
      ]),
    ).toEqual([
      [
        'true',
        `${zoneName(0)} · Mando de línea · venció el domingo 8 de marzo · con control temporal`,
      ],
      [undefined, `${zoneName(0)} · Mando de línea · vence el viernes 20 de marzo`],
    ]);
  });

  it('m_mes_en_curso_sin_alta: no se anotan compromisos; enseña los abiertos y dónde anotarlos', async () => {
    const view = await open({
      reviews: [
        sealedMonth(FIRST, '2026-02', { open_commitments: 1 }),
        sealedMonth(SECOND, '2026-02', { open_commitments: 2 }),
        sealedMonth(FIRST, '2026-01'),
      ],
    });
    await view.shown('where_to_commit');
    const part = await view.shown('commitments');
    expect(part.querySelector('form')).toBeNull();
    expect(
      within(part)
        .getAllByRole('link')
        .map((link) => [link.textContent, link.getAttribute('href')]),
    ).toEqual([
      ['Febrero de 2026: 3 compromisos abiertos', '/reports/month?m=2026-02'],
      ['Anotar en febrero de 2026', '/reports/month?m=2026-02'],
    ]);
  });

  it('m_no_inventa_cero: si no se pudo contar, lo dice y no pone ceros', async () => {
    const view = await open({ work: 'fails' });
    await view.shown('zones_table');
    expect((await view.shown('first_unknown')).textContent).toBe(text('scr12_month.first.unknown'));
    expect(['overdue', 'to_review'].map(view.figure)).toEqual(['Sin dato', 'Sin dato']);
  });

  it('sin saber cuáles están en uso van todas, y se dice', async () => {
    const view = await open({ standings: 'fails' });
    expect((await view.shown('zones')).textContent).toContain(
      'No pude comprobar cuáles están en uso: van todas.',
    );
  });

  it('sin ninguna zona en uso, lo dice y no enseña cifras', async () => {
    const view = await open({ standings: ZONES.map((id) => zoneOf(id, UNUSED)) });
    await view.shown('no_zones');
    expect(view.part('figures')).toBeNull();
  });

  it('m_no_hay_fuera: si los confirmados sin acción están en una zona sin usar, no dice que no hay', async () => {
    const view = await open({
      work: workOf({
        without_action: 4,
        to_review: 3,
        zones: [groups(THIRD, { without_action: 4, to_review: 3 })],
      }),
    });
    const first = await view.shown('first');
    expect(within(first).getByRole('heading').textContent).toBe(
      '4 confirmados sin acción en zonas que no están en uso',
    );
    expect(first.textContent).not.toContain('No hay');
    expect(first.querySelector('a')?.getAttribute('href')).toBe(
      `/pending?t=without_action&z=${THIRD}`,
    );
    expect(view.part('elsewhere')?.textContent).toContain('Hay 3 pendientes de otro tipo');
  });

  it('m_no_hay_a_medias: con una planta sin contar no dice «No hay» en ninguna parte', async () => {
    const view = await open({
      partitions: true,
      work: workOf({
        to_review: 0,
        without_action: 0,
        partitions: [{ plant_id: PLANT, notice: 'projection_rebuilding' }],
      }),
    });
    await view.shown('zones_table');
    await waitFor(() => {
      for (const part of ['first', 'corrected', 'open_actions'])
        expect(view.part(part)?.textContent).toContain('No pude contarlo todo');
    }, WAIT);
    for (const part of ['first', 'corrected', 'open_actions'])
      expect(view.part(part)?.textContent).not.toMatch(/No hay|no se ha cerrado/);
    expect(['closed', 'overdue', 'to_review'].map(view.figure)).toEqual([
      'Sin dato',
      'Sin dato',
      'Sin dato',
    ]);
  });

  it('m_corte_callado: con más de 20, el papel dice cuántas son', async () => {
    const view = await open({ many: 23 });
    for (const part of ['corrected', 'open_actions']) {
      const own = await view.shown(part);
      await within(own).findByText(/Van 20 de 23\./, {}, WAIT);
      expect(within(own).getAllByRole('listitem')).toHaveLength(20);
    }
  });

  it('m_pdf: imprime con el navegador y abre lo plegado al hacerlo', async () => {
    const view = await open();
    const bands = await view.shown('bands');
    const print = vi.fn();
    vi.stubGlobal('print', print);
    fireEvent.click(screen.getByRole('button', { name: text('scr12_month.print') }));
    expect(print).toHaveBeenCalledTimes(1);
    vi.unstubAllGlobals();
    expect(bands).toHaveProperty('open', false);
    // Sin `act`, como el navegador: al acabar el evento ya se compone el papel.
    window.dispatchEvent(new Event('beforeprint'));
    expect(bands).toHaveProperty('open', true);
    // La aclaración va en su tabla: suelta en otra página no se sabría de qué habla.
    expect(bands.querySelector('caption')?.textContent).toContain(text('scr12_month.bands.note'));
  });
});

/** Lo mismo que sirve la prueba, para comparar. */
function summaryOf(from: string, to: string): readonly MeasuredSummaryZone[] {
  return ZONES.map((zone, index) =>
    measuredMonth(zone, from, to, { seconds: 30 * (index + 1), confirmed: index + 1 }),
  );
}

describe('Reunión del mes · qué meses', { timeout: 60_000 }, () => {
  it('m_solo_meses_con_datos: el mes en curso y los sellados, ninguno más', async () => {
    const view = await open({
      reviews: [sealedMonth(FIRST, '2026-01'), sealedMonth(THIRD, '2025-11')],
    });
    await view.shown('zones_table');
    expect(months()).toEqual(['Marzo de 2026, en curso', 'Enero de 2026']);
    // El de una zona que hoy no está en uso no se esconde.
    expect(view.part('other_reports')?.querySelector('a')?.getAttribute('href')).toBe(
      `/zones/${THIRD}/monthly/2025-11`,
    );
  });

  it('el que acaba de terminar, sin informe y con datos, también: es el de la reunión', async () => {
    const view = await open({
      measured: ['2026-02', '2026-03'],
      reviews: [sealedMonth(FIRST, '2026-01')],
    });
    await view.shown('zones_table');
    expect(months()).toEqual(['Marzo de 2026, en curso', 'Febrero de 2026', 'Enero de 2026']);
    fireEvent.change(screen.getByLabelText(text('scr12_month.month')), {
      target: { value: '2026-02' },
    });
    expect((await view.shown('basis')).textContent).toContain(
      'su informe todavía no ha salido: sale en los primeros días de marzo',
    );
  });

  it.each([
    ['las dos en uso', { [FIRST]: '2026-03-01', [SECOND]: '2026-03-01' }, true],
    ['solo una', { [FIRST]: '2026-03-01' }, false],
  ] as const)(
    'm_promete_informe: el mes que terminó es del ensayo si lo es en %s',
    async (_, since, trial) => {
      const view = await open({ measured: ['2026-02', '2026-03'], since });
      await view.shown('zones_table');
      expect(months()[1]).toBe(trial ? 'Febrero de 2026, ensayo' : 'Febrero de 2026');
      fireEvent.change(screen.getByLabelText(text('scr12_month.month')), {
        target: { value: '2026-02' },
      });
      const basis = (await view.shown('basis')).textContent;
      expect(basis.includes('es del ensayo y no tiene informe')).toBe(trial);
      expect(basis.includes('su informe todavía no ha salido')).toBe(!trial);
    },
  );

  it.each([
    ['trial_crossing', { [FIRST]: '2026-03-05', [SECOND]: '2026-03-05' }],
    ['trial_some', { [SECOND]: '2026-03-05' }],
  ] as const)('un mes partido dice desde cuándo se suma: %s', async (key, since) => {
    const view = await open({ since });
    await view.shown('zones_table');
    expect((await view.shown('trial_crossing')).textContent).toBe(
      fill(`common.${key}`, { day: 'jueves 5 de marzo' }),
    );
  });

  it('m_sellado_no_se_recalcula: enseña lo del informe, dice lo que no guardó y no lo calcula', async () => {
    const view = await open({
      route: '/reports/month?m=2026-01',
      reviews: [sealedMonth(FIRST, '2026-01')],
    });
    const part = await view.shown('sealed');
    expect(
      ['confirmed', 'closed', 'overdue', 'discarded'].map((key) => view.figure(`sealed_${key}`)),
    ).toEqual(['11', '7', '2', '5']);
    expect(part.textContent).toContain('Sellado el domingo 1 de febrero');
    expect(view.part('not_kept')?.textContent).toContain(text('scr12_month.sealed.not_kept'));
    expect(view.part('without_report')?.textContent).toBe(
      `${zoneName(1)} no tiene informe de enero de 2026.`,
    );
    expect(view.part('zones_table')).toBeNull();
    expect(view.asked.summary.filter((each) => each.startsWith('2026-01'))).toEqual([]);
    expect(view.asked.closed).toEqual([]);
    // Lo primero sigue siendo lo de hoy, y se dice que es de hoy.
    expect(view.part('first')?.textContent).toContain(text('scr12_month.first.today'));
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('un mes que no se ofrece abre el mes en curso', async () => {
    const view = await open({ route: '/reports/month?m=2024-07' });
    expect((await view.shown('basis')).textContent).toContain('Marzo de 2026, en curso.');
  });
});

describe('Reunión del mes · compromisos', { timeout: 60_000 }, () => {
  it('m_responsable_de_lista: se elige a una persona de la lista del servidor y se guarda', async () => {
    const rows = [sealedMonth(FIRST, '2026-01'), sealedMonth(SECOND, '2026-01')];
    const view = await open({ route: '/reports/month?m=2026-01', reviews: rows });
    const form = await screen.findByRole('form', { name: text('scr12_month.commit.add') }, WAIT);
    fireEvent.change(within(form).getByLabelText(text('scr12_month.commit.zone')), {
      target: { value: rows[1]?.package_id },
    });
    const who = within(form).getByLabelText(text('scr12_month.commit.responsible'));
    expect(who.tagName).toBe('SELECT');
    const person = await within(who).findByRole(
      'option',
      { name: 'Persona sintética · Mando de línea' },
      WAIT,
    );
    // Sin responsable no se envía.
    fireEvent.change(within(form).getByLabelText(text('scr12_month.commit.text')), {
      target: { value: 'Instalar el tope de la guarda' },
    });
    changeDate(within(form).getByLabelText(text('scr12_month.commit.due')), '2026-03-20');
    fireEvent.click(within(form).getByRole('button', { name: text('scr12_month.commit.add') }));
    expect(who.getAttribute('aria-invalid')).toBe('true');
    await new Promise((done) => setTimeout(done, 50));
    expect(view.written).toEqual([]);
    fireEvent.change(who, { target: { value: (person as HTMLOptionElement).value } });
    fireEvent.click(within(form).getByRole('button', { name: text('scr12_month.commit.add') }));
    await within(form).findByText(text('scr12_month.commit.saved'), {}, WAIT);
    expect(view.written).toEqual([
      {
        path: `/accreditation/monthly-packages/${rows[1]?.package_id ?? ''}/commitments`,
        body: {
          commitments: [
            {
              text: 'Instalar el tope de la guarda',
              responsible_user_id: PERSON,
              due_date: '2026-03-20',
            },
          ],
        },
      },
    ]);
    // La lista se vuelve a pedir y enseña su nombre, nunca el identificador.
    const item = await within(await view.shown('commitments')).findByText(
      'Instalar el tope de la guarda',
      {},
      WAIT,
    );
    expect(item.parentElement?.textContent).toContain('Persona sintética · para el 20/03/2026');
    expect(view.container.textContent).not.toContain(PERSON);
  });
});

describe(
  'Reunión del mes · más zonas de las que caben en una lectura (O-101)',
  {
    timeout: 60_000,
  },
  () => {
    const many = Array.from(
      { length: 8 },
      (_, index) => `0190a1b2-0000-7000-8000-00000000004${String(index + 1)}`,
    );
    // La segunda no está en uso: no se pide, y no gasta sitio.
    const standings = many.map((id, index) => zoneOf(id, index === 1 ? UNUSED : {}));
    const used = many.filter((_, index) => index !== 1);
    const work = workOf({ zones: [] });
    const march = '2026-03-01/2026-03-31';

    it('m_seis_zonas: pide las que están en uso, de cinco en cinco, y salen todas', async () => {
      const view = await open({ all: many, standings, work });
      await view.shown('zones_table');
      const asked = view.asked.summary.filter((each) => each.startsWith(march));
      expect(asked).toEqual([
        `${march}/${used.slice(0, 5).join(',')}`,
        `${march}/${used.slice(5).join(',')}`,
      ]);
      expect(view.asked.summary.some((each) => each.endsWith('todas'))).toBe(false);
      const rows = [...view.container.querySelectorAll<HTMLElement>('[data-zone]')];
      expect(rows.map((row) => row.dataset.zone)).toEqual(used);
      expect(view.part('unread')).toBeNull();
      // 11 días con dato en marzo, y una confirmada más en cada zona: 1, 3, 4, 5, 6, 7 y 8.
      expect(view.figure('confirmed')).toBe(String(11 * (1 + 3 + 4 + 5 + 6 + 7 + 8)));
    });

    it('m_grupo_callado: si un grupo no llega, los demás valen y dice cuáles faltan', async () => {
      const view = await open({ all: many, standings, work, unreadable: many[7] ?? '' });
      const note = await view.shown('unread');
      expect(note.textContent).toBe(
        'No pude leer Zona sintética 7 y Zona sintética 8: no entran en estas cifras. Puedes volver a pedirlas con «Actualizar».',
      );
      expect(view.container.querySelectorAll('[data-zone]')).toHaveLength(5);
      // Lo que se suma sin ellas es un mínimo.
      const tile = view.container.querySelector('[data-figure="confirmed"]')?.closest('li');
      expect(tile?.textContent).toContain(text('scr12_month.partial'));
    });

    it('m_todas_sin_leer: si no llega ninguno, lo dice y no enseña ceros', async () => {
      const few = standings.map((each, index) => (index === 0 ? each : { ...each, ...UNUSED }));
      const view = await open({ all: many, standings: few, work, unreadable: many[0] ?? '' });
      await view.shown('exposure_unknown');
      expect(view.figure('confirmed')).toBe(text('scr12_month.no_figure'));
    });
  },
);

describe('Reunión del mes · lo que se toca no se mueve', { timeout: 60_000 }, () => {
  const holding = () => {
    let arrive: () => void = () => undefined;
    const held = new Promise<void>((done) => {
      arrive = done;
    });
    return {
      held,
      arrive: () => {
        act(() => {
          arrive();
        });
      },
    };
  };
  const soon = () => new Promise((done) => setTimeout(done, 80));

  it('m_formulario_que_baja: sale cuando lo de arriba ya está, y por encima de la lista', async () => {
    const actions = holding();
    const view = await open({
      route: '/reports/month?m=2026-01',
      reviews: [sealedMonth(FIRST, '2026-01'), sealedMonth(SECOND, '2026-01')],
      held: { actions: actions.held },
    });
    const own = await view.shown('commitments');
    await act(soon);
    // El apartado está y dice que espera; lo demás de la página ya se ve.
    expect(own.querySelector('h2')).not.toBeNull();
    expect(own.querySelector('[aria-busy="true"]')).not.toBeNull();
    expect(own.querySelector('form')).toBeNull();
    expect(view.part('sealed')).not.toBeNull();
    actions.arrive();
    const form = await screen.findByRole('form', { name: text('scr12_month.commit.add') }, WAIT);
    const list = await view.shown('zone_commitments');
    expect(form.compareDocumentPosition(list) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
    expect(own.querySelectorAll('[data-part="zone_commitments"]')).toHaveLength(2);
  });

  it('m_en_orden: con la exposición en camino, lo de abajo espera y lo primero ya está', async () => {
    const exposure = holding();
    const view = await open({
      held: { exposure: exposure.held },
      reviews: [sealedMonth(FIRST, '2026-02')],
    });
    const corrected = await view.shown('corrected');
    await act(soon);
    expect(view.part('first')?.querySelector('h2')?.textContent).toContain('17');
    expect(view.part('figures')).not.toBeNull();
    for (const each of [corrected, view.part('open_actions'), view.part('commitments')]) {
      expect(each?.querySelector('h2')).not.toBeNull();
      expect(each?.querySelector('a')).toBeNull();
    }
    exposure.arrive();
    await waitFor(() => {
      for (const name of ['corrected', 'open_actions', 'commitments'])
        expect(view.part(name)?.querySelector('a')).not.toBeNull();
    }, WAIT);
  });

  it('m_tope_de_espera: pasados 10 s enseña lo que ya está, aunque lo de arriba no llegue', async () => {
    const never = new Promise<void>(() => undefined);
    const view = await open({
      held: { pending: never, exposure: never },
      reviews: [sealedMonth(FIRST, '2026-02')],
    });
    const wait = async (ms: number) => {
      await act(soon);
      act(() => {
        view.clock.advance(ms);
      });
      await act(soon);
    };
    await wait(9_000);
    expect(view.part('open_actions')).toBeNull();
    await wait(1_000);
    // Lo que falta dice que se está leyendo; lo demás ya está.
    expect(view.part('figures')).not.toBeNull();
    for (const name of ['corrected', 'open_actions', 'commitments'])
      expect(view.part(name)?.querySelector('a')).not.toBeNull();
  });

  it('m_mes_callado y m_mes_sin_repetir: si no sabe si el mes que terminó tiene datos, lo dice y «Actualizar» lo pide', async () => {
    const view = await open({ measured: ['2026-02', '2026-03'] });
    let fails = true;
    server.use(
      http.get(`${API}/accreditation/measured-exposure/summary`, ({ request }) =>
        fails && new URL(request.url).searchParams.get('from') === '2026-02-01'
          ? apiError('not_found', 404)
          : undefined,
      ),
    );
    const note = await view.shown('ended_unknown');
    expect(note.textContent).toContain('Todavía no sé si febrero de 2026 tiene datos');
    expect(months()).toEqual(['Marzo de 2026, en curso']);
    fails = false;
    fireEvent.click(screen.getByRole('button', { name: text('components_status.refresh.button') }));
    await waitFor(() => {
      expect(months()).toEqual(['Marzo de 2026, en curso', 'Febrero de 2026']);
    }, WAIT);
    expect(view.part('ended_unknown')).toBeNull();
  });

  it('m_mes_a_medias: si falta una parte y lo leído no tiene datos, tampoco lo calla', async () => {
    const all = Array.from(
      { length: 7 },
      (_, index) => `0190a1b2-0000-7000-8000-00000000004${String(index + 1)}`,
    );
    const view = await open({
      all,
      standings: all.map((id) => zoneOf(id)),
      work: workOf({ zones: [] }),
      unreadable: all[6] ?? '',
    });
    await view.shown('ended_unknown');
  });

  it('m_lo_primero_despues: no se abre sin saber lo primero, y si no se pudo leer lo dice', async () => {
    const pending = holding();
    const view = await open({ held: { pending: pending.held }, work: 'fails' });
    await act(soon);
    expect(view.part('first')).toBeNull();
    expect(view.part('figures')).toBeNull();
    pending.arrive();
    await view.shown('first_unknown');
    await view.shown('figures');
  });
});

describe('Reunión del mes · lo escrito no se pierde', { timeout: 60_000 }, () => {
  const rows = [sealedMonth(FIRST, '2026-01'), sealedMonth(FIRST, '2025-12')];
  const route = '/reports/month?m=2026-01';
  const form = () => screen.findByRole('form', { name: text('scr12_month.commit.add') }, WAIT);
  const write = async (value: string) => {
    const area = within(await form()).getByLabelText(text('scr12_month.commit.text'));
    fireEvent.change(area, { target: { value } });
    return area;
  };
  const refresh = () => {
    fireEvent.click(screen.getByRole('button', { name: text('components_status.refresh.button') }));
  };

  it('m_borrador_perdido: si falla volver a leer, el formulario sigue y se dice de cuándo es', async () => {
    const failing = { now: false };
    const view = await open({ route, reviews: rows, failing });
    const area = await write('Instalar el tope de la guarda');
    failing.now = true;
    refresh();
    const stale = await view.shown('stale');
    expect(stale.textContent).toMatch(/^No pude volver a leer las cifras\. Las que ves son del /);
    expect(area.isConnected).toBe(true);
    expect(area).toHaveProperty('value', 'Instalar el tope de la guarda');
    expect(view.part('sealed')).not.toBeNull();
  });

  it('m_compromiso_que_desaparece: si lo de arriba se vuelve a pedir, el formulario no se va', async () => {
    const view = await open({ route, reviews: rows });
    let asked = 0;
    // Las acciones abiertas no llegan; al repetirlas, no contestan.
    server.use(
      http.get(`${API}/loop/findings`, () => {
        asked += 1;
        return asked === 1 ? apiError('not_found', 404) : new Promise<never>(() => undefined);
      }),
    );
    const area = await write('Instalar el tope de la guarda');
    expect(view.part('open_actions')?.textContent).toContain(text('scr12_month.open.unknown'));
    refresh();
    await waitFor(() => {
      expect(view.part('open_actions')?.querySelector('[aria-busy="true"]')).not.toBeNull();
    }, WAIT);
    expect(area.isConnected).toBe(true);
    expect(area).toHaveProperty('value', 'Instalar el tope de la guarda');
  });

  it('m_formulario_sin_fijar: tampoco si se cambió de mes mientras se volvía a leer', async () => {
    const view = await open({ reviews: [sealedMonth(FIRST, '2026-01')] });
    const never = () => new Promise<never>(() => undefined);
    let hangs = false;
    const asked = { before: 0, actions: 0 };
    server.use(
      http.get(`${API}/accreditation/measured-exposure/summary`, ({ request }) => {
        if (new URL(request.url).searchParams.get('from') !== '2026-02-01') return undefined;
        asked.before += 1;
        return asked.before === 1 ? apiError('not_found', 404) : never();
      }),
      http.get(`${API}/loop/findings`, () => {
        asked.actions += 1;
        return hangs ? never() : apiError('not_found', 404);
      }),
    );
    await view.shown('ended_unknown');
    await screen.findByText(text('scr12_month.open.unknown'), {}, WAIT);
    refresh();
    await waitFor(() => {
      expect(asked).toEqual({ before: 2, actions: 2 });
    }, WAIT);
    fireEvent.change(screen.getByLabelText(text('scr12_month.month')), {
      target: { value: '2026-01' },
    });
    const area = await write('Instalar el tope de la guarda');
    hangs = true;
    // «Actualizar» está ocupado con el mes que terminó: las vuelve a pedir otra cosa.
    void view.cache.client.refetchQueries({ queryKey: ['scr08'], type: 'active' });
    await waitFor(() => {
      expect(view.part('open_actions')?.querySelector('[aria-busy="true"]')).not.toBeNull();
    }, WAIT);
    expect(area.isConnected).toBe(true);
    expect(area).toHaveProperty('value', 'Instalar el tope de la guarda');
  });

  it('m_guardado_callado: si falla leer justo después de guardar, «Compromiso guardado» sigue a la vista', async () => {
    const failing = { now: false };
    const view = await open({ route, reviews: rows, failing });
    await write('Instalar el tope de la guarda');
    const own = await form();
    const who = within(own).getByLabelText(text('scr12_month.commit.responsible'));
    await within(who).findByRole('option', { name: /Persona sintética/ }, WAIT);
    fireEvent.change(who, { target: { value: PERSON } });
    changeDate(within(own).getByLabelText(text('scr12_month.commit.due')), '2026-03-20');
    failing.now = true;
    fireEvent.click(within(own).getByRole('button', { name: text('scr12_month.commit.add') }));
    await within(own).findByText(text('scr12_month.commit.saved'), {}, WAIT);
    await view.shown('commitments_stale');
    expect(own.isConnected).toBe(true);
    expect(within(own).getByText(text('scr12_month.commit.saved'))).toBeTruthy();
    expect(view.written).toHaveLength(1);
    expect(within(own).getByLabelText(text('scr12_month.commit.text'))).toHaveProperty('value', '');
  });

  it('m_mes_sin_avisar: al cambiar de mes con texto escrito, avisa antes', async () => {
    const view = await open({ route, reviews: rows });
    const area = await write('Instalar el tope de la guarda');
    const select = screen.getByLabelText(text('scr12_month.month'));
    const where = () => screen.getByTestId('where').textContent;
    fireEvent.change(select, { target: { value: '2025-12' } });
    const warning = await view.shown('unsaved');
    expect(warning.textContent).toContain('Si pasas a diciembre de 2025, se pierde.');
    expect(where()).toBe(route);
    expect(select).toHaveProperty('value', '2026-01');
    fireEvent.click(screen.getByRole('button', { name: text('scr12_month.unsaved.stay') }));
    expect(view.part('unsaved')).toBeNull();
    expect(area).toHaveProperty('value', 'Instalar el tope de la guarda');
    fireEvent.change(select, { target: { value: '2025-12' } });
    fireEvent.click(screen.getByRole('button', { name: text('scr12_month.unsaved.leave') }));
    await waitFor(() => {
      expect(where()).toBe('/reports/month?m=2025-12');
    }, WAIT);
    // Sin nada escrito, cambia sin preguntar.
    fireEvent.change(select, { target: { value: '2026-01' } });
    await waitFor(() => {
      expect(where()).toBe(route);
    }, WAIT);
    expect(view.part('unsaved')).toBeNull();
  });

  it('m_salida_sin_avisar: al ir a otra pantalla con texto escrito, avisa antes; sin él, no', async () => {
    const view = await open({ route, reviews: rows });
    const area = await write('Instalar el tope de la guarda');
    const where = () => screen.getByTestId('where').textContent;
    const back = () => screen.getByRole('link', { name: text('scr12_month.back') });
    fireEvent.click(back());
    const dialog = await screen.findByRole('alertdialog', {}, WAIT);
    expect(where()).toBe(route);
    fireEvent.click(
      within(dialog).getByRole('button', { name: text('components_structure.wizard.stay') }),
    );
    await waitFor(() => {
      expect(screen.queryByRole('alertdialog')).toBeNull();
    }, WAIT);
    expect(area).toHaveProperty('value', 'Instalar el tope de la guarda');
    // Borrado lo escrito, sale sin preguntar.
    await write('');
    fireEvent.click(back());
    await waitFor(() => {
      expect(where()).toBe('/reports');
    }, WAIT);
    expect(view.part('commitments')).toBeNull();
  });

  it('m_lista_cortada: si no caben todas las personas, lo dice', async () => {
    const view = await open({ route, reviews: rows, truncated: true });
    expect((await view.shown('people_cut')).textContent).toContain('puede faltar alguna');
  });
});

describe('los meses y las zonas de la reunión', () => {
  it('cambia de año sin perderse', () => {
    expect(shiftMonth('2026-01', -1)).toBe('2025-12');
    expect(shiftMonth('2026-12', 1)).toBe('2027-01');
    expect(shiftMonth('2026-03', -14)).toBe('2025-01');
  });

  it('m_textos_de_otras: su ruta trae los textos de las cifras y de las listas que enseña', () => {
    // Abierta directamente, sin pasar por el inicio, sin ellos no se pintaría.
    expect(descriptor.texts_from).toEqual(expect.arrayContaining(['SCR-08', 'SCR-13']));
    const files = screenTextFiles(['SCR-12', ...(descriptor.texts_from ?? [])]);
    for (const file of ['scr13_day', 'scr13_period', 'scr08_lists', 'scr12_month'])
      expect(files).toContain(`./${file}.json`);
  });

  it('cada mes sale una vez, y el terminado solo sin informe y con datos', () => {
    const sealed = [sealedMonth(FIRST, '2026-02'), sealedMonth(SECOND, '2026-02')];
    expect(monthsOf('2026-03', sealed, true).map(({ kind }) => kind)).toEqual([
      'current',
      'sealed',
    ]);
    expect(monthsOf('2026-03', [], false)).toHaveLength(1);
    expect(monthAt('otro', monthsOf('2026-03', sealed, true))?.period).toBe('2026-03');
  });

  it('una zona que la respuesta no trae entra: no se sabe que no esté en uso', () => {
    const zones = [{ zone_id: FIRST }, { zone_id: SECOND }];
    expect(meetingZones(zones, [zoneOf(FIRST, UNUSED)])).toEqual([{ zone_id: SECOND }]);
    expect(fill('scr12_month.gap.minutes', { zone: 'A' })).toContain('A: ');
  });
});
