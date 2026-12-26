/**
 * A-139 · Métricas de un golpe de vista: el Resumen de las zonas y el Día, con MSW y días
 * sintéticos. Las comprobaciones van por `data-part` y por clave de texto, nunca por subcadenas.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import type { ReactNode } from 'react';
import { Route, Routes, useLocation } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { axe } from 'vitest-axe';

import Page from '@/pages/scr13/metrics';
import { counted, fill, percent } from '@/pages/scr13/metrics/format';
import { seenRunningText } from '@/pages/shared/inZone';
import { duration } from '@/texts/duration';
import type { Measured } from '@/ports/scr13Measured';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { apiError } from '../../msw/handlers';
import { server } from '../../msw/server';
import {
  findingId,
  measured,
  measuredDay,
  measuredZone,
  MEASURED_DAY,
  NOTICE,
  type DayOptions,
  type Seen,
} from '../../support/measured';
import { API, fixture, OTHER, PLANT, WAIT, ZONE } from './support';

const COORDINATOR = ['metrics.read', 'exposure.read', 'findings.read', 'findings.classify'];
const NORTH = 'Zona sintética 1';
const SOUTH = 'Zona sintética 2';
const NODE = '0190a1b2-0000-7000-8000-0000000000a1';
const NOW = Date.parse('2026-03-11T15:00:00.000Z');

const SEEN: readonly Seen[] = [
  { at: 8, state: 'false_alarm', seconds: 10 },
  { at: 82, state: 'pending', seconds: 3 },
  { at: 503, state: 'confirmed', seconds: 21, closed: true },
  { at: 700, state: 'pending', seconds: 12 },
  { at: 900, state: 'unobserved', seconds: 4 },
  { at: 1330, state: 'controlled', seconds: 30 },
];

/** Dónde está la aplicación: la ruta y sus parámetros, fuera de la pantalla. */
function Where(): ReactNode {
  const { pathname, search } = useLocation();
  return <output data-testid="where">{`${pathname}${search}`}</output>;
}

function where(): URL {
  return new URL(screen.getByTestId('where').textContent, API);
}

type Answer = Measured | Response;

interface Scene {
  readonly route?: string;
  readonly permissions?: readonly string[];
  readonly answer?: (zoneId: string | null, day: string) => Answer | Promise<Answer>;
  readonly zones?: readonly string[];
  readonly now?: number;
}

const zoneDay = (zoneId: string, options: DayOptions, node: string | null = NODE) =>
  measuredZone(zoneId, measuredDay(options), { node_id: node });

async function open({
  route = '',
  permissions = COORDINATOR,
  answer,
  zones = [ZONE, OTHER],
  now = NOW,
}: Scene) {
  const f = await fixture([...permissions], {
    timeZone: 'America/Bogota',
    now,
    route: `/metrics${route}`,
    nodes: [{ node_id: NODE, code: 'NODO-1' }],
    zones,
  });
  const asked: URL[] = [];
  server.use(
    http.get(`${API}/accreditation/measured-exposure`, async ({ request }) => {
      const url = new URL(request.url);
      asked.push(url);
      const zoneId = url.searchParams.get('zone_id');
      const day = url.searchParams.get('from') ?? '';
      const given =
        answer === undefined
          ? measured([zoneDay(zoneId ?? ZONE, { seen: SEEN, day })])
          : await answer(zoneId, day);
      return given instanceof Response ? given : HttpResponse.json(given);
    }),
  );
  // La observación abierta se prueba en `review.test.tsx`.
  server.use(http.get(`${API}/loop/findings/:id`, () => apiError('not_found', 404)));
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
  return { ...f, ...view, asked };
}

/** Lo que la prueba necesita: si falta, falla aquí y no más adelante. */
function need<T>(found: T | null | undefined): T {
  if (found == null) throw new Error('Falta un elemento de la pantalla');
  return found;
}

const part = (container: ParentNode, name: string) =>
  container.querySelector<HTMLElement>(`[data-part="${name}"]`);

async function shown(container: ParentNode, name: string): Promise<HTMLElement> {
  return waitFor(() => {
    const found = part(container, name);
    if (found === null) throw new Error(`Falta ${name}`);
    return found;
  }, WAIT);
}

const rows = (container: ParentNode) => [
  ...(part(container, 'observations')?.querySelectorAll<HTMLElement>('li[data-index]') ?? []),
];
const card = (container: ParentNode, id: string) =>
  container.querySelector<HTMLElement>(`[data-card="${id}"]`);
const value = (container: ParentNode, id: string) =>
  card(container, id)?.querySelector('p + p')?.textContent;

/** Las celdas de una hora en la tabla con ese título. */
function hourly(container: ParentNode, caption: string): (hour: string) => readonly string[] {
  const table = need(
    [...container.querySelectorAll('table')].find(
      (each) => each.caption?.textContent === text(caption),
    ),
  );
  return (hour) => {
    const row = [...table.querySelectorAll('tbody tr')].find(
      (each) => each.querySelector('th')?.textContent === hour,
    );
    return [...need(row).querySelectorAll('td')].map((cell) => cell.textContent);
  };
}

const ZONE_DAY = `?z=${ZONE}&d=${MEASURED_DAY}`;

beforeEach(() => {
  // jsdom no maqueta: sin esto, llevar el gráfico a la vista fallaría.
  Element.prototype.scrollIntoView = () => undefined;
});

describe('Métricas · el día de una zona', { timeout: 60_000 }, () => {
  it('pide su zona y su día, dice las cifras del servidor y pasa axe', async () => {
    const view = await open({ route: ZONE_DAY });
    await shown(view.container, 'observations');
    expect(view.asked).toHaveLength(1);
    expect(Object.fromEntries(view.asked[0]?.searchParams ?? [])).toEqual({
      from: MEASURED_DAY,
      to: MEASURED_DAY,
      zone_id: ZONE,
    });
    // La exposición es el tiempo en zona que suma (A-154, E6): 3 + 21 + 12 s, confirmado y por
    // revisar. Lo sin observación, la falsa alarma y el riesgo controlado (30 s, aparte) no suman.
    expect(value(view.container, 'exposure')).toBe(duration(36_000));
    expect(value(view.container, 'ratio')).toBe(percent(36_000 / 86_400_000));
    // m_por_hora_a_mano: «Son … por hora» con el único formateador (A-154, R-EXP-12).
    expect(card(view.container, 'ratio')?.textContent).toContain(
      fill('scr13_day.card.per_hour', { duration: duration((36_000 / 86_400_000) * 3_600_000) }),
    );
    // Lo visto en marcha, aparte y con su nombre: 3 + 21 + 12 + 4 + 30 + 10 s.
    expect(
      card(view.container, 'exposure')?.querySelector('[data-part="seen_running"]')?.textContent,
    ).toBe(seenRunningText(80_000));
    expect(value(view.container, 'observations')).toBe('4');
    expect(value(view.container, 'longest')).toBe(duration(30_000));
    expect(value(view.container, 'minutes')).toBe('100 %');
    const parts = [
      ...(part(view.container, 'in_zone_breakdown')?.querySelectorAll<HTMLElement>('li') ?? []),
    ].map((item) => item.dataset.state);
    expect(parts).toEqual(['confirmed', 'pending', 'controlled']);
    expect(part(view.container, 'usage_notice')?.textContent).toBe(NOTICE);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('lista todas en orden de hora, por franjas; el riesgo controlado va aparte', async () => {
    const view = await open({ route: ZONE_DAY });
    await shown(view.container, 'observations');
    expect(rows(view.container).map((row) => [row.dataset.at, row.dataset.state])).toEqual([
      ['8', 'false_alarm'],
      ['82', 'pending'],
      ['503', 'confirmed'],
      ['700', 'pending'],
    ]);
    expect(view.container.querySelectorAll('[data-part="group"]')).toHaveLength(2);
    expect(part(view.container, 'progress')?.querySelector('b')?.textContent).toBe(
      fill('scr13_day.list.reviewed', { reviewed: 2, registered: 4 }),
    );
    fireEvent.click(need(view.container.querySelector('[data-filter="controlled"]')));
    await waitFor(() => {
      expect(rows(view.container).map((row) => row.dataset.at)).toEqual(['1330']);
    }, WAIT);
    expect(where().searchParams.get('f')).toBe('controlled');
  });

  it('filtra y ordena sin entrar en el historial', async () => {
    const view = await open({ route: ZONE_DAY });
    await shown(view.container, 'observations');
    fireEvent.click(need(view.container.querySelector('[data-filter="pending"]')));
    await waitFor(() => {
      expect(rows(view.container).map((row) => row.dataset.at)).toEqual(['82', '700']);
    }, WAIT);
    fireEvent.click(need(view.container.querySelector('[data-order="longest"]')));
    await waitFor(() => {
      expect(rows(view.container).map((row) => row.dataset.at)).toEqual(['700', '82']);
    }, WAIT);
    expect(where().search).toBe(`?z=${ZONE}&d=${MEASURED_DAY}&f=pending&o=largo`);
    expect(view.asked).toHaveLength(1);
  });

  it('m_fila_sin_destino: cada fila abre su observación, y dice a qué', async () => {
    const view = await open({ route: ZONE_DAY });
    await shown(view.container, 'observations');
    const hrefs = rows(view.container).map((row) => row.querySelector('a')?.getAttribute('href'));
    expect(hrefs).toEqual(
      [0, 1, 2, 3].map((index) => `/metrics${ZONE_DAY}&ver=${findingId(index)}`),
    );
    const action = (index: number) =>
      rows(view.container)[index]?.querySelector('[data-strong]')?.firstChild?.textContent;
    expect([0, 1, 2].map(action)).toEqual([
      text('scr13_day.list.adjust'),
      text('scr13_day.list.review'),
      text('scr13_day.list.see'),
    ]);
  });

  it('la dirección con la observación de la que se vuelve enseña su fila, con el foco', async () => {
    const back = await open({ route: `${ZONE_DAY}&f=pending&obs=${findingId(3)}` });
    await shown(back.container, 'observations');
    const returned = rows(back.container).filter((row) => row.dataset.returned === 'true');
    expect(returned.map((row) => row.dataset.at)).toEqual(['700']);
    expect(document.activeElement).toBe(returned[0]?.querySelector('a'));
    expect(part(back.container, 'framed')).not.toBeNull();
  });

  it('AngeLIA ofrece un botón: la primera por revisar', async () => {
    const view = await open({ route: ZONE_DAY });
    const review = await shown(view.container, 'review');
    expect(review.textContent).toBe(`${counted('scr13_day.review', 2)} ›`);
    fireEvent.click(review);
    await waitFor(() => {
      expect(where().searchParams.get('ver')).toBe(findingId(1));
    }, WAIT);
  });

  it('quien no clasifica no ve «Revisar»; sin findings.read, nada que abrir', async () => {
    const reader = await open({
      route: ZONE_DAY,
      permissions: ['metrics.read', 'findings.read'],
    });
    await shown(reader.container, 'observations');
    expect(part(reader.container, 'review')).toBeNull();
    expect(rows(reader.container)[1]?.querySelector('[data-strong]')?.firstChild?.textContent).toBe(
      text('scr13_day.list.see'),
    );
    reader.unmount();

    const blind = await open({
      route: ZONE_DAY,
      permissions: ['metrics.read'],
      answer: (zoneId) =>
        measured([zoneDay(zoneId ?? ZONE, { seen: SEEN.map((each) => ({ ...each, id: null })) })]),
    });
    await shown(blind.container, 'observations');
    expect(rows(blind.container)).toHaveLength(4);
    expect(part(blind.container, 'observations')?.querySelector('a')).toBeNull();
  });

  it('señalar una fila la enmarca en el gráfico', async () => {
    const view = await open({ route: ZONE_DAY });
    await shown(view.container, 'observations');
    expect(part(view.container, 'framed')).toBeNull();
    const link = need(rows(view.container)[2]?.querySelector('a'));
    fireEvent.focus(link);
    const framed = part(view.container, 'framed');
    // Margen 126, ancho útil 1000 − 126 − 8, menos 8 de holgura.
    expect(Number(framed?.getAttribute('x'))).toBeCloseTo(126 + (503 / 1440) * 866 - 8, 3);
    fireEvent.blur(link);
    expect(part(view.container, 'framed')).toBeNull();
  });

  it('el puntero sobre una marca señala su fila, la explica y la abre', async () => {
    const view = await open({ route: ZONE_DAY });
    const chart = await shown(view.container, 'day_chart');
    const surface = need(part(chart, 'surface'));
    // jsdom: la superficie mide 0 y empieza en 0, así que clientX es la distancia al eje.
    const clientX = (700.5 / 1440) * 866;
    fireEvent.pointerMove(surface, { clientX, clientY: 10 });
    expect(rows(view.container).find((row) => row.dataset.pointed === 'true')?.dataset.at).toBe(
      '700',
    );
    expect(part(chart, 'tip')?.querySelector('b')?.textContent).toBe(
      fill('scr13_day.chart.inside', { time: '11:40', duration: duration(12_000) }),
    );
    fireEvent.pointerLeave(surface);
    expect(part(chart, 'tip')).toBeNull();
    fireEvent.click(surface, { clientX });
    await waitFor(() => {
      expect(where().searchParams.get('ver')).toBe(findingId(3));
    }, WAIT);
  });

  it('cambia de día y de zona por la dirección; nunca pasa de hoy', async () => {
    const view = await open({ route: `?z=${ZONE}` });
    await shown(view.container, 'observations');
    expect(view.asked[0]?.searchParams.get('from')).toBe('2026-03-11');
    expect((part(view.container, 'next_day') as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(need(part(view.container, 'previous_day')));
    await waitFor(() => {
      expect(view.asked.at(-1)?.searchParams.get('from')).toBe(MEASURED_DAY);
    }, WAIT);
    expect(where().searchParams.get('d')).toBe(MEASURED_DAY);
    const zones = within(screen.getByRole('group', { name: text('scr13_day.zone') }));
    fireEvent.click(zones.getByRole('button', { name: SOUTH }));
    await waitFor(() => {
      expect(view.asked.at(-1)?.searchParams.get('zone_id')).toBe(OTHER);
    }, WAIT);
    expect(where().searchParams.get('z')).toBe(OTHER);
  });

  it('un día sin datos dice que no sabe, nunca cero', async () => {
    const view = await open({
      route: ZONE_DAY,
      answer: (zoneId) => measured([zoneDay(zoneId ?? ZONE, { gaps: [[0, 1440]], runningMs: 0 })]),
    });
    const say = await shown(view.container, 'say');
    expect(say.querySelector('span')?.textContent).toBe(
      fill('scr13_day.say.no_data', { place: NORTH, when: 'el martes' }),
    );
    for (const id of ['exposure', 'ratio', 'observations', 'longest'])
      expect(value(view.container, id)).toBe('—');
    const bands = [...view.container.querySelectorAll('[data-part="band"]')].map(
      (band) => band.querySelector('text:last-child')?.textContent,
    );
    expect(bands).toEqual(['—', '—', '—', '—']);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_medianoche_sin_datos: al empezar el día no culpa a la conexión', async () => {
    const view = await open({
      route: `?z=${ZONE}`,
      now: Date.parse('2026-03-11T05:01:00.000Z'),
      answer: (zoneId, day) =>
        measured([zoneDay(zoneId ?? ZONE, { day, elapsed: 0, runningMs: 0 })]),
    });
    const say = await shown(view.container, 'say');
    expect(say.querySelector('span')?.textContent).toBe(
      fill('scr13_day.say.too_soon', { place: NORTH, when: text('scr13_day.when.today') }),
    );
    expect(say.querySelector('small')?.textContent).toBe(text('scr13_day.say.too_soon_hint'));
    expect(value(view.container, 'minutes')).toBe('—');
    expect(card(view.container, 'minutes')?.querySelector('p:last-child')?.textContent).toBe(
      text('scr13_day.card.not_expected'),
    );
  });

  it('m_minutos_siempre_cien: «Minutos con dato» y la tabla por hora dicen lo que faltó', async () => {
    const gap = [[60, 132]] as const;
    const view = await open({
      route: ZONE_DAY,
      answer: (zoneId) => measured([zoneDay(zoneId ?? ZONE, { gaps: gap })]),
    });
    await shown(view.container, 'tables');
    expect(value(view.container, 'minutes')).toBe('95\u00a0%');
    const hour = hourly(view.container, 'scr13_day.tables.hours');
    expect(hour('00:00')).toEqual([
      fill('scr13_day.tables.received_of', { received: 60, expected: 60 }),
      duration(3_600_000),
      duration(0),
    ]);
    // «0 s» diría que se midió y no hubo nadie.
    expect(hour('01:00')).toEqual([
      fill('scr13_day.tables.received_of', { received: 0, expected: 60 }),
      text('scr13_day.no_data'),
      text('scr13_day.no_data'),
    ]);
  });

  it('P2: sin exposición habla solo de los minutos con dato', async () => {
    const view = await open({
      route: ZONE_DAY,
      answer: (zoneId) => measured([zoneDay(zoneId ?? ZONE, {})]),
    });
    const say = await shown(view.container, 'say');
    expect(say.querySelector('span')?.textContent).toBe(
      fill('scr13_day.say.no_exposure', { place: NORTH }),
    );
    expect(say.querySelector('small')?.textContent).toBe(text('scr13_day.say.no_exposure_hint'));
    expect(part(view.container, 'none')?.textContent).toBe(text('scr13_day.list.none'));
  });

  it('una zona sin activar enseña sus momentos, sin nada que clasificar', async () => {
    const view = await open({
      route: ZONE_DAY,
      answer: (zoneId) =>
        measured([
          zoneDay(zoneId ?? ZONE, {
            activeFrom: null,
            seen: [
              { at: 60, state: 'unobserved', seconds: 20 },
              { at: 600, state: 'unobserved', seconds: 5 },
            ],
          }),
        ]),
    });
    const moments = await shown(view.container, 'moments');
    expect(moments.querySelectorAll('li')).toHaveLength(2);
    expect(moments.querySelector('a')).toBeNull();
    expect(moments.textContent).toContain(text('scr13_day.list.moments_inactive'));
    // m_parece_enlace (R-9): el gráfico tampoco lo parece, y tocar un momento dice por qué.
    const surface = part(view.container, 'surface');
    if (surface === null) throw new Error('sin gráfico');
    expect(surface.getAttribute('data-opens')).toBe('false');
    surface.getBoundingClientRect = () => new DOMRect(0, 0, 0, 10);
    const wide = Number.parseFloat(surface.style.width);
    fireEvent.click(surface, { clientX: (60 / 1440) * wide, clientY: 0 });
    expect(view.container.textContent).toContain(text('scr13_day.chart.not_opens'));
    expect(part(view.container, 'say')?.querySelector('small')?.textContent).toBe(
      text('scr13_day.say.never_active'),
    );
    expect(value(view.container, 'observations')).toBe('—');
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('la zona que se activó ese día dice desde cuándo', async () => {
    const view = await open({
      route: ZONE_DAY,
      answer: (zoneId) => measured([zoneDay(zoneId ?? ZONE, { seen: SEEN, activeFrom: 1105 })]),
    });
    const say = await shown(view.container, 'say');
    expect(say.querySelector('small')?.textContent).toBe(
      fill('scr13_day.say.activated', { time: '18:25' }),
    );
  });

  it('una zona unipersonal dice su ventana y no ofrece ordenar por duración', async () => {
    const view = await open({
      route: ZONE_DAY,
      answer: () => {
        const day = measuredDay({ seen: [{ at: 600, state: 'pending', seconds: 30 }] });
        const hidden = {
          ...day,
          bands: [],
          presence: day.presence.map((point) => ({ ...point, observation: null })),
          moments: day.moments.map((each) => ({ ...each, to: each.from + 60, observation: null })),
          observations: day.observations.map((each) => ({ ...each, exposure_ms: null })),
        };
        return measured([
          measuredZone(ZONE, hidden, { single_occupancy: true, aggregation_minutes: 60 }),
        ]);
      },
    });
    await shown(view.container, 'observations');
    expect(view.container.querySelector('[data-order]')).toBeNull();
    expect(view.container.querySelector('[data-note="single"] small')?.textContent).toBe(
      fill('scr13_day.notes.single_hint', { window: duration(3_600_000) }),
    );
    expect(rows(view.container)[0]?.querySelector('a')).not.toBeNull();
  });

  it('cien observaciones caben en su caja y las señales quietas se avisan', async () => {
    const states = ['pending', 'confirmed', 'false_alarm', 'authorized'] as const;
    const signal = (code: string, asserted: number, changes: number) => ({
      signal_code: code,
      asserted_ms: asserted,
      valid_ms: 1_000,
      changes,
      active: changes > 0 ? [{ from: 10, to: 20 }] : [],
    });
    const view = await open({
      route: ZONE_DAY,
      answer: () =>
        measured([
          measuredZone(
            ZONE,
            measuredDay({
              seen: Array.from({ length: 100 }, (_, index) => ({
                at: index * 14,
                state: states[index % 4] ?? 'pending',
                seconds: 1 + (index % 40),
              })),
              signals: [
                signal('GUARDA-1', 500, 2),
                signal('GUARDA-2', 0, 0),
                signal('AUX', 1_000, 0),
              ],
            }),
            {
              signals: [
                { signal_code: 'GUARDA-1', role: 'guard', description_es: 'Tope puesto (DI1)' },
                { signal_code: 'GUARDA-2', role: 'guard', description_es: null },
                { signal_code: 'AUX', role: 'auxiliary', description_es: 'Puerta (DI2)' },
              ],
            },
          ),
        ]),
    });
    await shown(view.container, 'observations');
    expect(rows(view.container)).toHaveLength(100);
    // En el gráfico, solo la señal de resguardo que se movió.
    const guards = [...view.container.querySelectorAll('[data-part="guard"]')];
    expect(guards.map((guard) => guard.querySelector('text')?.textContent)).toEqual([
      'Tope puesto',
    ]);
    const title = (id: string) =>
      view.container.querySelector(`[data-note="${id}"] div`)?.childNodes;
    expect([...(title('signals_off') ?? [])].at(-2)?.textContent).toBe(
      counted('scr13_day.notes.signals', 1, { names: 'GUARDA-2' }),
    );
    expect([...(title('signals_on') ?? [])].at(-2)?.textContent).toBe(
      counted('scr13_day.notes.signals', 1, { names: 'Puerta' }),
    );
  });

  it('m_marcha_a_medias: dice lo que midió en marcha, sin dar lo que falta por parada', async () => {
    const hour = 3_600_000;
    for (const [runningMs, expected] of [
      [24 * hour, text('scr13_day.notes.running_all')],
      [23.5 * hour, fill('scr13_day.notes.running_time', { running: duration(23.5 * hour) })],
    ] as const) {
      const view = await open({
        route: ZONE_DAY,
        answer: () => measured([zoneDay(ZONE, { seen: SEEN, runningMs })]),
      });
      await shown(view.container, 'observations');
      const note = view.container.querySelector('[data-note="running"] div')?.childNodes;
      expect([...(note ?? [])].map((node) => node.textContent)).toContain(expected);
      view.unmount();
    }
  });

  it('m_quieta_por_cambios: 10 h puesta de 23 h con dato se movió, aunque no conste ningún cambio', async () => {
    // Los cambios solo se cuentan entre lecturas válidas seguidas: pasó en un hueco.
    const moved = {
      signal_code: 'GUARDA-1',
      asserted_ms: 36_000_000,
      valid_ms: 82_800_000,
      changes: 0,
      active: [{ from: 0, to: 600 }],
    };
    const view = await open({
      route: ZONE_DAY,
      answer: () =>
        measured([
          measuredZone(ZONE, measuredDay({ seen: SEEN, signals: [moved] }), {
            signals: [{ signal_code: 'GUARDA-1', role: 'guard', description_es: 'Tope puesto' }],
          }),
        ]),
    });
    await shown(view.container, 'observations');
    expect(view.container.querySelectorAll('[data-part="guard"]')).toHaveLength(1);
    expect(view.container.querySelector('[data-note="signals_on"]')).toBeNull();
    expect(view.container.querySelector('[data-note="signals_off"]')).toBeNull();
  });

  it('m_bajadas_encima: varias bajadas se dicen en su línea, debajo de las marcas', async () => {
    const stops = [883, 1051, 1074, 1257].map((at) => ({ at, duration_ms: 60_000 }));
    const guard = {
      signal_code: 'GUARDA-1',
      asserted_ms: 500,
      valid_ms: 1_000,
      changes: 2,
      active: [{ from: 10, to: 20 }],
    };
    const bottoms = async (count: number) => {
      const view = await open({
        route: ZONE_DAY,
        answer: () =>
          measured([
            measuredZone(
              ZONE,
              measuredDay({ seen: SEEN, stops: stops.slice(0, count), signals: [guard] }),
              { signals: [{ signal_code: 'GUARDA-1', role: 'guard', description_es: 'Tope' }] },
            ),
          ]),
      });
      const label = await shown(view.container, 'stops');
      const track = need(part(view.container, 'guard')).querySelector('rect');
      const found = {
        text: label.textContent,
        y: Number(label.getAttribute('y')),
        guard: Number(track?.getAttribute('y')),
      };
      view.unmount();
      return found;
    };
    const once = await bottoms(1);
    const four = await bottoms(4);
    expect(once.text).not.toContain('17:31');
    expect(four.text).toBe(
      `${fill('scr13_day.chart.fell_other', { threshold: '50 m/min', count: 4 })}: 14:43, 17:31, 17:54 y 20:57`,
    );
    // Las marcas acaban 11 px debajo de la línea; el rótulo mide 12.
    expect(four.y - once.y).toBeGreaterThanOrEqual(12);
    expect(four.guard).toBeGreaterThan(four.y);
  });

  it('una respuesta de otro día o de otra zona no se pinta', async () => {
    const other = await open({
      route: ZONE_DAY,
      answer: () => measured([zoneDay(OTHER, { seen: SEEN })]),
    });
    await screen.findByRole('alert', {}, WAIT);
    expect(part(other.container, 'observations')).toBeNull();
    other.unmount();
    const late = await open({
      route: ZONE_DAY,
      // Dice el día pedido, pero trae otro dentro.
      answer: (_zoneId, day) => ({
        ...measured([zoneDay(ZONE, { seen: SEEN, day: '2026-03-09' })]),
        from: day,
        to: day,
      }),
    });
    await screen.findByRole('alert', {}, WAIT);
    expect(part(late.container, 'observations')).toBeNull();
  });

  it('una zona fuera de alcance es «no disponible», y se puede volver a todas', async () => {
    const f = await open({ route: ZONE_DAY });
    f.unmount();
    const g = await fixture([...COORDINATOR], {
      timeZone: 'America/Bogota',
      now: NOW,
      route: `/metrics?z=${PLANT}`,
    });
    server.use(
      http.get(`${API}/accreditation/measured-exposure`, () => apiError('not_found', 404)),
    );
    render(<Page />, { wrapper: g.Wrapper });
    expect(
      await screen.findByRole('heading', { name: text('errors.not_available_in_scope') }, WAIT),
    ).toBeDefined();
    const trail = within(screen.getByRole('navigation', { name: text('scr13_day.trail') }));
    expect(
      trail.getByRole('link', { name: text('scr13_day.all_zones') }).getAttribute('href'),
    ).toBe('/metrics?d=2026-03-11');
  });
});

describe('Métricas · el Resumen de las zonas', { timeout: 60_000 }, () => {
  const both = (_zoneId: string | null, day: string) =>
    measured([
      zoneDay(ZONE, { seen: SEEN.filter((each) => each.state !== 'controlled'), day }),
      zoneDay(OTHER, {
        day,
        seen: [
          { at: 100, state: 'controlled', seconds: 50 },
          { at: 400, state: 'controlled', seconds: 55 },
          { at: 430, state: 'pending', seconds: 40 },
        ],
      }),
    ]);

  it('es la entrada: pide hoy, sin zona, y el porcentaje del nodo se lee «hasta»', async () => {
    const view = await open({ answer: both });
    await shown(view.container, 'node');
    expect(Object.fromEntries(view.asked[0]?.searchParams ?? [])).toEqual({
      from: '2026-03-11',
      to: '2026-03-11',
    });
    // La suma de las zonas (36 + 40 s), rotulada así, y el porcentaje «hasta» (R-EXP-10, D12).
    expect(value(view.container, 'exposure')).toBe(duration(76_000));
    expect(card(view.container, 'exposure')?.textContent).toContain(
      text('common.in_zone.zones_sum'),
    );
    expect(value(view.container, 'ratio')).toBe(
      fill('common.in_zone.up_to', { percent: percent(76_000 / 86_400_000) }),
    );
    expect(view.container.querySelectorAll('[data-part="zone"]')).toHaveLength(2);
    expect(view.container.querySelectorAll('[data-part="zone_row"]')).toHaveLength(2);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('aconseja la zona sin riesgo controlado y lleva a su primera por revisar', async () => {
    const view = await open({ route: `?d=${MEASURED_DAY}`, answer: both });
    const say = await shown(view.container, 'say');
    expect(say.querySelector('small')?.textContent).toBe(
      `${fill('scr13_day.say.start_with_uncontrolled', { zone: NORTH })} ${counted('scr13_day.say.left', 2)}`,
    );
    fireEvent.click(need(part(view.container, 'review')));
    await waitFor(() => {
      expect(where().searchParams.get('ver')).toBe(findingId(1));
    }, WAIT);
  });

  it('cada zona se abre por su botón, y tocar su fila del gráfico también', async () => {
    const view = await open({ route: `?d=${MEASURED_DAY}`, answer: both });
    await shown(view.container, 'node');
    const link = screen.getByRole('link', {
      name: fill('scr13_day.card.see_zone', { zone: SOUTH }),
    });
    expect(link.getAttribute('href')).toBe(`/metrics?z=${OTHER}&d=${MEASURED_DAY}`);
    const surfaces = [...view.container.querySelectorAll('[data-part="surface"]')];
    // Los rótulos de la izquierda (126) no son ningún minuto.
    fireEvent.click(need(surfaces[1]), { clientX: 20 });
    await waitFor(() => {
      expect(where().searchParams.get('z')).toBe(OTHER);
    }, WAIT);
  });

  it('m_zona_vacia_oculta: una zona sin datos se dice, dentro de su nodo o al final', async () => {
    const empty = { gaps: [[0, 1440]] as const, runningMs: 0 };
    const view = await open({
      answer: (_zoneId, day) =>
        measured([zoneDay(ZONE, { seen: SEEN, day }), zoneDay(OTHER, { ...empty, day }, null)]),
    });
    await shown(view.container, 'node');
    expect(view.container.querySelectorAll('[data-part="node"]')).toHaveLength(1);
    const silent = part(view.container, 'silent');
    expect(silent?.querySelector('li span')?.firstChild?.textContent).toBe(SOUTH);
    expect(silent?.querySelector('small')?.textContent).toBe(text('scr13_day.without_node'));
    view.unmount();

    const same = await open({
      answer: (_zoneId, day) =>
        measured([zoneDay(ZONE, { seen: SEEN, day }), zoneDay(OTHER, { ...empty, day })]),
    });
    await shown(same.container, 'node');
    expect(part(same.container, 'silent')).toBeNull();
    const cards = [...same.container.querySelectorAll('[data-part="zone"]')];
    expect(cards[1]?.querySelector(':scope > p:last-child')?.textContent).toBe(
      text('scr13_day.card.zone_no_data'),
    );
    // m_muda_suma: la cifra es de la única que mandó datos, y se dice cuántas no mandaron.
    expect(card(same.container, 'exposure')?.getAttribute('aria-label')).toBe(
      text('common.in_zone.title'),
    );
    expect(value(same.container, 'ratio')).toBe(percent(36_000 / 86_400_000));
    expect(value(same.container, 'minutes')).toBe('100\u00a0%');
    expect(
      card(same.container, 'minutes')?.querySelector('[data-part="silent_zones"]')?.textContent,
    ).toBe(counted('scr13_day.card.silent', 1));
    const hour = hourly(same.container, 'scr13_day.tables.zones');
    expect(hour('03:00')).toEqual([duration(0), text('scr13_day.no_data')]);
  });

  it('m_sin_nodo_junto: las zonas sin nodo no tienen porcentaje conjunto', async () => {
    const view = await open({
      answer: (_zoneId, day) =>
        measured([
          zoneDay(ZONE, { seen: SEEN, day }, null),
          zoneDay(OTHER, { seen: SEEN, day }, null),
        ]),
    });
    await shown(view.container, 'node');
    expect(value(view.container, 'ratio')).toBe('—');
    expect(card(view.container, 'ratio')?.querySelector('p:last-child')?.textContent).toBe(
      text('scr13_day.card.no_joint'),
    );
    expect(value(view.container, 'exposure')).toBe(duration(72_000));
    expect(part(view.container, 'say')?.querySelector('b')?.textContent).toBe(duration(72_000));
    // Sin porcentaje conjunto, la frase no da ninguno.
    expect(part(view.container, 'say')?.textContent).not.toContain('%');
  });

  it('m_clave_repetida: dos plantas con zonas sin nodo son dos grupos', async () => {
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const view = await open({
      answer: (_zoneId, day) =>
        measured([
          zoneDay(ZONE, { seen: SEEN, day }, null),
          { ...zoneDay(OTHER, { seen: SEEN, day }, null), plant_id: ZONE },
        ]),
    });
    await shown(view.container, 'node');
    expect(view.container.querySelectorAll('[data-part="node"]')).toHaveLength(2);
    expect(errors).not.toHaveBeenCalled();
    errors.mockRestore();
  });

  it('con varios nodos, cada uno lleva su título y sus cifras', async () => {
    const view = await open({
      answer: (_zoneId, day) =>
        measured([zoneDay(ZONE, { seen: SEEN, day }), zoneDay(OTHER, { seen: SEEN, day }, null)]),
    });
    await shown(view.container, 'node');
    const nodes = [...view.container.querySelectorAll('[data-part="node"]')];
    expect(nodes).toHaveLength(2);
    expect(nodes.map((node) => node.querySelector('h2')?.textContent)).toEqual([
      fill('scr13_day.node', { node: 'NODO-1' }),
      text('scr13_day.no_node'),
    ]);
    // Una sola zona: su porcentaje es exacto, no «hasta».
    expect(value(need(nodes[0]), 'ratio')).toBe(percent(36_000 / 86_400_000));
    expect(await axe(view.container)).toHaveNoViolations();
  });
});

describe('Métricas · elegir la zona cuando hay muchas', { timeout: 60_000 }, () => {
  const ZONES = [1, 2, 3, 4, 5].map(
    (index) => `0190a1b2-5555-7000-8000-00000000000${String(index)}`,
  );
  const id = (index: number) => ZONES[index - 1] ?? '';
  const name = (index: number) => `Zona sintética ${String(index)}`;
  const empty = { gaps: [[0, 1440]] as const, runningMs: 0 };
  /** Las zonas `heard` con datos; las demás, mudas y en otros nodos. */
  const plant =
    (...heard: readonly number[]) =>
    (zoneId: string | null, day: string) =>
      measured(
        ZONES.filter((each) => zoneId === null || each === zoneId).map((each) =>
          heard.includes(ZONES.indexOf(each) + 1)
            ? zoneDay(each, { seen: SEEN, day })
            : zoneDay(each, { ...empty, day }, null),
        ),
      );
  const picker = () => screen.queryByRole('combobox', { name: text('scr13_day.zone') });
  const buttons = () => {
    const group = screen.queryByRole('group', { name: text('scr13_day.zone') });
    return group === null
      ? null
      : within(group)
          .getAllByRole('button')
          .map((button) => [button.textContent, button.getAttribute('aria-pressed')]);
  };
  const others = (count: number) =>
    screen.queryByRole('combobox', { name: fill('scr13_day.other_zones', { count }) });

  it('m_mudas_con_boton: las que tienen datos van en botones y las demás, en su lista', async () => {
    const view = await open({ zones: ZONES, answer: plant(1, 3) });
    await shown(view.container, 'node');
    expect(buttons()).toEqual([
      [text('scr13_day.all_zones'), 'true'],
      [name(1), 'false'],
      [name(3), 'false'],
    ]);
    expect(picker()).toBeNull();
    const list = need(others(3));
    expect(
      within(list)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual([fill('scr13_day.other_zones', { count: 3 }), name(2), name(4), name(5)]);
    expect(view.asked).toHaveLength(1);
    expect(await axe(view.container)).toHaveNoViolations();

    fireEvent.change(list, { target: { value: id(4) } });
    await waitFor(() => {
      expect(where().searchParams.get('z')).toBe(id(4));
    }, WAIT);
    expect(buttons()).toEqual([
      [text('scr13_day.all_zones'), 'false'],
      [name(1), 'false'],
      [name(3), 'false'],
      [name(4), 'true'],
    ]);
    expect(others(2)).not.toBeNull();
  });

  it('m_elegida_sin_boton: la zona muda que viene en la dirección tiene su botón marcado', async () => {
    const view = await open({
      zones: ZONES,
      route: `?z=${id(2)}&d=${MEASURED_DAY}`,
      answer: plant(1, 3),
    });
    await waitFor(() => {
      expect(buttons()).toEqual([
        [text('scr13_day.all_zones'), 'false'],
        [name(1), 'false'],
        [name(2), 'true'],
        [name(3), 'false'],
      ]);
    }, WAIT);
    expect(others(2)).not.toBeNull();
    // La del día de la zona y la del Resumen, que queda lista para «Todas las zonas».
    expect(view.asked.map((url) => url.searchParams.get('zone_id')).sort()).toEqual([id(2), null]);
    fireEvent.click(screen.getByRole('button', { name: text('scr13_day.all_zones') }));
    await shown(view.container, 'node');
    expect(view.asked).toHaveLength(2);
  });

  it('m_fallo_sin_lista: si el Resumen falla, el desplegable de siempre con todas', async () => {
    const view = await open({
      zones: ZONES,
      route: `?z=${id(1)}&d=${MEASURED_DAY}`,
      answer: (zoneId, day) =>
        zoneId === null ? apiError('period_too_long', 400) : plant(1, 3)(zoneId, day),
    });
    await shown(view.container, 'observations');
    await waitFor(() => {
      expect(view.asked.some((url) => url.searchParams.get('zone_id') === null)).toBe(true);
    }, WAIT);
    expect(within(need(picker())).getAllByRole('option')).toHaveLength(6);
    expect((picker() as HTMLSelectElement).value).toBe(id(1));
    expect(buttons()).toBeNull();
  });

  it('con más de cuatro con datos, o con ninguna, también el desplegable', async () => {
    const all = await open({ zones: ZONES, answer: plant(1, 2, 3, 4, 5) });
    await shown(all.container, 'node');
    expect(picker()).not.toBeNull();
    expect(buttons()).toBeNull();
    all.unmount();
    const none = await open({ zones: ZONES, answer: plant() });
    await shown(none.container, 'silent');
    expect(picker()).not.toBeNull();
  });

  it('m_parpadeo: al cambiar de día conserva los botones mientras carga', async () => {
    let release: () => void = () => undefined;
    const late = new Promise<void>((resolve) => {
      release = resolve;
    });
    const view = await open({
      zones: ZONES,
      route: `?d=${MEASURED_DAY}`,
      answer: async (zoneId, day) => {
        if (day === MEASURED_DAY) return plant(1, 3)(zoneId, day);
        await late;
        return plant(1, 2)(zoneId, day);
      },
    });
    await shown(view.container, 'node');
    fireEvent.click(need(part(view.container, 'previous_day')));
    await waitFor(() => {
      expect(view.asked).toHaveLength(2);
    }, WAIT);
    expect(
      buttons()
        ?.map(([label]) => label)
        .slice(1),
    ).toEqual([name(1), name(3)]);
    expect(picker()).toBeNull();
    release();
    await waitFor(() => {
      expect(
        buttons()
          ?.map(([label]) => label)
          .slice(1),
      ).toEqual([name(1), name(2)]);
    }, WAIT);
  });
});

describe('Métricas · el minuto a minuto y los indicadores', { timeout: 60_000 }, () => {
  it('m_minutos_sin_abrir: «Señales minuto a minuto» no pide nada hasta abrirlo', async () => {
    const view = await open({ route: ZONE_DAY });
    const asked: URL[] = [];
    server.use(
      http.get(`${API}/zones/:zone_id/minutes`, ({ request }) => {
        asked.push(new URL(request.url));
        return apiError('period_too_long', 400);
      }),
    );
    await shown(view.container, 'observations');
    const minutes = need(part(view.container, 'minutes')) as HTMLDetailsElement;
    expect(minutes.open).toBe(false);
    expect(minutes.previousElementSibling?.getAttribute('data-part')).toBe('notes');
    expect(asked).toEqual([]);
    minutes.open = true;
    fireEvent(minutes, new Event('toggle'));
    await waitFor(() => {
      expect(asked).toHaveLength(1);
    }, WAIT);
    // La zona y el día de la dirección, sin formulario.
    expect(asked[0]?.pathname).toBe(`/zones/${ZONE}/minutes`);
    expect(asked[0]?.searchParams.get('from')).toBe('2026-03-10T05:00:00.000Z');
    expect(asked[0]?.searchParams.get('to')).toBe('2026-03-11T05:00:00.000Z');
    expect(minutes.querySelector('form')).toBeNull();
  });

  it('en Mes, las franjas sustituyen a los indicadores por turno; sin metrics.read, no', async () => {
    const view = await open({ route: `?z=${ZONE}&v=mes` });
    await shown(view.container, 'period_bands');
    expect(
      screen.queryByRole('heading', { name: text('scr13_process.indicators.title') }),
    ).toBeNull();
    view.unmount();
    await open({ permissions: ['exposure.read'] });
    await screen.findByRole('button', { name: text('scr13.consult') }, WAIT);
    expect(document.querySelector('[data-part="period"]')).toBeNull();
  });
});

describe('Métricas · «Mes» conserva las vistas mensuales', { timeout: 60_000 }, () => {
  it('se llega con la pestaña, con la zona ya elegida, y se vuelve al día', async () => {
    const view = await open({ route: ZONE_DAY });
    await shown(view.container, 'observations');
    const period = within(screen.getByRole('group', { name: text('scr13_day.period') }));
    fireEvent.click(period.getByRole('button', { name: text('scr13_day.view_month') }));
    expect(
      await screen.findByRole('heading', { name: text('scr13.title'), level: 1 }, WAIT),
    ).toBeDefined();
    const zone = await waitFor(
      () => need(view.container.querySelector<HTMLSelectElement>('select[name="zone"]')),
      WAIT,
    );
    expect(zone.value).toBe(ZONE);
    fireEvent.click(screen.getByRole('button', { name: text('scr13_day.view_day') }));
    await shown(view.container, 'observations');
    expect(where().search).toBe(ZONE_DAY);
  });

  it('quien solo tiene exposure.read entra por Mes, sin pedir el día', async () => {
    const view = await open({ permissions: ['exposure.read'] });
    await screen.findByRole('button', { name: text('scr13.consult') }, WAIT);
    expect(screen.queryByRole('group', { name: text('scr13_day.period') })).toBeNull();
    expect(view.asked).toEqual([]);
  });
});

/**
 * A-154, E6: la consola lee el tiempo en zona de la serie. El caso de prueba sintético: un
 * confirmado de 38 200 ms en zona, del que la cámara vio 26 900 ms con la máquina en marcha.
 */
describe('Métricas · la exposición es el tiempo en zona (A-154, E6)', { timeout: 60_000 }, () => {
  const CASE: readonly Seen[] = [{ at: 973, state: 'confirmed', seconds: 26.9, inZoneMs: 38_200 }];
  const caseDay = (zoneId: string | null, day: string, options: DayOptions = {}) =>
    measured([zoneDay(zoneId ?? ZONE, { seen: CASE, day, ...options })]);

  it('m_lista_con_visto · m_tarjeta_con_visto · m_grafico_con_visto: 38,2 s en tarjeta, gráfico, lista y tabla; lo visto en marcha (26,9 s) solo aparte', async () => {
    const view = await open({ route: ZONE_DAY, answer: caseDay });
    await shown(view.container, 'observations');
    const said = duration(38_200);
    const seen = duration(26_900);
    // Tarjeta.
    expect(value(view.container, 'exposure')).toBe(said);
    expect(
      card(view.container, 'exposure')?.querySelector('[data-part="seen_running"]')?.textContent,
    ).toBe(seenRunningText(26_900));
    // Gráfico: la franja de las 14:00 y la hora 16 de la exposición.
    const bands = [...view.container.querySelectorAll('[data-part="band_value"]')].map(
      (each) => each.textContent,
    );
    expect(bands).toEqual(['0\u00a0s', '0\u00a0s', said, '0\u00a0s']);
    const sixteen = need(
      view.container.querySelector<HTMLElement>('[data-part="in_zone_hour"][data-hour="16"]'),
    );
    expect(sixteen.dataset.counted).toBe('38200');
    expect(sixteen.textContent).toBe(said);
    expect(hourly(view.container, 'scr13_day.in_zone.hours_table')('16:00')).toEqual([
      said,
      '',
      '',
    ]);
    // Lista.
    expect(
      rows(view.container)[0]?.querySelector('[data-part="observation_in_zone"]')?.textContent,
    ).toBe(said);
    // La frase de AngeLIA dice la exposición, no lo visto en marcha.
    expect(part(view.container, 'say')?.querySelector('b')?.textContent).toBe(said);
    // m_porcentaje_sobre_marcha: el porcentaje es sobre lo observable (D8).
    expect(value(view.container, 'ratio')).toBe(percent(38_200 / 86_400_000));
    // Lo visto en marcha nunca sale como cifra principal ni con el nombre de la exposición.
    for (const id of ['exposure', 'ratio', 'longest'])
      expect(value(view.container, id), id).not.toBe(seen);
    expect(value(view.container, 'longest')).toBe(said);
  });

  it('el puntero sobre el caso dice su tiempo en zona y, debajo, lo visto en marcha', async () => {
    const view = await open({
      route: ZONE_DAY,
      permissions: ['metrics.read', 'exposure.read'],
      answer: caseDay,
    });
    const chart = await shown(view.container, 'day_chart');
    const surface = need(part(chart, 'surface'));
    fireEvent.pointerMove(surface, { clientX: (973.5 / 1440) * 866, clientY: 10 });
    expect(part(chart, 'tip')?.querySelector('b')?.textContent).toBe(
      fill('scr13_day.chart.inside', { time: '16:13', duration: duration(38_200) }),
    );
    expect(part(chart, 'tip')?.textContent).toContain(seenRunningText(26_900));
  });

  it('coherencia: las horas y las franjas del día suman la tarjeta del día', async () => {
    const several: readonly Seen[] = [
      { at: 30, state: 'confirmed', seconds: 5, inZoneMs: 7_300 },
      { at: 400, state: 'pending', seconds: 8, inZoneMs: 11_900 },
      { at: 973, state: 'confirmed', seconds: 26.9, inZoneMs: 38_200 },
      { at: 1000, state: 'controlled', seconds: 9, inZoneMs: 15_000 },
      { at: 1390, state: 'pending', seconds: 2, inZoneMs: 4_100 },
    ];
    const view = await open({
      route: ZONE_DAY,
      answer: (zoneId, day) => measured([zoneDay(zoneId ?? ZONE, { seen: several, day })]),
    });
    await shown(view.container, 'in_zone_hours');
    const total = 7_300 + 11_900 + 38_200 + 4_100;
    expect(value(view.container, 'exposure')).toBe(duration(total));
    const hours = [...view.container.querySelectorAll<HTMLElement>('[data-part="in_zone_hour"]')];
    expect(hours.reduce((sum, each) => sum + Number(each.dataset.counted), 0)).toBe(total);
    // Las franjas, leídas de vuelta de su rótulo: el formateador único redondea al mostrar.
    const back = (said: string) => Number(said.replace(/\u00a0s$/, '').replace(',', '.')) * 1000;
    const bands = [...view.container.querySelectorAll('[data-part="band_value"]')].map((each) =>
      back(each.textContent),
    );
    expect(bands.reduce((sum, each) => sum + each, 0)).toBeCloseTo(total, -2);
    // m_controlado_suma: el riesgo controlado va aparte, con su marca, y no está en la cifra.
    const controlled = need(
      part(view.container, 'in_zone_breakdown')?.querySelector('[data-state="controlled"]'),
    );
    expect(controlled.textContent).toContain(
      fill('scr13_day.excluded', { state: label('minute_state', 'controlled') }),
    );
    expect(controlled.textContent).toContain(duration(15_000));
    expect(
      [...(part(view.container, 'in_zone_segments')?.children ?? [])].map(
        (each) => (each as HTMLElement).dataset.state,
      ),
    ).toEqual(['confirmed', 'pending']);
  });

  it('m_no_calculable_cero: sin señal dura dice «No calculable» en todas partes, nunca 0', async () => {
    const none: DayOptions['inZone'] = {
      status: 'not_computable',
      confirmed_ms: null,
      pending_ms: null,
      controlled_ms: null,
      counted_ms: null,
      observable_ms: null,
      ratio: null,
      hours: [],
      bands: [],
    };
    const view = await open({
      route: ZONE_DAY,
      answer: (zoneId, day) => caseDay(zoneId, day, { inZone: none }),
    });
    await shown(view.container, 'in_zone_hours');
    const shownValue = value(view.container, 'exposure');
    expect(shownValue).toBe(label('in_zone_status', 'not_computable'));
    expect(
      card(view.container, 'exposure')?.querySelector('[data-part="in_zone_breakdown"]'),
    ).toBeNull();
    expect(value(view.container, 'ratio')).toBe('—');
    expect(
      view.container.querySelector<HTMLElement>(
        '[data-part="in_zone_hours"] [data-part="in_zone_missing"]',
      )?.dataset.status,
    ).toBe('not_computable');
    expect(view.container.querySelector('[data-part="in_zone_hour"]')).toBeNull();
    const bands = [...view.container.querySelectorAll('[data-part="band_value"]')].map(
      (each) => each.textContent,
    );
    expect(new Set(bands)).toEqual(new Set([label('in_zone_status', 'not_computable')]));
    expect(part(view.container, 'say')?.querySelector('p > span')?.textContent).toBe(
      fill('scr13_day.say.in_zone_not_computable', { place: NORTH }),
    );
    // La observación conserva su tiempo en zona, con la nota de que no suma.
    expect(
      rows(view.container)[0]?.querySelector('[data-part="observation_in_zone"]')?.textContent,
    ).toContain(duration(38_200));
  });

  it('m_marcas_contradictorias: un día en curso dice «en curso, hasta ahora» y no «parcial»', async () => {
    const view = await open({
      route: ZONE_DAY,
      answer: (zoneId, day) =>
        caseDay(zoneId, day, { inZone: { status: 'partial', in_progress: true } }),
    });
    await shown(view.container, 'observations');
    const marks = [
      ...(card(view.container, 'exposure')?.querySelectorAll('[data-part="in_zone_mark"]') ?? []),
    ].map((each) => each.textContent);
    expect(marks).toEqual([text('common.in_zone.in_progress')]);
  });

  it('m_unipersonal_con_cifra: en una zona unipersonal solo hay sumas por ventana, ninguna cifra por observación', async () => {
    const view = await open({
      route: ZONE_DAY,
      answer: (zoneId, day) =>
        measured([
          measuredZone(zoneId ?? ZONE, measuredDay({ seen: CASE, day, single: true, window: 60 }), {
            node_id: NODE,
            single_occupancy: true,
            aggregation_minutes: 60,
          }),
        ]),
    });
    await shown(view.container, 'observations');
    // La suma de la ventana de las 16:00 sí; la de la observación, no.
    const windows = [...view.container.querySelectorAll('[data-part="in_zone_window"]')];
    expect(
      windows.map((each) => each.querySelector('[data-part="in_zone_window_value"]')?.textContent),
    ).toEqual([duration(38_200)]);
    expect(windows[0]?.querySelector('b')?.textContent).toBe('16:00–17:00');
    expect(
      rows(view.container)[0]?.querySelector('[data-part="observation_in_zone"]')?.textContent,
    ).toBe('');
    expect(value(view.container, 'longest')).toBe('—');
    expect(value(view.container, 'ratio')).toBe('—');
    expect(view.container.querySelector('[data-part="in_zone_hour"]')).toBeNull();
  });

  it('m_ensayo_suma: lo del ensayo sale con su cifra y la marca, y no suma ni al total ni al porcentaje', async () => {
    const view = await open({
      route: ZONE_DAY,
      answer: (zoneId, day) =>
        caseDay(zoneId, day, {
          inZone: {
            confirmed_ms: 0,
            counted_ms: 0,
            ratio: 0,
            trial_ms: 38_200,
            hours: [],
            bands: [],
          },
        }),
    });
    await shown(view.container, 'observations');
    expect(value(view.container, 'exposure')).toBe(duration(0));
    expect(part(view.container, 'in_zone_trial')?.textContent).toContain(
      fill('common.in_zone.trial', { duration: duration(38_200) }),
    );
    expect(
      part(view.container, 'in_zone_trial')?.querySelector('[data-part="trial"]')?.textContent,
    ).toBe(text('common.trial'));
    expect(value(view.container, 'ratio')).toBe(percent(0));
  });

  it('m_suma_de_zonas: el total del nodo es la suma de sus zonas, rotulada así, y el porcentaje «hasta»', async () => {
    const view = await open({
      answer: (_zoneId, day) =>
        measured([
          zoneDay(ZONE, { seen: CASE, day }),
          zoneDay(OTHER, {
            seen: [{ at: 100, state: 'pending', seconds: 4, inZoneMs: 6_000 }],
            day,
          }),
        ]),
    });
    await shown(view.container, 'node');
    expect(value(view.container, 'exposure')).toBe(duration(44_200));
    expect(
      [
        ...(card(view.container, 'exposure')?.querySelectorAll('[data-part="in_zone_mark"]') ?? []),
      ].map((each) => each.textContent),
    ).toEqual([text('common.in_zone.zones_sum')]);
    expect(value(view.container, 'ratio')).toBe(
      fill('common.in_zone.up_to', { percent: percent(44_200 / 86_400_000) }),
    );
    expect(
      card(view.container, 'ratio')?.querySelector('[data-part="ratio_hint"]')?.textContent,
    ).toContain(text('common.in_zone.ratio_up_to_hint'));
    // Cada zona, con su propia exposición.
    expect(
      [...view.container.querySelectorAll('[data-part="zone_in_zone"]')].map(
        (each) => each.textContent,
      ),
    ).toEqual([duration(38_200), duration(6_000)]);
  });
});
