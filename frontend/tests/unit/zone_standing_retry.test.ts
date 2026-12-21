/**
 * `GET /zones/standing` con un solo reintento corto: un corte pasajero se repite una vez al segundo;
 * un error que no es pasajero no se repite. Datos sintéticos.
 */
import { HttpResponse, http } from 'msw';
import { afterEach, describe, expect, it } from 'vitest';

import { createPortConnection, createTransport, installTransport } from '@/ports/base';
import { readStanding, STANDING_RETRY_MS } from '@/ports/zoneStanding';

import { server } from '../msw/server';
import { FakeClock } from '../support/fakeClock';
import { drive } from '../support/ports';

const ORIGIN = 'http://localhost';

function install(): FakeClock {
  const clock = new FakeClock(Date.parse('2026-03-11T15:00:00.000Z'));
  installTransport(
    createTransport({ clock, connection: createPortConnection(clock), origin: ORIGIN }),
  );
  return clock;
}

afterEach(() => {
  installTransport(null);
});

describe('m_sin_reintento: la lectura de compuertas', () => {
  it('un corte de red se repite una vez, al segundo', async () => {
    const clock = install();
    const at: number[] = [];
    server.use(
      http.get(`${ORIGIN}/zones/standing`, () => {
        at.push(clock.now());
        return at.length === 1 ? HttpResponse.error() : HttpResponse.json({ zones: [] });
      }),
    );
    const settled = await drive(clock, readStanding(), { stepMs: 250 });
    expect(settled).toEqual({ ok: true, value: { zones: [] } });
    expect(at).toHaveLength(2);
    expect((at[1] ?? 0) - (at[0] ?? 0)).toBeGreaterThanOrEqual(STANDING_RETRY_MS);
  });

  it('dos cortes seguidos no se repiten más: falla y se ve todo', async () => {
    const clock = install();
    let calls = 0;
    server.use(
      http.get(`${ORIGIN}/zones/standing`, () => {
        calls += 1;
        return HttpResponse.error();
      }),
    );
    const settled = await drive(clock, readStanding(), { stepMs: 250 });
    expect(settled.ok).toBe(false);
    expect(calls).toBe(2);
  });

  it('un error del servidor que no es pasajero no se repite', async () => {
    const clock = install();
    let calls = 0;
    server.use(
      http.get(`${ORIGIN}/zones/standing`, () => {
        calls += 1;
        return HttpResponse.json({}, { status: 500 });
      }),
    );
    const settled = await drive(clock, readStanding(), { stepMs: 250 });
    expect(settled.ok).toBe(false);
    expect(calls).toBe(1);
  });
});
