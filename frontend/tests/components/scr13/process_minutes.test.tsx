/**
 * TASK-625 · minuto a minuto (V3.3; BR-CTR-52, BR-LAZ-06): con MSW y un día sintético, la
 * velocidad, las franjas de P1 y del jumbo y la presencia por condición se dibujan; un hueco de 20
 * minutos se ve como hueco (mutación `m_hueco_como_cero`). Comprobaciones por `data-part` y por
 * clave de texto, nunca por subcadena.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import type { ComponentType } from 'react';
import { descriptor } from '@/pages/scr13/descriptor';
import Program from '@/pages/scr13/process';
import { fill } from '@/pages/scr13/process/format';
import {
  CLOSED_GRACE_MS,
  gaps,
  localDay,
  requestRange,
  signalState,
  slots,
} from '@/pages/scr13/process/series';
import { text } from '@/texts';
import { duration } from '@/texts/duration';
import { apiError } from '../../msw/handlers';
import { server } from '../../msw/server';
import {
  API,
  DAY_START,
  POPE,
  READ,
  STANDARD,
  TZ,
  WAIT,
  catalogVersion,
  fixture,
  MinuteHost,
  minuteSeries,
} from './process_support';

const MINUTE = 60_000;

function strip(container: HTMLElement, title: string) {
  const found = [...container.querySelectorAll<HTMLElement>('[data-part="strip"]')].find(
    (figure) => figure.dataset.signal === title,
  );
  if (found === undefined) throw new Error(`Sin franja ${title}`);
  return [...found.querySelectorAll<HTMLElement>('li')].map((li) => ({
    state: li.dataset.state,
    from: Number(li.dataset.from),
    to: Number(li.dataset.to),
  }));
}

describe('SCR-13 · minuto a minuto (TASK-625)', { timeout: 60_000 }, () => {
  it('la dirección es la de los indicadores del programa, con su permiso y sin entrada en el menú', async () => {
    // Desde la entrega 3 de A-139 los indicadores por turno salieron del Mes y se abren desde Informes.
    const group = descriptor.route_groups.find((entry) => entry.id === 'process');
    expect(group?.paths).toEqual(['/metrics/process']);
    expect(group?.required_permissions).toEqual(['metrics.read']);
    expect(group?.menu).toBeUndefined();
    const loaded = (await group?.load()) as { readonly default: ComponentType };
    expect(loaded.default).toBe(Program);
  });

  it('los títulos llevan el nombre del catálogo, con el código como detalle', async () => {
    const f = await fixture();
    const version = catalogVersion(POPE);
    server.use(
      http.get(`${API}/zones/:zone_id/catalog`, () =>
        HttpResponse.json({
          ...version,
          catalog: {
            ...version.catalog,
            signals: version.catalog.signals.map((signal) =>
              signal.code === 'DOOR-P1'
                ? { ...signal, description_es: 'Puerta de acceso cerrada (DI1)' }
                : signal,
            ),
          },
        }),
      ),
    );
    const view = render(<MinuteHost />, { wrapper: f.Wrapper });
    const figure = await waitFor(() => {
      const found = view.container.querySelector('[data-signal="DOOR-P1"]');
      if (found === null) throw new Error('Sin franja');
      return found;
    }, WAIT);
    expect(figure.querySelector('figcaption')?.firstChild?.textContent).toBe(
      'Puerta de acceso cerrada',
    );
    expect(figure.querySelector('[data-part="code"]')?.textContent).toBe('DOOR-P1');
    expect(figure.querySelector('ol')?.getAttribute('aria-label')).toBe('Puerta de acceso cerrada');
    // Sin descripción, el código solo una vez.
    expect(
      view.container.querySelector('[data-signal="CRANE-AT-REST"] [data-part="code"]'),
    ).toBeNull();
  });

  it('dibuja velocidad, franjas y presencia por condición; el hueco de 20 min es hueco y pasa axe', async () => {
    const f = await fixture();
    const view = render(<MinuteHost />, { wrapper: f.Wrapper });
    const status = await screen.findByRole('status', {}, WAIT);
    await waitFor(() => {
      expect(view.container.querySelector('[data-part="minute_status"]')).not.toBeNull();
    }, WAIT);
    expect(view.container.querySelector('[data-part="minute_status"]')?.textContent).toBe(
      fill('scr13_process.minute.status', {
        zone: 'Zona Azul Pope',
        day: '01/12/2026',
        received: 100,
        expected: 120,
      }),
    );
    expect(status).toBeDefined();
    // Se pidió el día local completo de la planta, sin alinear (zona con varias personas).
    const asked = f.requests.find((url) => url.pathname === `/zones/${POPE}/minutes`);
    expect(asked?.searchParams.get('from')).toBe('2026-12-01T05:00:00.000Z');
    expect(asked?.searchParams.get('to')).toBe('2026-12-02T05:00:00.000Z');
    // Datos parciales con su aviso.
    expect(view.container.querySelector('[data-part="partial"]')?.textContent).toBe(
      fill('scr13_process.minute.partial', { received: 100, expected: 120 }),
    );
    // El hueco: uno solo, de 20 minutos, de 00:50 a 01:10.
    const holes = [...view.container.querySelectorAll<HTMLElement>('[data-part="gap"]')];
    expect(holes.map((hole) => hole.textContent)).toEqual([
      fill('scr13_process.minute.gap', { from: '00:50', to: '01:10', minutes: 20 }),
    ]);
    // Franjas: la marcha primero y luego las de rol guard (P1 y jumbo), después el resto.
    const titles = [...view.container.querySelectorAll<HTMLElement>('[data-part="strip"]')].map(
      (figure) => figure.dataset.signal,
    );
    expect(titles).toEqual([
      text('scr13_process.minute.running'),
      'DOOR-P1',
      'JUMBO-IN-POSITION',
      'CRANE-AT-REST',
    ]);
    const at = (minute: number) => DAY_START + minute * MINUTE;
    expect(strip(view.container, 'DOOR-P1')).toEqual([
      { state: 'deasserted', from: at(0), to: at(30) },
      { state: 'asserted', from: at(30), to: at(50) },
      { state: 'no_data', from: at(50), to: at(70) },
      { state: 'asserted', from: at(70), to: at(120) },
      { state: 'future', from: at(120), to: at(1440) },
    ]);
    expect(strip(view.container, 'JUMBO-IN-POSITION').map((s) => s.state)).toEqual([
      'asserted',
      'no_data',
      'asserted',
      'future',
    ]);
    // Cada tramo se lee por su texto, no solo por su trama.
    const segment = view.container.querySelector<HTMLElement>(
      '[data-signal="DOOR-P1"] li[data-state="no_data"]',
    );
    expect(segment?.textContent).toBe(
      fill('scr13_process.minute.segment', {
        from: '00:50',
        to: '01:10',
        state: text('scr13_process.state.no_data'),
      }),
    );
    // Velocidad: la línea se corta en el hueco (dos tramos), nunca cae a cero.
    const lines = [...view.container.querySelectorAll<HTMLElement>('[data-part="line"]')];
    expect(lines.map((figure) => figure.querySelector('figcaption')?.textContent)).toEqual([
      'JUMBO-METERS',
      'SPEED',
    ]);
    for (const figure of lines) {
      const d = figure.querySelector('.recharts-line-curve')?.getAttribute('d') ?? '';
      expect(d.match(/M/g)?.length, figure.textContent).toBe(2);
    }
    expect(view.container.querySelector('[data-part="threshold"]')?.textContent).toBe(
      fill('scr13_process.minute.threshold', { value: 100, unit: 'm_min' }),
    );
    // Presencia total, en marcha y por condición (con el nombre del catálogo).
    const bars = [...view.container.querySelectorAll<HTMLElement>('[data-part="bars"]')].map(
      (figure) => figure.querySelector('figcaption')?.textContent,
    );
    expect(bars).toEqual([
      text('scr13_process.minute.presence'),
      text('scr13_process.minute.presence_running'),
      fill('scr13_process.minute.condition', { name: 'Persona con la puerta de acceso cerrada' }),
    ]);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('la tabla equivalente marca los 20 minutos sin dato como «sin dato», nunca como 0', async () => {
    const f = await fixture();
    const view = render(<MinuteHost />, { wrapper: f.Wrapper });
    const toggle = await screen.findByRole(
      'button',
      { name: text('scr13_process.minute.show_table') },
      WAIT,
    );
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    fireEvent.click(toggle);
    const table = view.container.querySelector<HTMLElement>('[data-part="minute_table"]');
    if (table === null) throw new Error('Sin tabla');
    // m_columna_con_otro_nombre: la columna se llama como la cifra de Proceso, sin «(segundos)».
    const headings = [...table.querySelectorAll('thead th')].map((th) => th.textContent);
    expect(headings).toContain(text('scr13_process.minute.presence_running_column'));
    expect(headings).toContain(text('scr13_process.minute.presence_column'));
    expect(headings).not.toContain(text('scr13_process.minute.presence_running'));
    const rows = [...table.querySelectorAll<HTMLElement>('tbody tr')];
    expect(rows).toHaveLength(120);
    const empty = rows.filter((row) => row.dataset.state === 'no_data');
    expect(empty).toHaveLength(20);
    expect(empty[0]?.querySelector('th')?.textContent).toBe('00:50');
    expect(empty[0]?.querySelector('td')?.textContent).toBe(text('scr13_process.minute.no_data'));
    expect(await axe(table)).toHaveNoViolations();
  });

  it('sin catalog.read, los nombres son los que ya trae el día', async () => {
    const f = await fixture(['metrics.read']);
    const view = render(<MinuteHost descriptions={new Map([['DOOR-P1', 'Puerta (DI1)']])} />, {
      wrapper: f.Wrapper,
    });
    await waitFor(() => {
      expect(
        view.container.querySelector('[data-signal="DOOR-P1"] figcaption')?.firstChild?.textContent,
      ).toBe('Puerta');
    }, WAIT);
  });

  it('m_hueco_como_cero: la cuadrícula deja el hueco en null y lo cuenta como hueco', () => {
    const series = minuteSeries(POPE);
    const range = localDay('2026-12-01', TZ);
    const list = slots(series, range, DAY_START + 120 * MINUTE);
    expect(list).toHaveLength(1440);
    const missing = list.filter((slot) => slot.point === null && !slot.future);
    expect(missing).toHaveLength(20);
    expect(gaps(list, 1)).toEqual([
      { fromMs: DAY_START + 50 * MINUTE, toMs: DAY_START + 70 * MINUTE, minutes: 20 },
    ]);
  });

  it('m_fraccion_es_cambio: una fracción sin lectura no es un cambio; solo lo es `changes > 0`', async () => {
    const f = await fixture();
    const partial = { asserted_ms: 59_516, invalid_ms: 484, asserted_running_ms: 59_516 };
    const points = minuteSeries(POPE).points.map((point, index) => ({
      ...point,
      // La marcha también llega recortada cuando falta un trozo de lectura.
      running_ms: index === 20 ? 33_000 : 59_516,
      signals: [
        ...point.signals.map((signal) =>
          signal.asserted_ms === 0
            ? { ...signal, invalid_ms: 484 }
            : { ...signal, ...partial, changes: index === 10 ? 2 : 0 },
        ),
        {
          signal_code: 'RUNNING',
          value_at_close: 'asserted',
          deasserts_while_running: 0,
          ...partial,
          changes: index === 20 ? 2 : 0,
        },
      ],
    }));
    server.use(
      http.get(`${API}/zones/:zone_id/minutes`, () =>
        HttpResponse.json(minuteSeries(POPE, points)),
      ),
    );
    const view = render(<MinuteHost />, { wrapper: f.Wrapper });
    await waitFor(() => {
      expect(view.container.querySelector('[data-part="strip"]')).not.toBeNull();
    }, WAIT);
    expect(strip(view.container, 'DOOR-P1').map((s) => s.state)).toEqual([
      'deasserted',
      'asserted',
      'no_data',
      'asserted',
      'future',
    ]);
    const crane = strip(view.container, 'CRANE-AT-REST');
    expect(crane.map((s) => s.state)).toEqual([
      'asserted',
      'changing',
      'asserted',
      'no_data',
      'asserted',
      'future',
    ]);
    expect(crane[1]).toEqual({
      state: 'changing',
      from: DAY_START + 10 * MINUTE,
      to: DAY_START + 11 * MINUTE,
    });
    // La marcha usa la señal de energía: solo cambió el minuto 20.
    const running = strip(view.container, text('scr13_process.minute.running'));
    expect(running.filter((s) => s.state === 'changing')).toEqual([
      { state: 'changing', from: DAY_START + 20 * MINUTE, to: DAY_START + 21 * MINUTE },
    ]);
  });

  it('m_parada_sin_lectura: sin lectura válida de energía, el minuto es sin dato y no parada', async () => {
    const f = await fixture();
    const points = minuteSeries(POPE).points.map((point, index) => ({
      ...point,
      running_ms: index === 12 || index === 14 ? 0 : 60_000,
      signals: [
        ...point.signals,
        {
          signal_code: 'RUNNING',
          value_at_close: index === 14 ? 'deasserted' : 'asserted',
          asserted_ms: index === 12 || index === 14 ? 0 : 60_000,
          invalid_ms: index === 12 ? 60_000 : 0,
          changes: 0,
          asserted_running_ms: 0,
          deasserts_while_running: 0,
        },
      ],
    }));
    server.use(
      http.get(`${API}/zones/:zone_id/minutes`, () =>
        HttpResponse.json(minuteSeries(POPE, points)),
      ),
    );
    const view = render(<MinuteHost />, { wrapper: f.Wrapper });
    await waitFor(() => {
      expect(view.container.querySelector('[data-part="strip"]')).not.toBeNull();
    }, WAIT);
    const running = strip(view.container, text('scr13_process.minute.running'));
    expect(running.slice(0, 5).map((s) => s.state)).toEqual([
      'asserted',
      'no_data',
      'asserted',
      'deasserted',
      'asserted',
    ]);
    fireEvent.click(screen.getByRole('button', { name: text('scr13_process.minute.show_table') }));
    const table = view.container.querySelector('[data-part="minute_table"]');
    const columns = [...(table?.querySelectorAll('thead th') ?? [])].map((th) => th.textContent);
    const cell = (row: number) =>
      table?.querySelectorAll('tbody tr')[row]?.children[
        columns.indexOf(text('scr13_process.minute.running'))
      ]?.textContent;
    expect(cell(12)).toBe(text('scr13_process.minute.no_data'));
    expect(cell(14)).toBe(duration(0));
  });

  it('m_cambio_tapado: pasó de sí a no con un segundo sin lectura en medio: cambió', () => {
    const [first] = minuteSeries(POPE).points;
    if (first === undefined) throw new Error('Serie vacía');
    const slot = (
      asserted_ms: number,
      invalid_ms: number,
      minutes_received = 1,
      value_at_close: 'asserted' | 'deasserted' | null = 'deasserted',
    ) => ({
      startMs: 0,
      future: false,
      point: {
        ...first,
        minutes_received,
        signals: [
          {
            signal_code: 'S',
            value_at_close,
            asserted_ms,
            invalid_ms,
            changes: 0,
            asserted_running_ms: 0,
            deasserts_while_running: 0,
          },
        ],
      },
    });
    // 20 s sí, 1 s sin lectura y 39 s no: `changes` no lo cuenta.
    expect(signalState(slot(20_000, 1_000), 'S', 1)).toBe('changing');
    expect(signalState(slot(59_516, 484), 'S', 1)).toBe('asserted');
    expect(signalState(slot(0, 484), 'S', 1)).toBe('deasserted');
    expect(signalState(slot(0, 60_000), 'S', 1)).toBe('no_data');
    expect(signalState(slot(60_000, 0, 2), 'S', 2)).toBe('changing');
    // m_minuto_a_medias: el nodo cortó; del minuto llegaron 46 s, todos en «sí».
    expect(signalState(slot(46_876, 0, 1, 'asserted'), 'S', 1)).toBe('asserted');
    // m_ventana_con_cortes: de una ventana de 60 minutos llegaron 50; los otros 10 no cambian nada.
    const received = 50 * 60_000;
    expect(signalState(slot(received, 0, 50), 'S', 60)).toBe('asserted');
    expect(signalState(slot(0, received, 50), 'S', 60)).toBe('no_data');
    expect(signalState(slot(0, 0, 50), 'S', 60)).toBe('deasserted');
    // m_ventana_a_medias: en una unipersonal no llega el cierre; dos cortes, dos minutos a medias.
    const halves = (minutes: number, short: number) => minutes * 60_000 - short;
    expect(signalState(slot(halves(58, 26_000), 0, 58, null), 'S', 60)).toBe('asserted');
    expect(signalState(slot(halves(60, 13_124), 0, 60, null), 'S', 60)).toBe('asserted');
    expect(signalState(slot(20 * 60_000, 0, 58, null), 'S', 60)).toBe('changing');
  });

  it('m_umbral_en_la_primera: el umbral va en la variable que lee la misma fuente que la energía', async () => {
    const f = await fixture();
    const view = render(<MinuteHost />, { wrapper: f.Wrapper });
    await waitFor(() => {
      expect(view.container.querySelector('[data-part="line"]')).not.toBeNull();
    }, WAIT);
    const marked = [...view.container.querySelectorAll<HTMLElement>('[data-part="line"]')]
      .filter((figure) => figure.querySelector('.recharts-reference-line') !== null)
      .map((figure) => figure.querySelector('figcaption')?.textContent);
    // La primera variable en orden alfabético es JUMBO-METERS; el umbral es de la velocidad.
    expect(marked).toEqual(['SPEED']);
  });

  it('zona unipersonal: pide el rango alineado a su ventana y lo explica', async () => {
    const f = await fixture();
    server.use(
      http.get(`${API}/zones/:zone_id/catalog`, ({ params }) =>
        HttpResponse.json(catalogVersion(String(params.zone_id), { single: true, window: 480 })),
      ),
      http.get(`${API}/zones/:zone_id/minutes`, ({ params }) =>
        HttpResponse.json({
          ...minuteSeries(String(params.zone_id), []),
          single_occupancy: true,
          aggregation_minutes: 480,
          minutes_received: 0,
        }),
      ),
    );
    const view = render(<MinuteHost windowMinutes={480} />, { wrapper: f.Wrapper });
    await waitFor(() => {
      expect(view.container.querySelector('[data-part="single_occupancy"]')).not.toBeNull();
    }, WAIT);
    const asked = f.requests.find((url) => url.pathname === `/zones/${POPE}/minutes`);
    // La cuadrícula de 8 h cuenta desde 1970-01-01T00:00Z: 00:00Z del 01-12 a 00:00Z del 02-12.
    expect(asked?.searchParams.get('from')).toBe('2026-12-01T00:00:00.000Z');
    expect(asked?.searchParams.get('to')).toBe('2026-12-02T00:00:00.000Z');
    expect(view.container.querySelector('[data-part="single_occupancy"]')?.textContent).toBe(
      fill('scr13_process.minute.single', { minutes: 480 }),
    );
    expect(view.container.querySelector('[data-part="aligned"]')?.textContent).toBe(
      fill('scr13_process.minute.aligned', { from: '30/11/2026 19:00', to: '01/12/2026 19:00' }),
    );
    // Son las 02:00 locales: ninguna ventana cerró aún (con su hora de margen), y no son huecos.
    expect(view.container.querySelectorAll('[data-part="gap"]')).toHaveLength(0);
    expect(
      within(
        view.container.querySelector<HTMLElement>('[data-part="gaps"]') ?? view.container,
      ).getByText(text('scr13_process.minute.no_gaps'), { exact: true }),
    ).toBeDefined();
  });

  it('el rango alineado nunca pasa de 24 h y no cambia un día ya alineado', () => {
    const day = localDay('2026-12-01', TZ);
    expect(requestRange(day, null)).toEqual(day);
    expect(requestRange(day, 60)).toEqual(day);
    const eight = requestRange(day, 480);
    expect(eight.toMs - eight.fromMs).toBeLessThanOrEqual(24 * 60 * MINUTE);
    const odd = requestRange(day, 45);
    expect(odd.fromMs % (45 * MINUTE)).toBe(0);
    expect(odd.toMs % (45 * MINUTE)).toBe(0);
    expect(odd.toMs - odd.fromMs).toBeLessThanOrEqual(24 * 60 * MINUTE);
  });

  it('sin catalog.read no lee el catálogo y explica el 400 de ventana no alineada', async () => {
    const f = await fixture(['metrics.read']);
    server.use(
      http.get(`${API}/zones/:zone_id/minutes`, () =>
        apiError('invalid_request', 400, { detailCode: 'fleet_minutes_window_not_aligned' }),
      ),
    );
    const view = render(<MinuteHost />, { wrapper: f.Wrapper });
    const alert = await screen.findByRole('alert', {}, WAIT);
    expect(alert.dataset.problem).toBe('window_not_aligned');
    expect(alert.textContent).toBe(text('scr13_process.problem.window_not_aligned'));
    expect(f.requests.some((url) => url.pathname.endsWith('/catalog'))).toBe(false);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('más de 24 h: el límite se explica en lenguaje llano', async () => {
    const f = await fixture(READ);
    server.use(http.get(`${API}/zones/:zone_id/minutes`, () => apiError('period_too_long', 400)));
    render(<MinuteHost />, { wrapper: f.Wrapper });
    const alert = await screen.findByRole('alert', {}, WAIT);
    expect(alert.textContent).toBe(text('scr13_process.problem.period_too_long_minutes'));
  });

  it('una serie de otra zona no se pinta', async () => {
    const f = await fixture();
    server.use(
      http.get(`${API}/zones/:zone_id/minutes`, () => HttpResponse.json(minuteSeries(STANDARD))),
    );
    const view = render(<MinuteHost />, { wrapper: f.Wrapper });
    await screen.findByRole('alert', {}, WAIT);
    expect(view.container.querySelector('[data-part="strip"]')).toBeNull();
  });
  it('zona unipersonal: una ventana cerrada hace 30 min aún no es hueco; cerrada hace 65 min, sí', () => {
    expect(CLOSED_GRACE_MS).toBe(60 * MINUTE);
    const series = {
      ...minuteSeries(POPE, []),
      single_occupancy: true,
      aggregation_minutes: 60,
      minutes_received: 0,
    };
    const range = { fromMs: DAY_START, toMs: DAY_START + 120 * MINUTE };
    const closed = DAY_START + 60 * MINUTE;
    const early = slots(series, range, closed + 30 * MINUTE);
    expect(early.map((slot) => slot.future)).toEqual([true, true]);
    expect(gaps(early, 60)).toEqual([]);
    const late = slots(series, range, closed + 65 * MINUTE);
    expect(late.map((slot) => slot.future)).toEqual([false, true]);
    expect(gaps(late, 60)).toEqual([{ fromMs: DAY_START, toMs: closed, minutes: 60 }]);
  });

  it('un ancho de ventana no positivo no se recorre: la cuadrícula falla y el rango es el día', () => {
    const range = localDay('2026-12-01', TZ);
    for (const width of [0, -15, Number.NaN]) {
      expect(() =>
        slots({ ...minuteSeries(POPE), aggregation_minutes: width }, range, DAY_START),
      ).toThrow(Error);
      expect(requestRange(range, width)).toEqual(range);
    }
  });

  it('una serie con ventana 0 no se pinta: estado de error, sin franjas', async () => {
    const f = await fixture();
    server.use(
      http.get(`${API}/zones/:zone_id/minutes`, ({ params }) =>
        HttpResponse.json({ ...minuteSeries(String(params.zone_id)), aggregation_minutes: 0 }),
      ),
    );
    const view = render(<MinuteHost />, { wrapper: f.Wrapper });
    await screen.findByRole('alert', {}, WAIT);
    expect(view.container.querySelector('[data-part="strip"]')).toBeNull();
  });
});
