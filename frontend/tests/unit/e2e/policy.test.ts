import { EventEmitter } from 'node:events';

import type { BrowserContext } from '@playwright/test';
import { describe, expect, it, vi } from 'vitest';

import { SCREENS } from '@/app/screens';
import { notificationDestination } from '@/pages/scr15/NotificationView';
import type { Notification } from '@/ports/scr15Notifications';

import {
  API_DOCUMENTS,
  DECLARED_ROUTES,
  policySummary,
  policyTotals,
  urlProblem,
  watchPolicy,
} from '../../e2e/policy';
import { API_OPERATIONS } from '../../generators/openapi';

async function harness({
  alreadyOpen = false,
  origin,
  store,
}: { alreadyOpen?: boolean; origin?: string; store?: string } = {}) {
  const disposable = { dispose: vi.fn(), [Symbol.asyncDispose]: vi.fn() };
  const mainFrame = { url: () => `${origin ?? ''}/` };
  const page = Object.assign(new EventEmitter(), { mainFrame: () => mainFrame });
  const context = Object.assign(new EventEmitter(), {
    exposeBinding: vi.fn<BrowserContext['exposeBinding']>().mockResolvedValue(disposable),
    addInitScript: vi.fn<BrowserContext['addInitScript']>().mockResolvedValue(disposable),
    pages: vi.fn(() => (alreadyOpen ? [page] : [])),
  });
  const check = await watchPolicy(context as unknown as BrowserContext, '', origin, store);
  if (!alreadyOpen) context.emit('page', page);
  return { context, page, check, mainFrame };
}

describe('guarda de CSP y tipos confiables del arnés', () => {
  it.each([
    'Refused to apply inline style because it violates Content Security Policy',
    'Content-Security-Policy: The page settings blocked an inline style (style-src-attr)',
    "This document requires 'TrustedHTML' assignment",
  ])('rechaza el diagnóstico del navegador: %s', async (diagnostic) => {
    const { page, check } = await harness();
    page.emit('console', { text: () => diagnostic });
    expect(check).toThrow(/Violaciones de CSP o Trusted Types/);
  });

  it('vigila también la página que ya estaba abierta al instalar la guarda', async () => {
    const { page, check } = await harness({ alreadyOpen: true });
    page.emit('console', { text: () => "This document requires 'TrustedHTML' assignment" });
    expect(check).toThrow(/Violaciones de CSP o Trusted Types/);
  });

  it('rechaza también un error de un sumidero de tipos confiables', async () => {
    const { page, check } = await harness();
    page.emit('pageerror', new Error('TrustedHTML assignment required'));
    expect(check).toThrow(/Violaciones de CSP o Trusted Types/);
  });

  it('no confunde un aviso de directiva no soportada con una violación', async () => {
    const { page, check, context } = await harness();
    page.emit('console', {
      text: () => "Unrecognized Content-Security-Policy directive 'require-trusted-types-for'",
    });
    expect(check).not.toThrow();
    expect(context.exposeBinding).toHaveBeenCalledOnce();
    expect(context.addInitScript).toHaveBeenCalledOnce();
  });
});

const ORIGIN = 'https://127.0.0.1:8443';
const STORE = 'http://127.0.0.1:4566';
const POLICY =
  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; " +
  `media-src 'self' ${STORE}; connect-src 'self' ${STORE}; frame-src 'none'; ` +
  "object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'; " +
  "require-trusted-types-for 'script'";

function documentResponse(url: string, policy: string | null) {
  return {
    status: () => 200,
    url: () => url,
    request: () => ({ resourceType: () => 'document' }),
    headers: () => (policy === null ? {} : { 'content-security-policy': policy }),
  };
}

describe('agregado del arnés y datos en el cliente (VIG-336)', () => {
  it('registra la política de tipos confiables que intente crear la página', async () => {
    const { context, check } = await harness({ origin: ORIGIN });
    const binding = context.exposeBinding.mock.calls[0];
    expect(binding?.[0]).toBe('__vigiaPolicyViolation');
    const callback = binding?.[1] as (source: unknown, directive: string) => void;
    const createPolicy = vi.fn(() => ({}));
    const page = globalThis as unknown as Record<string, unknown>;
    page.trustedTypes = { createPolicy };
    page.__vigiaPolicyViolation = (directive: string) => {
      callback(null, directive);
      return Promise.resolve();
    };
    try {
      const script = context.addInitScript.mock.calls[0]?.[0] as () => void;
      script();
      (page.trustedTypes as { createPolicy: (name: string) => unknown }).createPolicy('x');
    } finally {
      delete page.trustedTypes;
      delete page.__vigiaPolicyViolation;
    }
    expect(createPolicy).toHaveBeenCalledOnce();
    expect(check).toThrow(/Violaciones de CSP o Trusted Types/);
  });

  it('exige la política de producción en los documentos del propio origen', async () => {
    const good = await harness({ origin: ORIGIN });
    good.page.emit('response', documentResponse(`${ORIGIN}/home`, POLICY));
    good.page.emit('response', documentResponse('https://deposito.invalid/x', null));
    expect(good.check).not.toThrow();

    const bad = await harness({ origin: ORIGIN });
    bad.page.emit('response', documentResponse(`${ORIGIN}/home`, "default-src 'self'"));
    expect(bad.check).toThrow(/Violaciones de CSP o Trusted Types/);
  });

  it.each([
    [
      'sin el depósito en media-src',
      POLICY.replace(`media-src 'self' ${STORE}`, "media-src 'self'"),
    ],
    ['otro origen en connect-src', POLICY.replace(STORE, `${STORE} https://otro.invalid`)],
    ['sin connect-src', POLICY.replace(`connect-src 'self' ${STORE}; `, '')],
  ])('con el depósito del mundo, rechaza el documento %s', async (_case, policy) => {
    const good = await harness({ origin: ORIGIN, store: STORE });
    good.page.emit('response', documentResponse(`${ORIGIN}/home`, POLICY));
    expect(good.check).not.toThrow();

    const bad = await harness({ origin: ORIGIN, store: STORE });
    bad.page.emit('response', documentResponse(`${ORIGIN}/home`, policy));
    expect(bad.check).toThrow(/Violaciones de CSP o Trusted Types/);
  });

  it('la lista de rutas del arnés es la de las pantallas registradas', () => {
    const declared = SCREENS.flatMap((screen) =>
      screen.route_groups.flatMap((group) => [...group.paths]),
    );
    expect([...DECLARED_ROUTES].sort()).toEqual([...new Set(declared)].sort());
  });

  it('los documentos de la API que admite son lecturas GET de app.yaml', () => {
    const reads = new Set(
      API_OPERATIONS.filter((operation) => operation.method === 'get').map((operation) =>
        operation.path.replace(/\{([a-z_]+)\}/g, ':$1'),
      ),
    );
    for (const path of API_DOCUMENTS) expect(reads.has(path), path).toBe(true);
  });

  it('rechaza la consola de los guiones de la aplicación y no la del navegador', async () => {
    const browser = await harness({ origin: ORIGIN });
    browser.page.emit('console', {
      text: () => 'Failed to load resource: the server responded with a status of 404',
      location: () => ({ url: `${ORIGIN}/findings/x` }),
    });
    expect(browser.check).not.toThrow();

    const app = await harness({ origin: ORIGIN });
    app.page.emit('console', {
      text: () => 'cualquier cosa',
      location: () => ({ url: `${ORIGIN}/assets/index-abc.js` }),
    });
    expect(app.check).toThrow(/Datos en el cliente/);
  });

  // Lo que dijo Firefox en el nocturno 49949283845: `page.goto` con las pantallas enlazadas bajando.
  const MODULE = `${ORIGIN}/assets/observation-zoxGQ85s.js`;
  const FIREFOX = `[JavaScript Warning: "Loading failed for the module with source “${MODULE}”." {file: "${ORIGIN}/assets/texts-b.js" line: 0}]`;
  const said = (text: string) => ({
    text: () => text,
    location: () => ({ url: `${ORIGIN}/assets/texts-b.js` }),
  });

  it('el aviso de Firefox por una descarga cortada al salir no es una escritura de la aplicación', async () => {
    const { page, check } = await harness({ origin: ORIGIN });
    page.emit('console', said(FIREFOX));
    page.emit('requestfailed', {
      url: () => MODULE,
      failure: () => ({ errorText: 'NS_BINDING_ABORTED' }),
    });
    expect(check).not.toThrow();
  });

  it.each([
    ['responde 404', 'response'],
    ['no llega al servidor', 'requestfailed'],
  ])('m_modulo_roto: pero si el módulo %s, sí falla', async (_case, event) => {
    const { page, check } = await harness({ origin: ORIGIN });
    page.emit('console', said(FIREFOX));
    page.emit(event, {
      url: () => MODULE,
      status: () => 404,
      failure: () => ({ errorText: 'NS_ERROR_CONNECTION_REFUSED' }),
      request: () => ({ resourceType: () => 'script' }),
    });
    expect(check).toThrow(/Datos en el cliente/);
  });

  it.each([
    `Loading failed for the module with source “${MODULE}”.`,
    `[aviso: "Loading failed for the module with source “${MODULE}”."]`,
  ])(
    'm_aviso_imitado: lo que escribe la aplicación falla aunque hable de un módulo',
    async (text) => {
      const { page, check } = await harness({ origin: ORIGIN });
      page.emit('console', said(text));
      expect(check).toThrow(/Datos en el cliente/);
    },
  );

  it.each([
    ['/findings/0190a1b2-2222-7000-8000-000000000001', false],
    ['/zones/0190a1b2-1111-7000-8000-000000000001/monthly/2026-09', false],
    ['/account#sessions', false],
    ['/findings?zona=L%C3%ADnea%203', true],
    ['/metrics?z=0190a1b2-1111-7000-8000-000000000001&d=2026-09-01', false],
    ['/metrics?z=Juan', true],
    ['/metrics?v=semana&d=2026-09-01', false],
    ['/metrics?v=semanas', true],
    ['/metrics?q=0190a1b2-1111-7000-8000-000000000001', true],
    ['/pending?t=to_review', false],
    ['/history?t=closed&m=2026-09', false],
    ['/history?m=septiembre', true],
    ['/reports/month?m=2026-09', false],
    ['/reports/month?m=2026-13', true],
    ['/zones?z=0190a1b2-1111-7000-8000-000000000001', false],
    ['/zones?z=zona-de-prensas', true],
    ['/findings/Juan%20P%C3%A9rez', true],
    ['/findings/juan-perez', true],
    ['/zones/0190a1b2-1111-7000-8000-000000000001/monthly/septiembre', true],
    ['/commissioning-records/0190a1b2-7777-7000-8000-000000000001/document', false],
    ['/commissioning-records/juan-perez/document', true],
    ['/otra/ruta', true],
  ] as const)('navegación a %s: rechazada %s', async (path, rejected) => {
    const { page, check, mainFrame } = await harness({ origin: ORIGIN });
    mainFrame.url = () => `${ORIGIN}${path}`;
    page.emit('framenavigated', mainFrame);
    if (rejected) expect(check).toThrow(/Datos en el cliente/);
    else expect(check).not.toThrow();
  });

  // VIG-356: `framenavigated` llegó con la URL vacía en Chromium y `new URL('')` tumbaba el
  // recorrido. Un marco sin URL absoluta no es del origen; el documento sigue exigiendo la política.
  it.each(['', '/findings/juan-perez', 'about:blank'])(
    'tolera un marco con la URL «%s» y sigue exigiendo la política del documento',
    async (frameUrl) => {
      const { page, check, mainFrame } = await harness({ origin: ORIGIN });
      mainFrame.url = () => frameUrl;
      expect(() => page.emit('framenavigated', mainFrame)).not.toThrow();
      expect(check).not.toThrow();
      page.emit('response', documentResponse(`${ORIGIN}/home`, "default-src 'self'"));
      expect(check).toThrow(/Violaciones de CSP o Trusted Types/);
    },
  );

  it.each([
    'finding',
    'queue_item',
    'package',
    'export',
    'zone',
    'node',
    'organization',
    'unavailable',
  ])('m_aviso_con_datos: ningún aviso abre una dirección con algo de más (%s)', (kind) => {
    // El primer aviso sin leer cambia de una corrida a otra: aquí se miran todos.
    const id = '0190a1b2-1111-7000-8000-000000000001';
    const item = {
      event_name: 'finding_confirmed',
      deep_link_ref: { kind, id },
      observation: null,
    } as unknown as Notification;
    const to = notificationDestination(item)?.to;
    if (to !== undefined) expect(urlProblem(new URL(`${ORIGIN}${to}`))).toBeNull();
  });

  it('m_valor_en_el_registro: de una consulta no admitida dice el nombre y la ruta, nunca el valor', () => {
    const said = (path: string) => urlProblem(new URL(`${ORIGIN}${path}`));
    expect(said('/findings?reason=se%20acerco%20a%20la%20maquina')).toBe(
      'consulta en la URL: reason en /findings',
    );
    expect(said('/pending?t=lo%20que%20sea')).toBe(
      'consulta en la URL: t (otra forma) en /pending',
    );
    expect(said(`/findings/0190a1b2-1111-7000-8000-000000000001?a=1&a=2&b=x`)).toBe(
      'consulta en la URL: a, b en /findings/:finding_state_id',
    );
    // Ni un nombre que no parece de campo, ni una ruta que podría llevar texto.
    expect(said('/juan-perez?Juan%20P%C3%A9rez=1')).toBe(
      'consulta en la URL: … en ruta sin declarar',
    );
  });

  it('admite el token de invitación solo tras /invitations', () => {
    const token = 'Sint_'.repeat(9);
    expect(urlProblem(new URL(`${ORIGIN}/invitations/${token}`))).toBeNull();
    expect(urlProblem(new URL(`${ORIGIN}/findings/${token}`))).toBe('texto libre en la ruta');
  });

  it('el resumen agrega los documentos con la política de producción', async () => {
    const before = policyTotals();
    const { page, check } = await harness({ origin: ORIGIN });
    page.emit('response', documentResponse(`${ORIGIN}/login`, POLICY));
    expect(check).not.toThrow();
    expect(policyTotals().documents).toBe(before.documents + 1);
    expect(policySummary()).toMatch(/^\[política\] contextos \d+, páginas \d+, documentos/);
  });
});
