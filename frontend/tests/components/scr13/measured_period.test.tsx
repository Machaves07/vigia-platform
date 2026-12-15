/**
 * A-139, entrega 3 · La Semana y el Mes de Métricas, con MSW y resúmenes sintéticos. Las
 * comprobaciones van por `data-part` y por clave de texto, nunca por subcadenas sueltas.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import type { ReactNode } from 'react';
import { Route, Routes, useLocation } from 'react-router';
import { beforeEach, describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import Reports from '@/pages/scr12/reports';
import Page from '@/pages/scr13/metrics';
import Program from '@/pages/scr13/process';
import { counted, duration, fill, percent } from '@/pages/scr13/metrics/format';
import { periodOf, periodWhen } from '@/pages/scr13/metrics/periods';
import type { MeasuredSummary } from '@/ports/scr13Measured';
import { text } from '@/texts';
import { apiError } from '../../msw/handlers';
import { server } from '../../msw/server';
import {
  band,
  datesBetween,
  emptySummary,
  futureDay,
  hour,
  summary,
  summaryDay,
  summaryNode,
  summaryZone,
} from '../../support/measured_summary';
import { API, fixture, OTHER, WAIT, ZONE } from './support';

const COORDINATOR = ['metrics.read', 'exposure.read', 'findings.read', 'findings.classify'];
const NORTH = 'Zona sintética 1';
const NOW = Date.parse('2026-03-11T15:00:00.000Z');
const TODAY = '2026-03-11';

function Where(): ReactNode {
  const { pathname, search } = useLocation();
  return <output data-testid="where">{`${pathname}${search}`}</output>;
}

const where = () => new URL(screen.getByTestId('where').textContent, API);

type Answer = (from: string, to: string, zoneId: string | null) => MeasuredSummary | Response;

async function open(route: string, answer?: Answer, permissions = COORDINATOR) {
  const f = await fixture([...permissions], {
    timeZone: 'America/Bogota',
    now: NOW,
    route: `/metrics${route}`,
    zones: [ZONE, OTHER],
  });
  const asked: URL[] = [];
  server.use(
    http.get(`${API}/accreditation/measured-exposure/summary`, ({ request }) => {
      const url = new URL(request.url);
      asked.push(url);
      const [from, to] = [url.searchParams.get('from') ?? '', url.searchParams.get('to') ?? ''];
      const zoneId = url.searchParams.get('zone_id');
      const given =
        answer === undefined
          ? emptySummary(from, to, zoneId === null ? [ZONE, OTHER] : [zoneId], TODAY)
          : answer(from, to, zoneId);
      return given instanceof Response ? given : HttpResponse.json(given);
    }),
  );
  const view = render(
    <>
      <Routes>
        <Route path="/metrics" element={<Page />} />
        <Route path="*" element={<p>{'otra pantalla'}</p>} />
      </Routes>
      <Where />
    </>,
    { wrapper: f.Wrapper },
  );
  return { ...view, asked };
}

function need<T>(found: T | null | undefined): T {
  if (found == null) throw new Error('Falta un elemento de la pantalla');
  return found;
}

const part = (container: ParentNode, name: string) =>
  container.querySelector<HTMLElement>(`[data-part="${name}"]`);
const parts = (container: ParentNode, name: string) => [
  ...container.querySelectorAll<HTMLElement>(`[data-part="${name}"]`),
];

async function shown(container: ParentNode, name: string): Promise<HTMLElement> {
  return waitFor(() => need(part(container, name)), WAIT);
}

/** Un mes de marzo: del 1 al 4 sin dato, del 5 al 10 con dato, hoy a medias y lo demás por llegar. */
function march(zoneId: string, peak = 360, extra: Parameters<typeof summaryZone>[2] = {}) {
  return summaryZone(
    zoneId,
    datesBetween('2026-03-01', '2026-03-31').map((day) => {
      const n = Number(day.slice(8));
      if (n <= 4) return summaryDay(day, { received: 0 });
      if (n === 7) return summaryDay(day, { seconds: peak, pending: 2 });
      if (n === 8) return summaryDay(day, { seconds: 0, hours: 0 });
      if (n <= 10) return summaryDay(day, { seconds: 36, confirmed: 1 });
      if (n === 11)
        return summaryDay(day, {
          seconds: 9,
          received: 600,
          expected: 600,
          elapsed: 600,
          hours: 8,
        });
      return futureDay(day);
    }),
    {
      bands: [
        band('06:00', '14:00', 120, 40, { registered: 2, pending: 2 }),
        band('14:00', '22:00', 300, 40, { registered: 1, confirmed: 1, reviewed: 1 }),
        band('22:00', '06:00', 60, 40),
      ],
      ...extra,
    },
  );
}

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});

describe('Métricas · el Mes de una zona', { timeout: 60_000 }, () => {
  it('pide el mes de la zona y dibuja cada día con la misma escala; pasa axe', async () => {
    const view = await open(`?z=${ZONE}&v=mes&d=2026-03-10`, (from, to) =>
      summary(from, to, [march(ZONE)]),
    );
    const days = await shown(view.container, 'period_days');
    expect(Object.fromEntries(view.asked[0]?.searchParams ?? [])).toEqual({
      from: '2026-03-01',
      to: '2026-03-31',
      zone_id: ZONE,
    });
    const links = parts(days, 'period_day');
    expect(links.map((link) => link.dataset.day)).toEqual(datesBetween('2026-03-05', '2026-03-11'));
    expect(links.filter((link) => link.dataset.top === 'true').map((l) => l.dataset.day)).toEqual([
      '2026-03-07',
    ]);
    // El 8 tuvo dato y nada de marcha: sin porcentaje, nunca 0 %.
    expect(links.find((link) => link.dataset.day === '2026-03-08')?.dataset.kind).toBe('idle');
    const gaps = [...days.querySelectorAll<HTMLElement>('li[data-kind]')].map((gap) => [
      gap.dataset.kind,
      gap.style.gridColumn,
    ]);
    expect(gaps).toEqual([
      ['none', 'span 4'],
      ['future', 'span 20'],
    ]);
    // La exposición oficial (BR-LAZ-118) sigue debajo, con su cobertura.
    expect(
      await screen.findByRole('heading', { name: text('scr13.title'), level: 1 }, WAIT),
    ).toBeDefined();
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('tocar un día lo abre en el Día de la misma zona', async () => {
    const view = await open(`?z=${ZONE}&v=mes&d=2026-03-10`, (from, to) =>
      summary(from, to, [march(ZONE)]),
    );
    const days = await shown(view.container, 'period_days');
    fireEvent.click(need(days.querySelector('[data-day="2026-03-07"]')));
    await waitFor(() => {
      expect(where().search).toBe(`?z=${ZONE}&d=2026-03-07`);
    }, WAIT);
  });

  it('con días sin dato aconseja comparar por porcentaje y no por el total', async () => {
    const view = await open(`?z=${ZONE}&v=mes&d=2026-03-10`, (from, to) =>
      summary(from, to, [march(ZONE)]),
    );
    const say = await shown(view.container, 'say');
    const period = periodOf('month', '2026-03-10');
    expect(say.querySelector('small')?.textContent).toBe(
      `${counted('scr13_period.say.review', 2)} ${counted('scr13_period.say.gaps', 4, {
        this: text('scr13_period.this.month'),
      })}`,
    );
    expect(say.querySelector('p > span')?.textContent).toContain(periodWhen(period).slice(1));
  });

  it('por franja horaria: horas, nunca turnos con nombre, y cada una con su tabla', async () => {
    const view = await open(`?z=${ZONE}&v=mes&d=2026-03-10`, (from, to) =>
      summary(from, to, [march(ZONE)]),
    );
    const bands = await shown(view.container, 'period_bands');
    const rows = parts(bands, 'band');
    expect(rows.map((row) => row.querySelector('th')?.textContent)).toEqual([
      '06:00–14:00',
      '14:00–22:00',
      '22:00–06:00',
    ]);
    expect(rows.map((row) => row.dataset.top)).toEqual([undefined, 'true', undefined]);
    expect(rows.map((row) => row.querySelectorAll('td')[2]?.textContent)).toEqual([
      fill('scr13_period.bands.pending', { count: 2 }),
      '1',
      text('scr13_period.bands.none'),
    ]);
    expect(rows[1]?.querySelectorAll('td')[0]?.textContent).toContain(percent(300 / (40 * 3600)));
    expect(rows[1]?.querySelectorAll('td')[1]?.textContent).toBe(duration(300_000));
    expect(bands.querySelector('caption')?.textContent).toBe(text('scr13_period.bands.caption'));
    expect(bands.textContent).not.toMatch(/turno/i);
    // A 390 y a 1366 px la tabla cabe en su tarjeta: si no, se desplaza dentro, nunca fuera.
    const box = need(part(bands, 'bands_table')?.parentElement);
    expect(box.getAttribute('role')).toBe('group');
    expect(box.tabIndex).toBe(0);
    expect(box.className).toMatch(/tableBox/);
  });

  it('de las señales solo dice si no cambiaron o si se abrieron en marcha', async () => {
    const view = await open(`?z=${ZONE}&v=mes&d=2026-03-10`, (from, to) =>
      summary(from, to, [
        march(ZONE, 360, {
          signals: [
            {
              signal_code: 'S-1',
              role: 'guard',
              description_es: 'Resguardo sintético',
              unchanged: true,
              opened_running: false,
            },
            {
              signal_code: 'S-2',
              role: 'guard',
              description_es: 'Puerta sintética (contacto)',
              unchanged: false,
              opened_running: true,
            },
            {
              signal_code: 'S-3',
              role: 'auxiliary',
              description_es: null,
              unchanged: false,
              opened_running: false,
            },
          ],
        }),
      ]),
    );
    const signals = await shown(view.container, 'period_signals');
    const when = periodWhen(periodOf('month', '2026-03-10'));
    expect([...signals.querySelectorAll('li')].map((li) => li.textContent)).toEqual([
      fill('scr13_period.signals.unchanged', { signal: 'Resguardo sintético', when }),
      fill('scr13_period.signals.opened', { signal: 'Puerta sintética', when }),
    ]);
    expect(signals.textContent).not.toContain('%');
  });

  it('una zona de una sola persona no se reparte por franja', async () => {
    const view = await open(`?z=${ZONE}&v=mes&d=2026-03-10`, (from, to) =>
      summary(from, to, [
        march(ZONE, 360, { bands: null, hours: null, signals: null, single: true }),
      ]),
    );
    const bands = await shown(view.container, 'period_bands');
    expect(part(bands, 'single')?.textContent).toBe(text('scr13_period.bands.single'));
    expect(part(view.container, 'period_signals')).toBeNull();
  });

  it('sin datos no inventa un porcentaje y lo dice', async () => {
    const view = await open(`?z=${ZONE}&v=mes&d=2026-03-10`);
    const say = await shown(view.container, 'say');
    const when = periodWhen(periodOf('month', '2026-03-10'));
    expect(say.querySelector('p > span')?.textContent).toBe(
      fill('scr13_period.say.no_data', {
        When: when.charAt(0).toUpperCase() + when.slice(1),
        place: NORTH,
      }),
    );
    // Sin marcha no hay porcentaje: el de exposición no es 0 %, es «—».
    const ratio = need(view.container.querySelector('[data-card="ratio"]'));
    expect(ratio.querySelector('p + p')?.textContent).toBe(percent(null));
    expect(parts(view.container, 'period_day')).toEqual([]);
  });
});

describe('Métricas · la Semana', { timeout: 60_000 }, () => {
  const week = (from: string, to: string) =>
    summary(from, to, [
      summaryZone(
        ZONE,
        datesBetween(from, to).map((day) =>
          day > TODAY ? futureDay(day) : summaryDay(day, { seconds: 60 }),
        ),
        {
          hours: [hour(2, 30), hour(7, 90), hour(8, 10), hour(15, 60), hour(23, 45)],
          bands: [band('00:00', '00:00', 120, 48)],
        },
      ),
    ]);

  it('va de lunes a domingo, resalta las tres horas más altas y se mueve de semana', async () => {
    const view = await open(`?z=${ZONE}&v=semana&d=${TODAY}`, week);
    const hours = await shown(view.container, 'period_hours');
    expect(Object.fromEntries(view.asked[0]?.searchParams ?? [])).toEqual({
      from: '2026-03-09',
      to: '2026-03-15',
      zone_id: ZONE,
    });
    expect(
      parts(hours, 'period_hour')
        .filter((each) => each.dataset.top === 'true')
        .map((each) => each.dataset.hour),
    ).toEqual(['7', '15', '23']);
    expect(part(view.container, 'period_name')?.textContent).toBe(
      fill('scr13_period.week', { from: '9', to: '15 de marzo' }),
    );
    expect(need(part(view.container, 'next_period'))).toHaveProperty('disabled', true);
    fireEvent.click(need(part(view.container, 'previous_period')));
    await waitFor(() => {
      expect(where().searchParams.get('d')).toBe('2026-03-02');
    }, WAIT);
    expect(where().searchParams.get('v')).toBe('semana');
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('el periodo se elige junto al Día y al Mes', async () => {
    const view = await open(`?z=${ZONE}&v=semana&d=${TODAY}`, week);
    await shown(view.container, 'period_days');
    const pressed = screen
      .getByRole('group', { name: text('scr13_day.period') })
      .querySelector('[aria-pressed="true"]');
    expect(pressed?.getAttribute('data-option')).toBe('week');
  });
});

describe('Métricas · la Semana y el Mes de todas las zonas', { timeout: 60_000 }, () => {
  it('con demasiadas zonas lo dice y ofrece abrirlas una por una, sin un error genérico', async () => {
    const view = await open('?v=mes&d=2026-03-10', () => apiError('period_too_long', 400));
    const notice = await shown(view.container, 'too_many');
    expect(notice.querySelector('p')?.textContent).toBe(
      fill('scr13_period.too_many', { this: text('scr13_period.this.month') }),
    );
    const links = [...notice.querySelectorAll('a')].map((link) => link.getAttribute('href'));
    expect(links).toEqual([
      `/metrics?z=${ZONE}&v=mes&d=2026-03-10`,
      `/metrics?z=${OTHER}&v=mes&d=2026-03-10`,
    ]);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('una fila por zona en la misma escala, y cada zona se abre en el mismo periodo', async () => {
    const view = await open('?v=mes&d=2026-03-10', (from, to) => {
      const zones = [march(ZONE, 360), march(OTHER, 720)];
      return summary(from, to, zones, [summaryNode('0190a1b2-0000-7000-8000-0000000000a1', zones)]);
    });
    const days = await shown(view.container, 'period_days');
    expect(Object.fromEntries(view.asked[0]?.searchParams ?? [])).toEqual({
      from: '2026-03-01',
      to: '2026-03-31',
    });
    const bar = (zone: string) =>
      need(
        days.querySelector<HTMLElement>(
          `[data-zone="${zone}"] [data-day="2026-03-07"] [aria-hidden="true"]:last-child`,
        ),
      ).style.height;
    expect(bar(OTHER)).toBe('100%');
    expect(bar(ZONE)).toBe('50%');
    const see = screen.getByRole('link', { name: fill('scr13_period.zones.see', { zone: NORTH }) });
    expect(see.getAttribute('href')).toBe(`/metrics?z=${ZONE}&v=mes&d=2026-03-10`);
    expect(parts(view.container, 'period_bands')).toHaveLength(2);
    const say = await shown(view.container, 'say');
    expect(say.textContent).toContain(text('scr13_period.say.the_zones'));
  });
});

describe('Informes · el resumen de la semana', { timeout: 60_000 }, () => {
  it('conserva el resumen de siempre y enlaza la Semana y los indicadores del programa', async () => {
    const f = await fixture([...COORDINATOR, 'executive_summary.read'], {
      now: NOW,
      route: '/reports',
    });
    render(<Reports />, { wrapper: f.Wrapper });
    const link = await waitFor(
      () => need(document.querySelector<HTMLAnchorElement>('a[data-slot="SCR-13:metrics"]')),
      WAIT,
    );
    expect(link.getAttribute('href')).toBe('/metrics?v=semana');
    expect(link.textContent).toContain(text('scr12_reports.week'));
    const weekly = need(document.querySelector('a[data-slot="SCR-13:weekly"]'));
    expect(weekly.getAttribute('href')).toBe('/metrics/weekly');
    expect(weekly.textContent).toContain(text('coordinator.reports.weekly'));
    const program = need(document.querySelector('a[data-slot="SCR-13:process"]'));
    expect(program.getAttribute('href')).toBe('/metrics/process');
    expect(program.textContent).toContain(text('scr12_reports.program'));
  });

  it('los indicadores del programa tienen su página, con sus niveles', async () => {
    const f = await fixture([...COORDINATOR], { now: NOW, route: '/metrics/process' });
    render(<Program />, { wrapper: f.Wrapper });
    expect(
      await screen.findByRole('heading', { name: text('scr13_period.program'), level: 1 }, WAIT),
    ).toBeDefined();
    expect(
      await screen.findByRole('heading', { name: text('scr13_process.indicators.title') }, WAIT),
    ).toBeDefined();
  });
});
