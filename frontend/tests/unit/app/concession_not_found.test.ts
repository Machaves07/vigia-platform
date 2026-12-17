/**
 * Un «no encontrado» bajo una concesión no siempre es que se perdió: puede ser un dato que aún no
 * existe, como el catálogo de una zona recién creada. La consola lo pregunta con `GET /me` bajo ella
 * antes de sacar a la persona de donde está.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';

import { createAppServices, type AppServices } from '@/app/bootstrap';
import { createAppVersion } from '@/app/version';
import { installTransport } from '@/ports/base';

import { exampleFor } from '../../msw/handlers';
import { FakeClock } from '../../support/fakeClock';

const CONCESSION = '018f0000-0000-7000-8000-00000000c0c0';
const OTHER = '018f0000-0000-7000-8000-00000000c0c1';
const ZONE = '018f0000-0000-7000-8000-000000000201';
const START = Date.parse('2026-01-01T12:00:00.000Z');
let app: AppServices | null = null;
afterEach(() => {
  app?.dispose();
  app = null;
  installTransport(null);
  vi.unstubAllGlobals();
});

/** `GET /me` de ejemplo, con la sesión vigente. */
const PROFILE = {
  ...(exampleFor('me_me_get') as { organization: object }),
  idle_expires_at: new Date(START + 1_800_000).toISOString(),
  absolute_expires_at: new Date(START + 36_000_000).toISOString(),
};
const missing = () => Response.json({ code: 'not_found', message_es: 'No.' }, { status: 404 });

const settle = () => new Promise((done) => setTimeout(done, 5));

/** La aplicación con la concesión activa; `me` es lo que responde el servidor bajo ella. */
async function underConcession(me: (asked: string | null) => Response | Error | Promise<Response>) {
  const asked: string[] = [];
  vi.stubGlobal('fetch', (input: RequestInfo | URL, init?: RequestInit) => {
    const { pathname } = new URL(input instanceof Request ? input.url : String(input));
    if (pathname !== '/me') return Promise.resolve(missing());
    const under = new Headers(init?.headers).get('X-Vigia-Concession');
    // Sin la cabecera es la sesión, que el armazón recarga al terminar la concesión.
    if (under === null)
      return Promise.resolve(
        Response.json({
          ...PROFILE,
          organization: { ...PROFILE.organization, kind: 'provider' },
          concession_id: null,
        }),
      );
    asked.push(under);
    const answer = me(under);
    return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
  });
  const clock = new FakeClock(START);
  const services = createAppServices({
    clock,
    storage: null,
    origin: 'http://localhost',
    version: createAppVersion({ clock }),
    activityTarget: null,
  });
  app = services;
  installTransport(services.transport);
  await services.session.load();
  const activate = (concession_id: string) =>
    services.concession.activate({
      concession_id,
      client_organization_id: 'org-cliente',
      scope_level: 'organization',
      scope_id: 'org-cliente',
      expires_at: new Date(START + 3_600_000).toISOString(),
      status: 'active',
    });
  expect(activate(CONCESSION)).toBe(true);
  const readMissing = () =>
    services.transport
      .request({
        operationId: 'current_catalog_zones__zone_id__catalog_get',
        kind: 'read',
        path: { zone_id: ZONE },
      })
      .catch(() => undefined);
  return { services, clock, asked, readMissing, activate };
}

const granted = (asked: string | null) => Response.json({ ...PROFILE, concession_id: asked });

describe('un «no encontrado» bajo la concesión', () => {
  it('m_dato_que_falta_expulsa: con la concesión en pie, se queda donde estaba', async () => {
    const { services, asked, readMissing } = await underConcession(granted);
    await readMissing();
    await vi.waitFor(() => {
      expect(asked).toEqual([CONCESSION]);
    });
    await settle();
    expect(services.concession.getSnapshot()).toMatchObject({
      active: { concession_id: CONCESSION },
      ended: null,
    });
  });

  it.each([
    ['revocada, que responde «no encontrado» a todo', missing],
    ['otra respuesta que no la nombra', () => granted(null)],
    ['sin respuesta', () => new TypeError('sin red')],
  ])('m_concesion_perdida_sigue: %s, termina', async (_name, me) => {
    const { services, clock, readMissing } = await underConcession(me);
    await readMissing();
    await vi.waitFor(() => {
      // Sin red, la lectura se reintenta antes de darse por perdida.
      clock.advance(5_000);
      expect(services.concession.getSnapshot()).toEqual({ active: null, ended: 'not_found' });
    });
  });

  it('sin respuesta, un solo intento: a los 10 s deja de enseñar los datos del cliente', async () => {
    const { services, clock, asked, readMissing } = await underConcession(
      () => new Promise(() => undefined),
    );
    await readMissing();
    clock.advance(9_000);
    await settle();
    expect(services.concession.getSnapshot().active).not.toBeNull();
    clock.advance(1_000);
    await vi.waitFor(() => {
      expect(services.concession.getSnapshot()).toEqual({ active: null, ended: 'not_found' });
    });
    expect(asked).toHaveLength(1);
  });

  it('m_segundo_aviso_perdido: otro que llega con la pregunta en vuelo se vuelve a preguntar', async () => {
    // La primera respuesta salió antes de la revocación; la segunda, después.
    let answer: () => void = () => undefined;
    let times = 0;
    const { services, readMissing } = await underConcession((asked) => {
      times += 1;
      if (times > 1) return missing();
      return new Promise((done) => {
        answer = () => {
          done(granted(asked));
        };
      });
    });
    await readMissing();
    await readMissing();
    expect(times).toBe(1);
    answer();
    await vi.waitFor(() => {
      expect(services.concession.getSnapshot()).toEqual({ active: null, ended: 'not_found' });
    });
    expect(times).toBe(2);
  });

  it('varias a la vez no preguntan por cada una: a lo sumo, una vez más', async () => {
    const { services, asked, readMissing } = await underConcession(granted);
    await Promise.all([readMissing(), readMissing(), readMissing(), readMissing()]);
    await settle();
    expect(asked.length).toBeLessThanOrEqual(2);
    expect(services.concession.getSnapshot().active).not.toBeNull();
  });

  it('vence con la pregunta en vuelo: termina por vencida, y la respuesta no la revive', async () => {
    let answer: () => void = () => undefined;
    const { services, clock, readMissing } = await underConcession(
      (asked) =>
        new Promise((done) => {
          answer = () => {
            done(granted(asked));
          };
        }),
    );
    await readMissing();
    clock.advance(3_600_000);
    expect(services.concession.getSnapshot()).toEqual({ active: null, ended: 'expired' });
    answer();
    await settle();
    expect(services.concession.getSnapshot()).toEqual({ active: null, ended: 'expired' });
  });

  it('m_respuesta_de_otra: al cambiar de A a B, la respuesta pendiente de A no termina B', async () => {
    let answer: () => void = () => undefined;
    const { services, readMissing, activate } = await underConcession(
      () =>
        new Promise((done) => {
          answer = () => {
            done(missing());
          };
        }),
    );
    await readMissing();
    services.concession.change();
    expect(activate(OTHER)).toBe(true);
    answer();
    await settle();
    expect(services.concession.getSnapshot().active?.concession_id).toBe(OTHER);
  });
});
