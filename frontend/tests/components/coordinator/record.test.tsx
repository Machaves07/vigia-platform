/**
 * «Historial» del coordinador SST (A-141): lo terminado, con los números del servidor, las de riesgo
 * controlado por día (son cientos) y la vuelta a la misma fila.
 */
import { act, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { readListPlace } from '@/pages/scr08/observations/location';
import { text } from '@/texts';
import { duration } from '@/texts/duration';
import { label } from '@/texts/labels';

import { findingId } from '../../support/measured';
import { OTHER, PLANT, WAIT, ZONE } from '../scr13/support';
import { closedRow, lists } from './lists_support';

/** Lo visto en marcha de un día, con su nombre (A-154): nunca una cifra suelta. */
const seen = (ms: number) =>
  text('scr08_lists.seen_running_value').replace('{duration}', duration(ms));
/** El riesgo controlado del día según la serie, aparte y sin sumar (A-154, E6; D3). */
const controlled = (ms: number) =>
  text('scr08_lists.controlled.in_zone').replace('{duration}', duration(ms));
const fill = (key: string, values: { readonly duration: string }) =>
  text(key).replace('{duration}', values.duration);

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});

const CONTROLLED = {
  lifecycle_state: 'controlled_risk',
  classification_outcome: 'controlled_risk',
  reason_category: 'controlled_risk',
  has_action: false,
  closed_at: null,
  action: null,
} as const;
const SUMMARY = {
  zones: [
    { zone_id: ZONE, closed: 60, discarded: 1, controlled_risk: 70, trial: 0 },
    { zone_id: OTHER, closed: 2, discarded: 3, controlled_risk: 1, trial: 0 },
  ],
  controlled_days: [
    // El riesgo controlado del día según la serie (A-154, E5): distinto de lo visto en marcha.
    {
      day: '2026-03-10',
      plant_id: PLANT,
      zone_id: ZONE,
      count: 70,
      exposure_ms: 95_000,
      controlled_ms: 96_000,
    },
    {
      day: '2026-03-10',
      plant_id: PLANT,
      zone_id: OTHER,
      count: 1,
      exposure_ms: null,
      controlled_ms: null,
    },
    {
      day: '2026-03-09',
      plant_id: PLANT,
      zone_id: ZONE,
      count: 3,
      exposure_ms: 4_000,
      controlled_ms: 5_000,
    },
  ],
};
const dayOf = (day: string) => ({
  day,
  plant_id: PLANT,
  zone_id: ZONE,
  count: 1,
  exposure_ms: null,
});
const minute = (index: number) =>
  `${String(8 + Math.floor(index / 60)).padStart(2, '0')}:${String(index % 60).padStart(2, '0')}`;
type View = Awaited<ReturnType<typeof lists>>;
const press = (view: View, selector: string) => {
  act(() => {
    view.press(selector);
  });
};

describe('«Historial»', { timeout: 40_000 }, () => {
  it('m_numeros_de_la_pagina: los números son los del servidor, y la zona los reparte', async () => {
    const view = await lists({
      route: '/history',
      summary: SUMMARY,
      closed: [
        closedRow(1, '2026-03-09T08:20'),
        closedRow(2, '2026-03-07T22:30', { zone_id: OTHER, exposure_ms: null }),
      ],
    });
    await waitFor(() => {
      expect(view.rows()).toEqual([1, 2].map(findingId));
    }, WAIT);
    expect(view.tabs()).toEqual([
      ['closed', 62],
      ['excluded', 4],
      ['controlled', 71],
    ]);
    const first = view.one(`[data-row="${findingId(1)}"]`)?.textContent;
    expect(first).toContain('Firmada el martes 10 de marzo');
    expect(first).toContain(
      `Poner un resguardo fijo en el acceso · ${label('role', 'plant_manager')}`,
    );
    expect(view.one('[data-rows="2026-03-07"] h2')?.textContent).toContain('Sábado 7 de marzo');
    expect(await axe(view.container)).toHaveNoViolations();
    press(view, `[data-zone="${OTHER}"]`);
    await waitFor(() => {
      expect(view.rows()).toEqual([findingId(2)]);
    }, WAIT);
    expect(view.tabs()).toEqual([
      ['closed', 2],
      ['excluded', 3],
      ['controlled', 1],
    ]);
  });

  it('m_historial_de_otro_mes: desde la reunión llega a las de ese mes, y se puede quitar', async () => {
    const view = await lists({
      route: '/history?t=closed&m=2026-03',
      summary: SUMMARY,
      closed: [closedRow(1, '2026-03-09T08:20')],
    });
    await waitFor(() => {
      expect(view.rows()).toEqual([findingId(1)]);
    }, WAIT);
    expect(view.asked.closed.map((each) => each.get('closed_in'))).toEqual(['2026-03']);
    expect(view.one('[data-part="month"]')?.textContent).toContain(
      'Solo las que se cerraron en marzo de 2026.',
    );
    press(view, '[data-part="month"] button');
    await waitFor(() => {
      expect(view.asked.closed.at(-1)?.get('closed_in')).toBeNull();
    }, WAIT);
    expect(view.one('[data-part="month"]')).toBeNull();
    // Un mes que no tiene su forma se ignora.
    expect(readListPlace(new URLSearchParams('m=2026-13'), ['closed']).month).toBeNull();
  });

  it('las que no fueron un problema dicen qué fueron y por qué', async () => {
    const view = await lists({
      route: '/history?t=excluded',
      summary: SUMMARY,
      closed: [
        closedRow(1, '2026-03-09T08:20', {
          lifecycle_state: 'discarded',
          classification_outcome: 'false_positive',
          reason_category: 'reflection_or_glare',
          closed_at: null,
          action: null,
        }),
      ],
    });
    await waitFor(() => {
      expect(view.rows()).toHaveLength(1);
    }, WAIT);
    expect(view.one('[data-part="note"]')?.textContent).toMatch(/^Falsa alarma · \S/);
  });

  it('m_vuelve_al_principio: «Ver más» va en la dirección, y al volver sigue la misma fila', async () => {
    const view = await lists({
      route: '/history',
      summary: SUMMARY,
      closed: Array.from({ length: 60 }, (_, index) =>
        closedRow(index, `2026-03-09T${minute(index)}`),
      ),
    });
    await waitFor(() => {
      expect(view.rows()).toHaveLength(50);
    }, WAIT);
    press(view, '[data-part="more"]');
    // Nada salta: la lista no se vacía mientras llega lo demás.
    expect(view.rows()).toHaveLength(50);
    await waitFor(() => {
      expect(view.rows()).toHaveLength(60);
    }, WAIT);
    expect(view.where()).toBe('/history?p=2');
    press(view, `[data-row="${findingId(55)}"] a`);
    expect(view.where()).toBe(`/metrics?z=${ZONE}&d=2026-03-09&ver=${findingId(55)}`);
    expect(view.state()).toEqual({ origin: { from: 'history', view: 't=closed&p=2' } });
    press(view, '[data-testid="back"]');
    await waitFor(() => {
      expect(document.activeElement).toBe(view.one(`[data-row="${findingId(55)}"] a`));
    }, WAIT);
  });

  it('m_cientos_de_golpe: las de riesgo controlado, por día; las de un día, al abrirlo', async () => {
    const view = await lists({
      route: '/history?t=controlled',
      summary: { ...SUMMARY, next_before: '2026-03-01' },
      closed: [
        ...Array.from({ length: 70 }, (_, index) =>
          closedRow(index, `2026-03-10T${minute(index)}`, CONTROLLED),
        ).reverse(),
        closedRow(90, '2026-03-11T00:10', CONTROLLED),
        closedRow(91, '2026-03-10T09:00', { ...CONTROLLED, zone_id: OTHER }),
      ],
    });
    await view.loaded();
    expect(view.asked.closed).toHaveLength(0);
    const days = () => view.all('[data-part="controlled_day"]');
    expect(days().map((day) => day.querySelector('h2')?.textContent)).toEqual([
      `Martes 10 de marzo · Zona sintética 1 70 observaciones · ${controlled(96_000)} · ${seen(95_000)} Ver`,
      'Martes 10 de marzo · Zona sintética 2 1 observación Ver',
      `Lunes 9 de marzo · Zona sintética 1 3 observaciones · ${controlled(5_000)} · ${seen(4_000)} Ver`,
    ]);
    const toggle = `[data-day="2026-03-10"][data-zone="${ZONE}"] button`;
    expect(view.one(toggle)?.getAttribute('aria-expanded')).toBe('false');
    press(view, toggle);
    await waitFor(() => {
      expect(view.rows()).toHaveLength(70);
    }, WAIT);
    // Solo las de ese día de la planta y esa zona, de la primera a la última.
    const [asked] = view.asked.closed;
    expect(asked?.get('from')).toBe('2026-03-10T05:00:00.000Z');
    expect(asked?.get('to')).toBe('2026-03-11T05:00:00.000Z');
    expect(asked?.getAll('zone_id')).toEqual([ZONE]);
    expect(view.rows()[0]).toBe(findingId(0));
    // m_fila_controlada_muda: cada una dice qué es su cifra: su tiempo en zona (A-154, E6).
    expect(view.one(`[data-row="${findingId(0)}"] span`)?.textContent).toBe(
      fill('scr08_lists.in_zone_value', { duration: duration(14_000) }),
    );
    expect(view.where()).toBe(`/history?t=controlled&d=2026-03-10&dz=${ZONE}`);
    expect(await axe(view.container)).toHaveNoViolations();
    press(view, `[data-row="${findingId(12)}"]`);
    expect(view.state()).toEqual({
      origin: { from: 'history', view: `t=controlled&d=2026-03-10&dz=${ZONE}` },
    });
    press(view, '[data-testid="back"]');
    await waitFor(() => {
      expect(document.activeElement).toBe(view.one(`[data-row="${findingId(12)}"]`));
    }, WAIT);
  });

  it('m_repite_los_dias: cada «anteriores» pide solo los nuevos, sin perder los de antes', async () => {
    const view = await lists({
      route: '/history?t=controlled',
      summary: { ...SUMMARY, next_before: '2026-03-09' },
      earlier: (before) =>
        before === '2026-03-09'
          ? { controlled_days: [dayOf('2026-03-02')], next_before: '2026-03-02' }
          : { controlled_days: [dayOf('2026-02-20')] },
    });
    await view.loaded();
    const days = () => view.all('[data-part="controlled_day"]').map((day) => day.dataset.day);
    const first = ['2026-03-10', '2026-03-10', '2026-03-09'];
    press(view, '[data-part="earlier"]');
    expect(days()).toEqual(first);
    await waitFor(() => {
      expect(days()).toEqual([...first, '2026-03-02']);
    }, WAIT);
    press(view, '[data-part="earlier"]');
    expect(days()).toHaveLength(4);
    await waitFor(() => {
      expect(days()).toEqual([...first, '2026-03-02', '2026-02-20']);
    }, WAIT);
    expect(view.asked.before).toEqual([null, '2026-03-09', '2026-03-02']);
    expect(view.one('[data-part="earlier"]')).toBeNull();
    expect(view.where()).toBe('/history?t=controlled&p=3');
    // Los números siguen siendo los de la primera.
    expect(view.tabs()[2]).toEqual(['controlled', 71]);
    // Los días son de la otra zona: con una elegida, se dice.
    press(view, `[data-zone="${OTHER}"]`);
    press(view, '[data-part="earlier"]');
    await waitFor(() => {
      expect(days()).toEqual(['2026-03-10']);
      expect(view.container.textContent).toContain(text('scr08_lists.none.days'));
    }, WAIT);
  });

  it('m_tope_callado: la lista llega hasta su tope, lo dice y enlaza el buscador', async () => {
    const place = (p: string) => readListPlace(new URLSearchParams({ p }), ['closed']).pages;
    expect(['1', '20', '21', '100', '9'.repeat(400)].map(place)).toEqual([1, 20, 20, 20, 20]);
    expect(['', '0', '-3', '1.5', '2e1', 'x'].map(place)).toEqual([1, 1, 1, 1, 1, 1]);
    const previous = (day: string) =>
      new Date(Date.parse(day) - 86_400_000).toISOString().slice(0, 10);
    const days = await lists({
      route: '/history?t=controlled&p=100',
      summary: { ...SUMMARY, next_before: '2026-03-09' },
      earlier: (before) => ({
        controlled_days: [dayOf(previous(before))],
        next_before: previous(before),
      }),
    });
    const limit = (view: View) => view.one('[data-part="limit"]');
    await waitFor(() => {
      expect(limit(days)).not.toBeNull();
    }, WAIT);
    // m_caché_desbordada: todas a la vez caben en la caché de la pantalla, y ninguna se repite.
    expect(days.asked.before).toHaveLength(12);
    expect(new Set(days.asked.before).size).toBe(12);
    expect(days.one('[data-part="earlier"]')).toBeNull();
    expect(limit(days)?.textContent).toContain(text('scr08_lists.limit'));
    expect(limit(days)?.querySelector('a')?.getAttribute('href')).toBe('/findings/closed');
    days.unmount();
    const rows = await lists({
      route: '/history?p=100',
      summary: SUMMARY,
      closed: Array.from({ length: 1001 }, (_, index) =>
        closedRow(index, `2026-03-09T${minute(index % 600)}`),
      ),
    });
    await waitFor(() => {
      expect(rows.rows()).toHaveLength(1000);
    }, WAIT);
    expect(limit(rows)).not.toBeNull();
    expect(rows.one('[data-part="more"]')).toBeNull();
  });

  it('vacía, lo dice sin más', async () => {
    const view = await lists({ route: '/history' });
    await waitFor(() => {
      expect(view.container.textContent).toContain(text('scr08_lists.none.closed'));
    }, WAIT);
  });
});
