/**
 * TASK-625 · indicadores por turno, día y mes (V3.3, V3.10; BR-LAZ-06, 122): los valores de la API
 * sin recalcular, disponibilidad `null` como «sin marcha en el periodo», el área con su desglose
 * por zonas, el aviso de datos parciales, los turnos como franjas horarias y las respuestas 400 de
 * privacidad y de límites explicadas. Comprobaciones por `data-part` y clave de texto.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import { fill, percent } from '@/pages/scr13/process/format';
import { text } from '@/texts';
import { duration } from '@/texts/duration';
import { apiError } from '../../msw/handlers';
import { server } from '../../msw/server';
import {
  API,
  FABRICATION,
  FOSO,
  POPE,
  READ,
  areaIndicators,
  catalogVersion,
  echo,
  fixture,
  hierarchy,
  IndicatorsHost,
  inZone,
  totals,
} from './process_support';
import type { Indicators } from '@/ports/scr13Process';

const WAIT = { timeout: 10_000 };
/** Un elemento que la prueba exige: sin él, falla con su nombre. */
function must<T>(value: T | null | undefined, what: string): T {
  if (value == null) throw new Error(`Falta ${what}.`);
  return value;
}

const FORBIDDEN = /cuadrilla|grupo|crew|team|equipo|turno [a-c1-3]\b|\bT[1-3]\b/i;

async function section() {
  const heading = await screen.findByRole(
    'heading',
    { name: text('scr13_process.indicators.title') },
    WAIT,
  );
  return must(heading.parentElement, 'la sección');
}

async function chooseArea(form: HTMLElement, groupBy: 'shift' | 'day' | 'month' = 'shift') {
  await within(form).findByRole('option', { name: 'Fabricación' }, WAIT);
  fireEvent.change(within(form).getByLabelText(text('area_filter.label')), {
    target: { value: FABRICATION },
  });
  await waitFor(() => {
    expect(
      within(form)
        .getAllByRole<HTMLOptionElement>('option')
        .some((option) => option.value === groupBy),
    ).toBe(true);
  }, WAIT);
  fireEvent.change(within(form).getByLabelText(text('scr13_process.indicators.group_by')), {
    target: { value: groupBy },
  });
}

function consult(form: HTMLElement) {
  fireEvent.click(
    within(form).getByRole('button', { name: text('scr13_process.indicators.consult') }),
  );
}

async function table(container: HTMLElement) {
  await waitFor(() => {
    expect(container.querySelector('[data-part="indicators"]')).not.toBeNull();
  }, WAIT);
  return must(container.querySelector<HTMLElement>('[data-part="indicators"]'), 'la tabla');
}

describe('SCR-13 · indicadores por turno, día y mes (TASK-625)', { timeout: 60_000 }, () => {
  it('el área Fabricación: total y desglose por sus zonas, valores sin recalcular y axe', async () => {
    const f = await fixture();
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await chooseArea(form);
    consult(form);
    const result = await table(view.container);
    const asked = f.requests.find((url) => url.pathname === '/indicators/shifts');
    expect(asked?.searchParams.get('level')).toBe('area');
    expect(asked?.searchParams.get('id')).toBe(FABRICATION);
    expect(asked?.searchParams.get('group_by')).toBe('shift');
    const groups = [...result.querySelectorAll<HTMLElement>('tr[data-part="group"]')];
    expect(groups.map((row) => row.querySelector('th')?.textContent)).toEqual([
      '01/12/2026 · 06:00-14:00',
      '01/12/2026 · 14:00-22:00',
    ]);
    const parts = [...result.querySelectorAll<HTMLElement>('tr[data-part="part"]')];
    expect(
      parts.map((row) => [row.dataset.id, row.querySelectorAll('td')[0]?.textContent]),
    ).toEqual([
      [POPE, 'Zona Azul Pope'],
      [FOSO, 'Zona Roja Foso'],
    ]);
    // La exposición (A-154, E7): el tiempo en zona que suma, del servidor y sin recalcular, con el
    // único formateador de duraciones (R-EXP-12). Lo por revisar se dice; el total es la suma de
    // las zonas, con su porcentaje «hasta» (R-EXP-10, como Métricas); el de una zona, tal cual.
    const cell = (row: HTMLElement | undefined, part: string) =>
      must(row, 'la fila').querySelector<HTMLElement>(`[data-part="${part}"]`);
    const value = (row: HTMLElement | undefined) => cell(row, 'in_zone_value')?.textContent ?? '';
    const notes = (row: HTMLElement | undefined) =>
      [...must(row, 'la fila').querySelectorAll('[data-part="in_zone_note"]')].map(
        (note) => note.textContent,
      );
    expect(value(groups[0])).toBe(duration(40 * 60_000));
    expect(notes(groups[0])).toEqual([
      fill('scr13_process.indicators.in_zone_pending', { duration: duration(5 * 60_000) }),
      fill('scr13_process.indicators.in_zone_ratio_up_to', { percent: percent(40 / 400) }),
      text('scr13_process.indicators.zones_sum'),
    ]);
    expect(parts.map(value)).toEqual([duration(25 * 60_000), duration(15 * 60_000)]);
    expect(notes(parts[1])).toEqual([
      fill('scr13_process.indicators.in_zone_ratio', { percent: percent(15 / 400) }),
    ]);
    // El riesgo controlado, aparte, y la presencia con todo lo visto al lado, con su nombre.
    expect(cell(groups[0], 'controlled')?.textContent).toBe(duration(10 * 60_000));
    expect(parts.map((row) => cell(row, 'seen_running')?.textContent)).toEqual([
      duration(50 * 60_000),
      duration(30 * 60_000),
    ]);
    expect(cell(groups[0], 'seen_running')?.textContent).toBe(duration(90 * 60_000));
    const headers = [...result.querySelectorAll('thead th')].map((th) => th.textContent);
    expect(headers).toContain(text('scr13_process.indicators.in_zone'));
    expect(headers).toContain(text('scr13_process.indicators.seen_running'));
    expect(view.container.querySelector('[data-part="chart_omitted"]')).toBeNull();
    // Disponibilidad por señal, P1 primero (rol guard), en formato es-CO.
    const availability = [
      ...must(groups[0], 'el primer grupo').querySelectorAll<HTMLElement>(
        '[data-part="availability"]',
      ),
    ];
    expect(availability.map((cell) => [cell.dataset.signal, cell.textContent])).toEqual([
      ['DOOR-P1', percent(0.98)],
      ['JUMBO-IN-POSITION', percent(0.95)],
    ]);
    expect(
      [
        ...must(groups[0], 'el primer grupo').querySelectorAll<HTMLElement>(
          '[data-part="deasserts"]',
        ),
      ].map((cell) => cell.textContent),
    ).toEqual(['3', '2']);
    // Gráfico con su tabla equivalente: la de arriba; el gráfico es el de UI-23.
    expect(
      view.container.querySelector('[data-visualization="bars_by_zone_and_period"]'),
    ).not.toBeNull();
    expect(view.container.querySelector('[data-part="indicators_status"]')?.textContent).toBe(
      fill('scr13_process.indicators.status', { name: 'Fabricación', count: 2 }),
    );
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_zona_sin_elegir: con una zona en la dirección, llega con ella elegida', async () => {
    const f = await fixture();
    render(<IndicatorsHost initialZone={POPE} />, { wrapper: f.Wrapper });
    const form = await section();
    expect(
      within(form).getByLabelText<HTMLSelectElement>(text('scr13_process.indicators.level')).value,
    ).toBe('zone');
    expect(within(form).getByLabelText<HTMLSelectElement>(text('scr13_process.zone')).value).toBe(
      POPE,
    );
    consult(form);
    await waitFor(() => {
      const asked = f.requests.find((url) => url.pathname === '/indicators/shifts');
      expect([asked?.searchParams.get('level'), asked?.searchParams.get('id')]).toEqual([
        'zone',
        POPE,
      ]);
    }, WAIT);
  });

  it('un turno con menos minutos de los esperados lleva su aviso', async () => {
    const f = await fixture();
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await chooseArea(form);
    consult(form);
    const result = await table(view.container);
    const groups = [...result.querySelectorAll<HTMLElement>('tr[data-part="group"]')];
    expect(groups[0]?.querySelector('[data-part="partial"]')).toBeNull();
    expect(groups[1]?.querySelector('[data-part="partial"]')?.textContent).toBe(
      fill('scr13_process.indicators.partial', { received: 400, expected: 480 }),
    );
  });

  it('disponibilidad null es «sin marcha en el periodo», nunca 0 %', async () => {
    const f = await fixture();
    server.use(
      http.get(`${API}/indicators/shifts`, ({ request }) => {
        const data = echo(areaIndicators('day'), new URL(request.url).searchParams);
        const quiet = totals({
          running_ms: 0,
          // Sin el porcentaje de la exposición: aquí se mira solo la disponibilidad.
          in_zone: inZone({ ratio: null }),
          signals: [
            {
              signal_code: 'DOOR-P1',
              running_ms: 0,
              asserted_running_ms: 0,
              availability: null,
              deasserts_while_running: 0,
            },
          ],
        });
        return HttpResponse.json({
          ...data,
          groups: data.groups.map((group) => ({ ...group, totals: quiet, parts: [] })),
        });
      }),
    );
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await chooseArea(form, 'day');
    consult(form);
    const result = await table(view.container);
    const cell = result.querySelector<HTMLElement>('[data-part="availability"]');
    expect(cell?.textContent).toBe(text('scr13_process.indicators.no_running'));
    expect(result.textContent).not.toMatch(/0\s?%/);
  });

  it('por día y por mes: periodos con fecha y mes en es-CO, sin franja', async () => {
    const f = await fixture();
    server.use(
      http.get(`${API}/indicators/shifts`, ({ request }) => {
        const data = echo(areaIndicators('month'), new URL(request.url).searchParams);
        return HttpResponse.json({
          ...data,
          groups: data.groups.map((group) => ({ ...group, period: '2026-12' })),
        });
      }),
    );
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await chooseArea(form, 'month');
    consult(form);
    const result = await table(view.container);
    expect(result.querySelector('tr[data-part="group"] th')?.textContent).toBe('Diciembre de 2026');
    // Con turnos, el mes de Proceso va del primer turno del día 1 al del día 1 siguiente (E7).
    expect(view.container.querySelector('[data-part="month_shifts"]')?.textContent).toBe(
      text('scr13_process.indicators.month_shifts'),
    );
  });

  it('sin personas: ningún texto nombra cuadrillas; una franja que no es horaria no se muestra', async () => {
    const f = await fixture();
    server.use(
      http.get(`${API}/indicators/shifts`, ({ request }) => {
        const data = echo(areaIndicators('shift'), new URL(request.url).searchParams);
        return HttpResponse.json({
          ...data,
          groups: data.groups.map((group, index) =>
            index === 1 ? { ...group, shift_label: 'Cuadrilla B' } : group,
          ),
        });
      }),
    );
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await chooseArea(form);
    consult(form);
    const result = await table(view.container);
    const rows = [...result.querySelectorAll<HTMLElement>('tr[data-part="group"] th')];
    expect(rows[1]?.textContent).toBe(
      `01/12/2026 · ${text('scr13_process.indicators.shift_invalid')}`,
    );
    expect(view.container.textContent).not.toMatch(FORBIDDEN);
    const own = Object.entries(await import('@/texts/scr13_process.json'))
      .filter(([key]) => key.startsWith('scr13_process.'))
      .flatMap(([, value]) => (typeof value === 'string' ? [value] : []));
    for (const value of own) expect(value).not.toMatch(FORBIDDEN);
  });

  it('zona unipersonal en el área: no se ofrece el turno y se explica', async () => {
    const f = await fixture();
    server.use(
      http.get(`${API}/zones/:zone_id/catalog`, ({ params }) =>
        HttpResponse.json(
          catalogVersion(String(params.zone_id), { single: String(params.zone_id) === POPE }),
        ),
      ),
    );
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await within(form).findByRole('option', { name: 'Fabricación' }, WAIT);
    fireEvent.change(within(form).getByLabelText(text('area_filter.label')), {
      target: { value: FABRICATION },
    });
    await waitFor(() => {
      expect(view.container.querySelector('[data-part="shift_hidden"]')).not.toBeNull();
    }, WAIT);
    const options = within(
      within(form).getByLabelText(text('scr13_process.indicators.group_by')),
    ).getAllByRole<HTMLOptionElement>('option');
    expect(options.map((option) => option.value)).toEqual(['day', 'month']);
    consult(form);
    await table(view.container);
    const asked = f.requests.find((url) => url.pathname === '/indicators/shifts');
    expect(asked?.searchParams.get('group_by')).toBe('day');
  });

  it.each([
    ['fleet_indicators_single_occupancy_shift', 'single_occupancy_shift'],
    ['fleet_indicators_calendar_days_too_long', 'calendar_days_too_long'],
    ['fleet_indicators_shifts_not_configured', 'shifts_not_configured'],
  ] as const)('el 400 %s se explica en lenguaje llano', async (detail, problem) => {
    const f = await fixture(['metrics.read']);
    server.use(
      http.get(`${API}/indicators/shifts`, () =>
        apiError('invalid_request', 400, { detailCode: detail }),
      ),
    );
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await chooseArea(form);
    consult(form);
    const alert = await screen.findByRole('alert', {}, WAIT);
    expect(alert.dataset.problem).toBe(problem);
    expect(alert.textContent).toBe(text(`scr13_process.problem.${problem}`));
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('más de 366 días: el límite se explica', async () => {
    const f = await fixture(READ);
    server.use(http.get(`${API}/indicators/shifts`, () => apiError('period_too_long', 400)));
    render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await chooseArea(form);
    consult(form);
    const alert = await screen.findByRole('alert', {}, WAIT);
    expect(alert.textContent).toBe(text('scr13_process.problem.period_too_long_indicators'));
  });

  it('una respuesta de otro nivel o periodo no se pinta', async () => {
    const f = await fixture();
    server.use(
      http.get(`${API}/indicators/shifts`, ({ request }) =>
        HttpResponse.json({
          ...echo(areaIndicators('shift'), new URL(request.url).searchParams),
          id: POPE,
        }),
      ),
    );
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await chooseArea(form);
    consult(form);
    await screen.findByRole('alert', {}, WAIT);
    expect(view.container.querySelector('[data-part="indicators"]')).toBeNull();
  });

  it('una fecha final anterior a la inicial no consulta', async () => {
    const f = await fixture();
    render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await chooseArea(form);
    const [from, to] = within(form).getAllByPlaceholderText(
      text('components_dates.date_placeholder'),
    );
    fireEvent.change(must(from, 'desde'), { target: { value: '10/12/2026' } });
    fireEvent.change(must(to, 'hasta'), { target: { value: '01/12/2026' } });
    consult(form);
    const alert = await screen.findByRole('alert', {}, WAIT);
    expect(alert.textContent).toBe(text('scr13_process.indicators.range_invalid'));
    expect(f.requests.some((url) => url.pathname === '/indicators/shifts')).toBe(false);
  });
  it('nivel organización bajo concesión: pide la organización de la jerarquía, no la de la sesión', async () => {
    const f = await fixture();
    const client = '0190a1b2-0000-7000-8000-0000000006f2';
    const tree = hierarchy(client);
    server.use(
      http.get(`${API}/hierarchy`, () =>
        HttpResponse.json({
          ...tree,
          organization: { ...tree.organization, name: 'Cliente sintético' },
        }),
      ),
      http.get(`${API}/indicators/shifts`, ({ request }) => {
        const query = new URL(request.url).searchParams;
        const data: Indicators = {
          ...echo(areaIndicators('day'), query),
          level: 'organization',
          id: query.get('id') ?? '',
        };
        return HttpResponse.json(data);
      }),
    );
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await within(form).findByRole('option', { name: 'Fabricación' }, WAIT);
    fireEvent.change(within(form).getByLabelText(text('scr13_process.indicators.level')), {
      target: { value: 'organization' },
    });
    consult(form);
    await table(view.container);
    const asked = f.requests.find((url) => url.pathname === '/indicators/shifts');
    expect(asked?.searchParams.get('level')).toBe('organization');
    expect(asked?.searchParams.get('id')).toBe(client);
    expect(client).not.toBe(f.organizationId);
    expect(view.container.querySelector('[data-part="indicators_status"]')?.textContent).toBe(
      fill('scr13_process.indicators.status', { name: 'Cliente sintético', count: 1 }),
    );
  });

  it('una parte sin esa señal o condición dice «no aplica», nunca «sin marcha» ni 0', async () => {
    const f = await fixture();
    server.use(
      http.get(`${API}/indicators/shifts`, ({ request }) => {
        const data = echo(areaIndicators('day'), new URL(request.url).searchParams);
        return HttpResponse.json({
          ...data,
          groups: data.groups.map((group) => ({
            ...group,
            parts: group.parts.map((part) =>
              part.id === FOSO
                ? {
                    ...part,
                    totals: totals({
                      signals: totals().signals.filter((s) => s.signal_code !== 'DOOR-P1'),
                      conditions: [],
                    }),
                  }
                : part,
            ),
          })),
        });
      }),
    );
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await chooseArea(form, 'day');
    consult(form);
    const result = await table(view.container);
    const foso = must(result.querySelector<HTMLElement>(`tr[data-id="${FOSO}"]`), 'la fila');
    const cell = (part: string) =>
      foso.querySelector<HTMLElement>(`[data-part="${part}"][data-signal="DOOR-P1"]`)?.textContent;
    const notApplicable = text('scr13_process.indicators.not_applicable');
    expect(cell('availability')).toBe(notApplicable);
    expect(cell('deasserts')).toBe(notApplicable);
    expect(foso.querySelector('[data-part="entries"]')?.textContent).toBe(notApplicable);
    const pope = must(result.querySelector<HTMLElement>(`tr[data-id="${POPE}"]`), 'la fila');
    expect(pope.querySelector('[data-part="entries"]')?.textContent).toBe('4');
  });

  it('una jerarquía sin la lista de áreas (opcional en la API) no tumba la pantalla', async () => {
    const f = await fixture();
    const tree = hierarchy(f.organizationId);
    server.use(
      http.get(`${API}/hierarchy`, () =>
        HttpResponse.json({
          ...tree,
          // Sin `areas` ni `area_id`: los campos opcionales que un servidor puede omitir.
          plants: tree.plants.map((plant) => ({
            plant_id: plant.plant_id,
            code: plant.code,
            name: plant.name,
            timezone: plant.timezone,
            country: plant.country,
            status: plant.status,
            data_region: plant.data_region,
            zones: plant.zones.map((zone) => ({
              zone_id: zone.zone_id,
              plant_id: zone.plant_id,
              code: zone.code,
              name: zone.name,
              node_id: zone.node_id,
            })),
          })),
        }),
      ),
      http.get(`${API}/indicators/shifts`, ({ request }) => {
        const query = new URL(request.url).searchParams;
        const data: Indicators = {
          ...echo(areaIndicators('day'), query),
          level: 'zone',
          id: query.get('id') ?? '',
        };
        return HttpResponse.json(data);
      }),
    );
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    fireEvent.change(within(form).getByLabelText(text('scr13_process.indicators.level')), {
      target: { value: 'zone' },
    });
    await within(form).findByRole('option', { name: 'Zona Azul Pope' }, WAIT);
    fireEvent.change(within(form).getByLabelText(text('scr13_process.zone')), {
      target: { value: POPE },
    });
    consult(form);
    await table(view.container);
    expect(view.container.querySelector('[data-part="indicators_status"]')?.textContent).toBe(
      fill('scr13_process.indicators.status', { name: 'Zona Azul Pope', count: 1 }),
    );
  });

  it('A-154 E7: sin señal dura «No calculable», sin insumo «Sin dato», en curso, y el gráfico sin ellos', async () => {
    const f = await fixture();
    const blind = inZone({
      status: 'not_computable',
      confirmed_ms: null,
      pending_ms: null,
      controlled_ms: null,
      counted_ms: null,
      observable_ms: null,
    });
    server.use(
      http.get(`${API}/indicators/shifts`, ({ request }) => {
        const query = new URL(request.url).searchParams;
        const data = echo(areaIndicators('day'), query);
        const [first] = data.groups;
        if (first === undefined) throw new Error('sin grupo');
        const [pope, foso] = first.parts;
        if (pope === undefined || foso === undefined) throw new Error('sin zonas');
        return HttpResponse.json({
          ...data,
          groups: [
            {
              ...first,
              totals: totals({ in_zone: blind }),
              parts: [
                { ...pope, totals: totals({ in_zone: { ...blind, status: 'unavailable' } }) },
                {
                  ...foso,
                  totals: totals({ in_zone: inZone({ zones: 1, in_progress: true }) }),
                },
              ],
            },
          ],
        } satisfies Indicators);
      }),
    );
    const view = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await chooseArea(form, 'day');
    consult(form);
    const result = await table(view.container);
    const status = (row: Element | undefined) =>
      row?.querySelector<HTMLElement>('[data-part="in_zone"]');
    const [group] = [...result.querySelectorAll('tr[data-part="group"]')];
    const parts = [...result.querySelectorAll('tr[data-part="part"]')];
    expect(status(group)?.dataset.status).toBe('not_computable');
    // El total de un área con una zona sin señal no dice «la zona no tiene señal dura».
    expect(status(group)?.textContent).toBe(text('scr13_process.indicators.not_computable_zones'));
    expect(status(parts[0])?.textContent).toBe(text('scr13_process.indicators.unavailable'));
    // Nunca 0 en lugar de «no calculable» (D11): ninguna cifra en esas celdas.
    expect(status(group)?.querySelector('[data-part="in_zone_value"]')).toBeNull();
    expect(group?.querySelector('[data-part="controlled"]')?.textContent).toBe(
      text('common.duration_unavailable'),
    );
    expect(
      [...(parts[1]?.querySelectorAll('[data-part="in_zone_note"]') ?? [])].map(
        (note) => note.textContent,
      ),
    ).toContain(text('scr13_process.indicators.in_progress'));
    expect(view.container.querySelector('[data-part="chart_omitted"]')?.textContent).toBe(
      text('scr13_process.indicators.chart_omitted'),
    );
  });

  it('«Turno» no se ofrece mientras el catálogo de las zonas no ha respondido', async () => {
    const f = await fixture();
    let release: () => void = () => undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.get(`${API}/zones/:zone_id/catalog`, async ({ params }) => {
        await gate;
        return HttpResponse.json(catalogVersion(String(params.zone_id)));
      }),
    );
    render(<IndicatorsHost />, { wrapper: f.Wrapper });
    const form = await section();
    await within(form).findByRole('option', { name: 'Fabricación' }, WAIT);
    fireEvent.change(within(form).getByLabelText(text('area_filter.label')), {
      target: { value: FABRICATION },
    });
    const values = () =>
      within(within(form).getByLabelText(text('scr13_process.indicators.group_by')))
        .getAllByRole<HTMLOptionElement>('option')
        .map((option) => option.value);
    await waitFor(() => {
      expect(f.requests.some((url) => url.pathname.endsWith('/catalog'))).toBe(true);
    }, WAIT);
    expect(values()).toEqual(['day', 'month']);
    release();
    await waitFor(() => {
      expect(values()).toEqual(['shift', 'day', 'month']);
    }, WAIT);
  });
});
