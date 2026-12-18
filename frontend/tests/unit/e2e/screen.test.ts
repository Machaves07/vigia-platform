/**
 * Lo que un recorrido fallido escribe en el registro del CI, que es público: solo del mundo sintético, y
 * nunca el valor de un campo, un correo, un código, una ficha ni un enlace.
 */
import type { Page } from '@playwright/test';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { describeScreen } from '../../e2e/screen';

const world = vi.hoisted(() => ({ base_url: 'https://localhost:8443' }));
vi.mock('../../e2e/world', () => ({ readWorld: () => world }));

const pageAt = (url: string) =>
  ({
    isClosed: () => false,
    url: () => url,
    evaluate: (read: () => unknown) => Promise.resolve(read()),
  }) as unknown as Page;

const SECRETS = {
  typed: 'motivo-tecleado',
  area: 'texto del motivo a medias',
  mail: 'persona@ejemplo.test',
  code: 'ABCD-2345-WXYZ',
  otp: '482913',
  // Se arma al ejecutar: escrita entera tendría la forma de una clave de verdad.
  token: ['abc', 'DEF', '012', '345'].join('').repeat(2),
  link: 'https://localhost:8443/reset/corto',
  copied: 'clave-corta',
};

beforeEach(() => {
  // jsdom no pinta: todo cuenta como visible.
  vi.spyOn(Element.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
  const parsed = new DOMParser().parseFromString(
    `<main>
    <h1>Pendientes de ${SECRETS.mail}</h1>
    <div role="alert">No se pudo enviar ${SECRETS.link} con ${SECRETS.token} ni ${SECRETS.otp}
      <textarea>${SECRETS.area}</textarea><code>${SECRETS.copied}</code>
      <a href="${SECRETS.link}">${SECRETS.copied}</a></div>
    <div role="status">Código ${SECRETS.code}</div>
    <div data-part="panel"><input name="reason" aria-invalid="true" value="${SECRETS.typed}" /></div>
    <button type="button" disabled>Registrar</button>
  </main>`,
    'text/html',
  );
  document.body.replaceChildren(...parsed.body.children);
});
afterEach(() => {
  vi.restoreAllMocks();
  document.body.replaceChildren();
});

describe('qué había en pantalla', () => {
  it('m_registro_publico: dice qué se veía y ninguno de los datos', async () => {
    const said = await describeScreen(pageAt('https://localhost:8443/pending?correo=x'));
    for (const shown of ['/pending', 'Pendientes de', 'No se pudo enviar', 'panel', 'reason'])
      expect(said).toContain(shown);
    expect(said).toContain('Registrar (deshabilitado)');
    for (const [name, secret] of Object.entries(SECRETS)) expect(said, name).not.toContain(secret);
    expect(said).not.toContain('correo=');
  });

  it.each([
    ['otro servidor', 'https://consola.ejemplo.test/pending', 'https://localhost:8443'],
    ['otro puerto del PC', 'https://localhost:9443/pending', 'https://localhost:8443'],
    ['un mundo que no es local', 'https://consola.ejemplo.test/', 'https://consola.ejemplo.test'],
  ])('m_fuera_del_mundo: %s no se describe', async (_name, url, base) => {
    world.base_url = base;
    const said = await describeScreen(pageAt(url));
    world.base_url = 'https://localhost:8443';
    expect(said).toBe('fuera del mundo sintético: no se describe');
  });
});
