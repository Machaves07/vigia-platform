/**
 * La exportación por planta no ofrece las zonas retiradas salvo que se pidan. Datos sintéticos: la
 * tercera zona está retirada, la segunda en puesta en marcha y la primera en uso.
 */
import { fireEvent, screen } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';

import { fill } from '@/pages/scr13/metrics/format';
import { text } from '@/texts';

import { standingOf } from '../../support/retired';
import { API, PLANT, fixture, plant } from './support';

const [first, second, third] = plant.zones;
if (first === undefined || second === undefined || third === undefined)
  throw new Error('Faltan las zonas');

describe('SCR-14 · zonas retiradas en la solicitud', { timeout: 30_000 }, () => {
  it('m_exportacion_sin_filtro: la retirada solo se ofrece con la casilla, y marcada', async () => {
    await fixture(false, '/exports', {
      plants: [{ ...plant, zones: [first, second, third] }],
      handlers: [
        http.get(`${API}/zones/standing`, () =>
          HttpResponse.json({
            zones: [
              standingOf(PLANT, first.zone_id, 'in_use'),
              standingOf(PLANT, second.zone_id, 'commissioning'),
              standingOf(PLANT, third.zone_id, 'retired'),
            ],
          }),
        ),
      ],
    });
    fireEvent.change(screen.getByLabelText(text('scr14.plant')), { target: { value: PLANT } });
    expect(screen.getByRole('checkbox', { name: first.name })).toBeDefined();
    expect(screen.getByRole('checkbox', { name: second.name })).toBeDefined();
    expect(screen.queryByRole('checkbox', { name: new RegExp(third.name) })).toBeNull();
    fireEvent.click(
      screen.getByRole('checkbox', { name: fill('scr14.with_retired', { count: 1 }) }),
    );
    const marked = text('common.retired_zone').replace('{name}', third.name);
    fireEvent.click(screen.getByRole('checkbox', { name: marked }));
    expect(screen.getByRole<HTMLInputElement>('checkbox', { name: marked }).checked).toBe(true);
    // Al quitar la casilla, la retirada deja de estar y de estar elegida.
    fireEvent.click(
      screen.getByRole('checkbox', { name: fill('scr14.with_retired', { count: 1 }) }),
    );
    expect(screen.queryByRole('checkbox', { name: marked })).toBeNull();
  });
});
