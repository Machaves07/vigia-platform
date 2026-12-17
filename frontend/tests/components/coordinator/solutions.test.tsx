/**
 * A-143 · «Soluciones en curso» de una zona: qué protege hoy, quién responde y cuándo vence. Cada
 * garantía lleva el nombre de su mutación. Solo datos generados.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { Route, Routes, useLocation } from 'react-router';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { returnTo } from '@/pages/shared/observationOrigin';
import Policy from '@/pages/scr05/policy';
import Solutions from '@/pages/scr08/solutions';
import Zones from '@/pages/scr03/zones';
import type { Solution } from '@/ports/zoneSolutions';
import { text } from '@/texts';
import { apiError } from '../../msw/handlers';
import { server } from '../../msw/server';
import { API, fixture, PLANT, WAIT } from '../scr13/support';
import { COORDINATOR, ZONES } from './support';

const NOW = Date.parse('2026-03-11T15:00:00.000Z');
const ZONE = ZONES[0] ?? '';

const solution = (number: number, changes: Partial<Solution> = {}): Solution => ({
  finding_state_id: `0190a1b2-2222-7000-8000-${String(number).padStart(12, '0')}`,
  subject_kind: 'finding',
  lifecycle_state: 'action_assigned',
  occurred_at: '2026-03-09T19:31:00.000Z',
  time_aggregated: false,
  action_id: `0190a1b2-3333-7000-8000-${String(number).padStart(12, '0')}`,
  action_type: 'engineering',
  summary: `Instalar un resguardo sintético número ${String(number)}`,
  assignee_display_name: 'Persona sintética',
  due_day: '2026-03-18',
  overdue: false,
  control: null,
  replaced_action_control: false,
  ...changes,
});
const CONTROL: NonNullable<Solution['control']> = {
  control_id: '0190a1b2-4444-7000-8000-000000000001',
  protection: 'restricted_access',
  protection_detail: null,
  missing: 'machine_stop',
  missing_detail: null,
  verified_day: '2026-03-05',
  review_day: '2026-03-20',
  review_late: false,
};
const LATE = solution(1, {
  lifecycle_state: 'overdue',
  overdue: true,
  due_day: '2026-03-09',
  control: CONTROL,
});

function Where() {
  const { pathname, state } = useLocation() as { pathname: string; state: unknown };
  return (
    <>
      <output data-testid="where">{pathname}</output>
      <output data-testid="state">{JSON.stringify(state)}</output>
    </>
  );
}

async function open({
  items = [LATE, solution(2)],
  truncated = false,
  fails = false,
  route = `/zones/${ZONE}/solutions`,
  permissions = COORDINATOR,
  role = 'coordinator_sst',
}: {
  readonly items?: readonly Solution[];
  readonly truncated?: boolean;
  readonly fails?: boolean;
  readonly route?: string;
  readonly permissions?: readonly string[];
  readonly role?: 'coordinator_sst' | 'plant_manager';
} = {}) {
  const f = await fixture([...permissions], {
    timeZone: 'America/Bogota',
    now: NOW,
    route,
    zones: ZONES,
    role,
  });
  server.use(
    http.get(`${API}/loop/zones/:zone/solutions`, ({ params }) =>
      fails
        ? apiError('internal_error', 500)
        : HttpResponse.json({ zone_id: params.zone, plant_id: PLANT, items, truncated }),
    ),
    http.get(`${API}/zones/standing`, () => apiError('internal_error', 500)),
  );
  const view = render(
    <>
      <Routes>
        <Route path="/zones" element={<Zones />} />
        <Route path="/zones/:zone_id/solutions" element={<Solutions />} />
        <Route path="/plants/:plant_id/policy" element={<Policy />} />
        <Route path="*" element={null} />
      </Routes>
      <Where />
    </>,
    { wrapper: f.Wrapper },
  );
  const shown = (name: string) =>
    waitFor(() => {
      const found = view.container.querySelector<HTMLElement>(`[data-part="${name}"]`);
      if (found === null) throw new Error(`falta ${name}`);
      return found;
    }, WAIT);
  return { ...view, shown };
}
const partOf = (root: HTMLElement, name: string) =>
  root.querySelector(`[data-part="${name}"]`)?.textContent;

describe('«Soluciones en curso»', { timeout: 40_000 }, () => {
  it('dice qué protege, qué falta, quién responde y cuándo vence, en el orden del servidor', async () => {
    const view = await open();
    const list = await view.shown('solutions');
    const [first, second] = [...list.children] as HTMLElement[];
    if (first === undefined || second === undefined) throw new Error('faltan soluciones');
    expect(partOf(first, 'due')).toBe('Venció hace 2 días');
    expect(partOf(first, 'protects')).toContain('Acceso restringido');
    expect(partOf(first, 'protects')).toContain('5 de marzo');
    expect(partOf(first, 'review')).toBe('viernes 20 de marzo');
    expect(partOf(second, 'due')).toBe('Faltan 7 días');
    expect(partOf(second, 'protects')).toBe(text('scr08_solutions.no_control'));
    expect(partOf(second, 'seen')).toBe('Observada el lunes 9 de marzo, 14:31');
    expect(list.children).toHaveLength(2);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_vencida_tapada: con control temporal, lo vencido se sigue diciendo vencido', async () => {
    const view = await open({ items: [LATE] });
    const list = await view.shown('solutions');
    const card = list.firstElementChild as HTMLElement;
    expect(card.dataset.overdue).toBe('true');
    expect(card.textContent).toContain(text('scr08_solutions.expires_anyway'));
  });

  it('m_revision_callada: la que había que revisar se destaca', async () => {
    const view = await open({
      items: [
        solution(1, { control: { ...CONTROL, review_day: '2026-03-10', review_late: true } }),
      ],
    });
    const list = await view.shown('solutions');
    expect(partOf(list, 'review')).toBe('Había que revisarlo el martes 10 de marzo');
    // Con la misma marca que una sin control: llama igual.
    expect(list.querySelector('[data-part="review"] [data-tone="warn"]')).not.toBeNull();
  });

  it.each([
    ['2026-03-12', false, 'Falta 1 día'],
    ['2026-03-11', false, 'Vence hoy'],
    ['2026-03-10', true, 'Venció hace 1 día'],
  ])(
    'm_un_dia_de_mas: el último día %s vence hoy, no falta uno',
    async (due_day, overdue, said) => {
      const view = await open({ items: [solution(1, { due_day, overdue })] });
      expect(partOf(await view.shown('solutions'), 'due')).toBe(said);
    },
  );

  it('m_control_heredado: si otra acción sustituyó a la que lo tenía, hay que volver a comprobarlo', async () => {
    const view = await open({ items: [solution(1, { replaced_action_control: true })] });
    const list = await view.shown('solutions');
    expect(partOf(list, 'protects')).toContain(text('scr08_solutions.no_control'));
    expect(partOf(list, 'replaced')).toContain(text('scr08_solutions.replaced'));
  });

  it('m_hora_unipersonal: en una zona unipersonal, solo el día', async () => {
    const view = await open({ items: [solution(1, { time_aggregated: true })] });
    const list = await view.shown('solutions');
    expect(partOf(list, 'seen')).toBe('Observada el lunes 9 de marzo');
  });

  it('m_dudosa_perdida: una dudosa confirmada se abre por su dirección, no por la línea del día', async () => {
    const view = await open({
      items: [solution(1, { subject_kind: 'detection', control: CONTROL }), solution(2)],
    });
    await view.shown('solutions');
    const addresses = [...view.container.querySelectorAll('[data-part="solution"]')].map((each) =>
      [...each.querySelectorAll('a')].map((link) => new URL(link.href).searchParams.get('dudosa')),
    );
    expect(addresses).toEqual([
      ['1', '1'],
      [null, null],
    ]);
  });

  it('abre la observación, o su control, y de ella se vuelve aquí', async () => {
    const view = await open({ items: [solution(1)] });
    const list = await view.shown('solutions');
    const link = list.querySelector('[data-part="control"]');
    if (link === null) throw new Error('falta el enlace');
    fireEvent.click(link);
    expect(screen.getByTestId('where').textContent).toBe('/metrics');
    const state = JSON.parse(screen.getByTestId('state').textContent) as {
      origin: Parameters<typeof returnTo>[0];
      control: boolean;
    };
    expect(state.control).toBe(true);
    expect(returnTo(state.origin, 'x').to).toBe(`/zones/${ZONE}/solutions`);
  });

  it('sin actions.manage no ofrece poner ni revisar el control', async () => {
    const view = await open({ permissions: COORDINATOR.filter((key) => key !== 'actions.manage') });
    const list = await view.shown('solutions');
    expect(list.querySelector('[data-part="control"]')).toBeNull();
    expect(list.querySelector('[data-part="open"]')).not.toBeNull();
  });

  it('sin casos lo dice, y nunca que la zona esté segura', async () => {
    const view = await open({ items: [] });
    expect((await view.shown('none')).textContent).toContain(text('scr08_solutions.none'));
    expect(view.container.textContent.toLocaleLowerCase('es-CO')).not.toMatch(
      /segur|despejad|sin riesgo/u,
    );
  });

  it('m_corte_callado: si hay más de las que caben, lo dice; y un fallo se puede repetir', async () => {
    const cut = await open({ truncated: true });
    expect((await cut.shown('truncated')).textContent).toContain('Aquí están las primeras 2.');
    cut.unmount();
    await open({ fails: true });
    await screen.findByRole('button', { name: text('screen_state.retry') }, WAIT);
  });
});

describe('En «Zonas»', { timeout: 40_000 }, () => {
  it.each([
    [[], 'Ninguna en esta zona', null],
    [[LATE, solution(2)], '2 en curso · 1 con control temporal', '1 vencida'],
    [
      [solution(1, { control: { ...CONTROL, review_day: '2026-03-10', review_late: true } })],
      '1 en curso · 1 con control temporal',
      '1 control por revisar, 1 atrasado',
    ],
    // Los que tocan hoy también están por revisar.
    [
      [
        solution(1, { control: { ...CONTROL, review_day: '2026-03-10', review_late: true } }),
        solution(2, { control: { ...CONTROL, review_day: '2026-03-11' } }),
        solution(3, { control: CONTROL }),
      ],
      '3 en curso · 3 con control temporal',
      '2 controles por revisar, 1 atrasado',
    ],
    [
      [solution(1, { control: { ...CONTROL, review_day: '2026-03-11' } })],
      '1 en curso · 1 con control temporal',
      '1 control por revisar',
    ],
  ] as const)(
    'm_aparte: el control se cuenta dentro de las que hay (%#)',
    async (items, said, tag) => {
      const view = await open({ route: `/zones?z=${ZONE}`, items });
      const rows = await view.shown('zone_rows');
      await waitFor(() => {
        const row = rows.querySelector('[data-slot="SCR-08:solutions"]');
        expect(row?.querySelector('small')?.textContent).toBe(said);
        expect(row?.querySelector('[data-tone]')?.textContent ?? null).toBe(tag);
      }, WAIT);
      expect(rows.querySelector('[data-slot="SCR-05:policy"]')).toBeNull();
    },
  );

  it('m_enlace_viejo: la dirección de «Cuando no se puede cerrar» lleva a sus zonas', async () => {
    await open({ route: `/plants/${PLANT}/policy` });
    await waitFor(() => {
      expect(screen.getByTestId('where').textContent).toBe('/zones');
    }, WAIT);
  });
});
