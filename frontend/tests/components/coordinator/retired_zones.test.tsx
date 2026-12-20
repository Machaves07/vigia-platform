/**
 * Las zonas retiradas no se ofrecen (pedido del dueño): ni en Métricas, ni en «Zonas», ni en el
 * resumen del gerente. Datos sintéticos: la quinta zona está retirada (montaje revocado), la cuarta
 * en puesta en marcha (montaje aprobado y uso pendiente) y las demás en uso.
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
const STANDINGS = ZONES.map((id, index) =>
  standingOf(PLANT, id, index === 4 ? 'retired' : index === 3 ? 'commissioning' : 'in_use'),
);

describe('zonas retiradas', { timeout: 30_000 }, () => {
  it('m_retirada_visible: Métricas no ofrece la retirada, sí la que está en puesta en marcha', async () => {
    const view = await world({ zoneStandings: STANDINGS });
    const picker = await screen.findByRole('group', { name: text('scr13_day.zone') }, WAIT);
    await waitFor(() => {
      expect(picker.textContent).toContain(COMMISSIONING);
    }, WAIT);
    expect(picker.textContent).not.toContain(RETIRED);
    // Ni en el selector ni en el resumen de todas, aunque el servidor traiga sus datos.
    await waitFor(() => {
      expect(view.asked.days.length).toBeGreaterThan(0);
    }, WAIT);
    expect(view.container.textContent).not.toContain(RETIRED);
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
