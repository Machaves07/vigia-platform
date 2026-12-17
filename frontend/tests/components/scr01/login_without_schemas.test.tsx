/**
 * `/login` mientras los esquemas de los cuerpos no han llegado (`ports/validation/bodies.ts`): aquí no
 * llegan nunca, como en una red muy lenta. El envío no los espera, sale una sola vez y lo que
 * responde el servidor se ve igual que siempre.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { bodiesArriving } from '@/ports/validation';
import { text } from '@/texts';

import { server } from '../../msw/server';
import { location, mount, ORIGIN, WAIT } from './support';

vi.mock('@/ports/validation/bodies', () => new Promise(() => undefined));

let sent: unknown[] = [];
beforeEach(() => {
  sent = [];
});

function answer(code: string, status: number, hold: Promise<void> = Promise.resolve()) {
  server.use(
    http.post(`${ORIGIN}/auth/login`, async ({ request }) => {
      sent.push(await request.json());
      await hold;
      return HttpResponse.json(
        {
          code,
          detail_code: null,
          message_es: 'Mensaje del servidor',
          correlation_id: '0190a1b2-0000-7000-8000-0000000000c1',
          retry_after_seconds: null,
        },
        { status },
      );
    }),
  );
}

async function fill() {
  fireEvent.change(await screen.findByLabelText(text('scr01.login.email'), {}, WAIT), {
    target: { value: 'persona@ejemplo.test' },
  });
  fireEvent.change(screen.getByLabelText(text('scr01.login.password')), {
    target: { value: 'clave-sintetica-1' },
  });
  return screen.getByRole('button', { name: text('scr01.login.submit') });
}

describe('/login sin los esquemas de los cuerpos', { timeout: 60_000 }, () => {
  it('doble clic en el primer envío: sale una vez, sin esperar a que lleguen', async () => {
    let release: (() => void) | undefined;
    answer(
      'unauthenticated',
      401,
      new Promise((resolve) => {
        release = resolve;
      }),
    );
    mount('/login');
    const enter = await fill();
    fireEvent.click(enter);
    fireEvent.click(enter);
    await waitFor(() => {
      expect(sent).toEqual([{ email: 'persona@ejemplo.test', password: 'clave-sintetica-1' }]);
    }, WAIT);
    expect(bodiesArriving()).toBe(true);
    release?.();
    const alert = await screen.findByRole('alert', {}, WAIT);
    expect(alert.getAttribute('data-text-key')).toBe('scr01.invalid_credentials');
    expect(sent).toHaveLength(1);
  });

  it.each([
    ['unauthenticated', 401],
    ['invalid_request', 422],
  ])(
    'el rechazo %s del servidor se ve claro y se puede volver a intentar',
    async (code, status) => {
      answer(code, status);
      const fixture = mount('/login');
      fireEvent.click(await fill());
      const alert = await screen.findByRole('alert', {}, WAIT);
      expect(alert.textContent).toContain(text('scr01.invalid_credentials'));
      expect(location(fixture)).toBe('/login');
      fireEvent.click(await fill());
      await waitFor(() => {
        expect(sent).toHaveLength(2);
      }, WAIT);
    },
  );
});
