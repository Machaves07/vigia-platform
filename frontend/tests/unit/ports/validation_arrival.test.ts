/**
 * La llegada de los esquemas de los cuerpos (`loadBodies`): aparte del paquete inicial, con el primer
 * gesto, y sin que su falta detenga un envío ni se confunda con una versión antigua.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const LOGIN = 'login_auth_login_post';
const WRONG = { email: 7 };

/** `ports.validation` recién cargado, con `bodies.ts` que responde lo que diga `arrive`. */
async function fresh(arrive: () => unknown) {
  vi.resetModules();
  const asked = vi.fn(arrive);
  vi.doMock('@/ports/validation/bodies', asked as () => Promise<Record<string, unknown>>);
  const validation = await import('@/ports/validation');
  return { asked, validation };
}

const refuse = vi.fn(() => false);
const compiled = () => ({
  bodies: {
    [LOGIN]: Object.assign(refuse, { errors: [{ keyword: 'type', instancePath: '/email' }] }),
  },
});

beforeEach(() => {
  refuse.mockClear();
});
afterEach(() => {
  vi.doUnmock('@/ports/validation/bodies');
  vi.resetModules();
});

describe('loadBodies', () => {
  it('antes de llegar todo pasa; al llegar, se comprueba', async () => {
    const { validation } = await fresh(compiled);
    expect(validation.validateBody(LOGIN, WRONG)).toEqual({ ok: true });
    await validation.loadBodies();
    expect(validation.validateBody(LOGIN, WRONG).ok).toBe(false);
    expect(validation.bodiesArriving()).toBe(false);
  });

  it('si no llegan no falla, y se vuelven a pedir', async () => {
    let broken = true;
    const { asked, validation } = await fresh(() => {
      if (broken) throw new Error('sin red');
      return compiled();
    });
    await expect(validation.loadBodies()).resolves.toBeUndefined();
    expect(validation.validateBody(LOGIN, WRONG)).toEqual({ ok: true });
    expect(validation.bodiesArriving()).toBe(false);
    broken = false;
    await validation.loadBodies();
    expect(asked).toHaveBeenCalledTimes(2);
    expect(validation.validateBody(LOGIN, WRONG).ok).toBe(false);
  });

  it.each(['pointerdown', 'keydown'])(
    'se adelantan con el primer %s, una sola vez',
    async (kind) => {
      const { asked, validation } = await fresh(compiled);
      const stop = validation.loadBodiesOnFirstGesture(window);
      expect(asked).not.toHaveBeenCalled();
      window.dispatchEvent(new Event(kind));
      expect(validation.bodiesArriving()).toBe(true);
      window.dispatchEvent(new Event(kind));
      await validation.loadBodies();
      expect(asked).toHaveBeenCalledTimes(1);
      stop();
    },
  );
});

describe('lo que JSON cambiaría sin avisar', () => {
  it.each([
    ['un campo vacío', { days: NaN }, 'days'],
    ['un infinito', { days: Infinity }, 'days'],
    ['una fecha ilegible', { plan: { at: new Date('ayer') } }, 'plan.at'],
    ['un hueco de una lista', { zones: ['a', undefined] }, 'zones.1'],
    ['uno de varios', { steps: [{ n: 1 }, { n: -Infinity }] }, 'steps.1.n'],
  ])('m_null_callado: sin los esquemas, %s no sale', async (_case, body, field) => {
    const { validation } = await fresh(() => new Promise(() => undefined));
    const found = { ok: false, issues: [{ field, key: 'validation.type' }] };
    expect(validation.validateWrite(LOGIN, body)).toEqual(found);
    // Tampoco con ellos, en una operación que no los tiene.
    expect(validation.validateWrite('otra_operacion', body)).toEqual(found);
  });

  it('lo que JSON dice igual sale: decide el servidor', async () => {
    const { validation } = await fresh(() => new Promise(() => undefined));
    const body = { a: 0, b: null, c: '', d: [], e: undefined, f: new Date(0), g: { h: -1.5 } };
    expect(validation.validateWrite(LOGIN, body)).toEqual({ ok: true });
    expect(validation.validateWrite(LOGIN, undefined)).toEqual({ ok: true });
  });

  it('m_puerto_sin_pedirlos: un envío los deja pedidos y no manda lo que se perdería', async () => {
    const { validation } = await fresh(() => new Promise(() => undefined));
    const { defineScreenPort, installTransport } = await import('@/ports/base');
    const request = vi.fn(() => Promise.resolve({}));
    const clock = { now: () => 0, setTimeout: () => 0, clearTimeout: () => undefined };
    installTransport({ clock, request } as never);
    const port = defineScreenPort('SCR-01', {
      login: { kind: 'write', status: 'fixed', operationId: LOGIN, permission: null },
    } as never) as unknown as { login: { write: (input: unknown) => Promise<unknown> } };
    expect(validation.bodiesArriving()).toBe(false);
    await port.login.write({ body: { email: 'a' } });
    expect(validation.bodiesArriving()).toBe(true);
    await expect(port.login.write({ body: { days: NaN } })).rejects.toMatchObject({
      failure: { kind: 'invalid_input' },
    });
    expect(request).toHaveBeenCalledTimes(1);
    installTransport(null);
  });
});

it('m_carga_sin_vigilar: lo que se carga al abrirlo avisa por sí mismo si falta', () => {
  // Safari no dice qué archivo falló: quien lo pide es quien lo sabe.
  const root = join(import.meta.dirname, '../../../src');
  const loose = readdirSync(root, { recursive: true, encoding: 'utf8' })
    .filter((file) => file.endsWith('.tsx'))
    .filter((file) =>
      /\blazy\((?!\s*\(\) =>\s*guardChunkLoad\()/.test(readFileSync(join(root, file), 'utf8')),
    );
  expect(loose).toEqual([]);
});

it('nadie más los importa: una importación estática los devolvería al paquete inicial', () => {
  const root = join(import.meta.dirname, '../../../src');
  const importers = readdirSync(root, { recursive: true, encoding: 'utf8' })
    .filter((file) => /\.tsx?$/.test(file))
    .filter((file) =>
      /^(?:import|export) (?!type )[^;]*(?:client\/validators|validation\/(?:bodies|queries)|'\.\/(?:bodies|queries)')/m.test(
        readFileSync(join(root, file), 'utf8'),
      ),
    );
  expect(importers.sort()).toEqual(['ports/validation/bodies.ts', 'ports/validation/queries.ts']);
});

describe('chunkLoadGuard', () => {
  function failed(message?: string): Event {
    return Object.assign(new Event('vite:preloadError'), {
      payload: message === undefined ? undefined : new TypeError(message),
    });
  }

  it.each([
    [
      'su archivo',
      'Failed to fetch: https://app.test/assets/body-validators-a1B2c3D4.js',
      false,
      0,
    ],
    ['sin decir cuál, mientras llegan', 'Importing a module script failed.', true, 0],
    ['sin decir cuál, sin estar llegando', 'Importing a module script failed.', false, 1],
    [
      'una pantalla, mientras llegan',
      'Failed to fetch: https://app.test/assets/scr08-x.js',
      true,
      1,
    ],
    ['nada que leer', undefined, false, 1],
  ])(
    '%s: bloquea los envíos solo si falta una pantalla',
    async (_case, message, arriving, times) => {
      const { validation } = await fresh(() => new Promise(() => undefined));
      if (arriving) void validation.loadBodies();
      const { installChunkLoadGuard } = await import('@/app/chunkLoadGuard');
      const version = { markOutdated: vi.fn(), check: vi.fn(() => Promise.resolve()) };
      const stop = installChunkLoadGuard(window, version as never);
      window.dispatchEvent(failed(message));
      stop();
      expect(version.markOutdated).toHaveBeenCalledTimes(times);
    },
  );
});
