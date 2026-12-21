/**
 * Las zonas retiradas no se ofrecen (pedido del dueño): ni en Métricas, ni en «Zonas», ni en
 * Pendientes, ni en el resumen del gerente. La que pide un enlace sí se abre, con su nombre. Datos
 * sintéticos: la quinta zona está retirada (montaje revocado), la cuarta en puesta en marcha (montaje
 * aprobado y uso pendiente) y las demás en uso.
 */
import { render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';

import Weekly from '@/pages/scr13/weekly';
import { text } from '@/texts';

import { server } from '../../msw/server';
import { standingOf } from '../../support/retired';
import { API, fixture, OTHER, PLANT, WAIT, ZONE } from '../scr13/support';
import { world, ZONES } from './support';

const RETIRED = 'Zona sintética 5';
const COMMISSIONING = 'Zona sintética 4';
const RETIRED_ID = ZONES[4] ?? '';
const COMMISSIONING_ID = ZONES[3] ?? '';
const STANDINGS = ZONES.map((id, index) =>
  standingOf(PLANT, id, index === 4 ? 'retired' : index === 3 ? 'commissioning' : 'in_use'),
);

/** Lo que la pantalla enlaza o nombra de una zona, por su identificador. */
const mentions = (container: HTMLElement, id: string) =>
  container.querySelectorAll(`[href*="${id}"], [data-zone="${id}"], [aria-labelledby$="${id}"]`)
    .length;

describe('zonas retiradas', { timeout: 30_000 }, () => {
  it('m_retirada_visible: Métricas no ofrece la retirada, sí la que está en puesta en marcha', async () => {
    await world({ zoneStandings: STANDINGS });
    const picker = await screen.findByRole('group', { name: text('scr13_day.zone') }, WAIT);
    await waitFor(() => {
      expect(picker.textContent).toContain(COMMISSIONING);
    }, WAIT);
    expect(picker.textContent).not.toContain(RETIRED);
  });

  it('m_nodos_sin_filtro: el resumen de todas, ya pintado, no trae la retirada', async () => {
    const view = await world({ zoneStandings: STANDINGS });
    // Se espera a la respuesta pintada: la de puesta en marcha sale en el resumen con su enlace.
    await waitFor(() => {
      expect(mentions(view.container, COMMISSIONING_ID)).toBeGreaterThan(0);
    }, WAIT);
    expect(mentions(view.container, RETIRED_ID)).toBe(0);
    expect(view.container.textContent).not.toContain(RETIRED);
  });

  it('m_semana_sin_filtro: la Semana de todas no trae la retirada', async () => {
    const view = await world({ route: '/metrics?v=semana', zoneStandings: STANDINGS });
    await waitFor(() => {
      expect(view.container.querySelector(`[data-zone="${COMMISSIONING_ID}"]`)).not.toBeNull();
    }, WAIT);
    expect(view.container.querySelector(`[data-zone="${RETIRED_ID}"]`)).toBeNull();
  });

  it('m_enlace_filtrado: un enlace al día de una retirada pinta ese día con su nombre', async () => {
    const view = await world({
      route: `/metrics?z=${RETIRED_ID}&d=2026-03-11`,
      zoneStandings: STANDINGS,
    });
    const trail = await screen.findByRole('navigation', { name: text('scr13_day.trail') }, WAIT);
    await waitFor(() => {
      expect(trail.querySelector('[aria-current="page"]')?.textContent).toContain(RETIRED);
    }, WAIT);
    // El día se pinta: lo que dice AngeLIA de esa zona, no una página vacía.
    await waitFor(() => {
      expect(view.part('say')?.textContent).toContain(RETIRED);
    }, WAIT);
    expect(view.asked.days.length).toBeGreaterThan(0);
  });

  it('m_sin_espera: mientras no se sabe cuáles están retiradas, no se ofrece ninguna', async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const view = await world({ zoneStandings: STANDINGS, standingHeld: held });
    // La jerarquía ya llegó; las compuertas, no.
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(view.container.textContent).not.toContain(RETIRED);
    release();
    await waitFor(() => {
      expect(view.container.textContent).toContain(COMMISSIONING);
    }, WAIT);
    expect(view.container.textContent).not.toContain(RETIRED);
  });

  it('m_filtros_sin_filtro: Pendientes no ofrece la retirada en su filtro de zona', async () => {
    await world({ route: '/pending', zoneStandings: STANDINGS });
    // Con las cuatro reales caben en botones; con la retirada serían cinco, en una lista.
    const filter = await screen.findByRole('group', { name: text('scr08_lists.zone') }, WAIT);
    expect(
      [...filter.querySelectorAll('[data-zone]')].map((each) => each.getAttribute('data-zone')),
    ).toEqual(['all', ...ZONES.slice(0, 4)]);
  });

  it('un filtro de Pendientes que trae una retirada en la dirección la enseña marcada', async () => {
    const view = await world({ route: `/pending?z=${RETIRED_ID}`, zoneStandings: STANDINGS });
    await waitFor(() => {
      expect(
        view.container.querySelector(`option[value="${RETIRED_ID}"], [data-zone="${RETIRED_ID}"]`)
          ?.textContent,
      ).toBe(text('common.retired_zone').replace('{name}', RETIRED));
    }, WAIT);
  });

  it('en «Zonas» la retirada tampoco sale entre las sin usar', async () => {
    const view = await world({ route: '/zones', zoneStandings: STANDINGS });
    await waitFor(() => {
      expect(view.container.textContent).toContain(COMMISSIONING);
    }, WAIT);
    expect(view.container.textContent).not.toContain(RETIRED);
  });

  it('si no se sabe cuáles están retiradas, se enseñan todas', async () => {
    const view = await world({ zoneStandings: 'fails' });
    await waitFor(() => {
      expect(view.container.textContent).toContain(RETIRED);
    }, WAIT);
  });

  it('el resumen del gerente no parte de una zona retirada', async () => {
    // La retirada es la primera del alcance: antes era la elegida por defecto.
    const f = await fixture(
      ['metrics.read', 'exposure.read', 'executive_summary.read', 'coverage.read', 'catalog.read'],
      { zones: [OTHER, ZONE] },
    );
    server.use(
      http.get(`${API}/zones/standing`, () =>
        HttpResponse.json({
          zones: [standingOf(PLANT, OTHER, 'retired'), standingOf(PLANT, ZONE, 'in_use')],
        }),
      ),
    );
    render(<Weekly />, { wrapper: f.Wrapper });
    const zone = await screen.findByLabelText<HTMLSelectElement>(text('scr13.zone'), {}, WAIT);
    await waitFor(() => {
      expect(zone.value).toBe(ZONE);
    }, WAIT);
    expect([...zone.options].map((option) => option.value)).not.toContain(OTHER);
  });
});
