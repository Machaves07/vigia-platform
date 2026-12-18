/**
 * Los formularios con plazos cuando los esquemas de los cuerpos no han llegado (aquí, nunca): un campo
 * vaciado no se envía. Viajaría como `null`, que para el servidor es «déjalo como está», y la pantalla
 * diría «Guardado» sin haber cambiado nada.
 */
import { act, fireEvent, screen } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it, vi } from 'vitest';

import Page from '@/pages/scr01/organization';
import { configurationIssues, settingsIssues } from '@/ports/scr01Hierarchy';
import { bodiesArriving, loadBodies } from '@/ports/validation';
import { text } from '@/texts';

import { server } from '../../msw/server';
import { renderAdmin, settings, WAIT } from './hierarchySupport';

vi.mock('@/ports/validation/bodies', () => new Promise(() => undefined));

const FIELDS = ['concession_max_days', 'concession_default_days'] as const;

describe('formularios sin los esquemas de los cuerpos', { timeout: 60_000 }, () => {
  it.each(FIELDS.flatMap((field) => ['', '1.5'].map((value) => [field, value] as const)))(
    'm_vacio_guardado: %s con «%s» no se envía y lo dice en su campo',
    async (field, value) => {
      void loadBodies();
      await renderAdmin(<Page />);
      const input = () =>
        screen.getByRole('spinbutton', { name: text(`scr01_hierarchy.${field}`) });
      await screen.findByRole('spinbutton', { name: text(`scr01_hierarchy.${field}`) }, WAIT);
      const sent: unknown[] = [];
      server.use(
        http.patch('http://localhost/organization/settings', async ({ request }) => {
          sent.push(await request.json());
          return HttpResponse.json(settings());
        }),
      );
      fireEvent.change(input(), { target: { value } });
      fireEvent.submit(
        screen.getByRole('form', { name: text('scr01_hierarchy.concession_settings') }),
      );
      await act(async () => {
        await new Promise((resolve) => setTimeout(resolve, 50));
      });
      expect(bodiesArriving()).toBe(true);
      expect(sent).toEqual([]);
      expect(input().getAttribute('aria-invalid')).toBe('true');
      const error = document.getElementById(input().getAttribute('aria-describedby') ?? '');
      expect(error?.getAttribute('data-text-key')).toBe('validation.type');
    },
  );

  it('los dos formularios lo comprueban por sí mismos, y dejan pasar lo entero', () => {
    const days = { concession_max_days: 30, concession_default_days: 7 };
    expect(settingsIssues(days)).toEqual([]);
    expect(settingsIssues({ concession_max_days: NaN, concession_default_days: Infinity })).toEqual(
      FIELDS.map((field) => ({ field, key: 'validation.type' })),
    );
    const reason = 'Se acordó en la reunión del comité de seguridad de la planta.';
    expect(configurationIssues({ reason, sample_min: 3 })).toEqual([]);
    expect(configurationIssues({ reason, sample_min: NaN })).toEqual([
      { field: 'sample_min', key: 'validation.type' },
    ]);
  });
});
