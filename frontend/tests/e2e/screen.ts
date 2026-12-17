import type { Page } from '@playwright/test';

import { readWorld } from './world';

const isLocal = (host: string) =>
  host === 'localhost' || host === '127.0.0.1' || host === '[::1]' || host.endsWith('.localhost');

/** Lo que tenga forma de enlace, correo, código o ficha no sale, esté donde esté. */
const redact = (written: string) =>
  written
    .replace(/https?:[^\s"]+/giu, '…')
    .replace(/[^\s"@]+@[^\s"@]+/gu, '…')
    .replace(/[\w-]{24,}/gu, '…')
    .replace(/\b[A-Z0-9]{4,}(?:-[A-Z0-9]{4,})+\b/gu, '…')
    .replace(/\b\d{6,}\b/gu, '…');

/**
 * Qué había en pantalla cuando un recorrido falló, en texto. Los recorridos con sesión no graban
 * trazas, vídeo ni capturas (`private-artifacts.ts`), así que sin esto un fallo nocturno no dice por qué.
 * Solo lo que ayuda a entenderlo: la ruta, los títulos, los avisos, las partes y qué está deshabilitado.
 *
 * El registro del CI es público: solo describe el mundo sintético (el proceso local, en su propio
 * origen) y nunca dice el valor de un campo, un correo, un código, una ficha ni un enlace.
 */
export async function describeScreen(page: Page): Promise<string> {
  if (page.isClosed()) return 'página cerrada';
  const { hostname, origin, pathname } = new URL(page.url());
  if (!isLocal(hostname) || origin !== new URL(readWorld().base_url).origin)
    return 'fuera del mundo sintético: no se describe';
  const seen = await page.evaluate(() => {
    const visible = (element: Element) => element.getClientRects().length > 0;
    const all = (selector: string) => [...document.querySelectorAll(selector)].filter(visible);
    const said = (element: Element) => {
      const copy = element.cloneNode(true) as Element;
      // Un `textarea` lleva su valor como texto; lo secreto y lo que se copia, también.
      for (const field of copy.querySelectorAll('input, textarea, select, output, code, pre, a'))
        field.remove();
      return copy.textContent.replace(/\s+/g, ' ').trim();
    };
    return {
      titles: all('h1, h2, h3').map(said),
      alerts: all('[role="alert"], [role="status"]')
        .map(said)
        .filter((text) => text !== ''),
      parts: [...new Set(all('main [data-part]').map((each) => each.getAttribute('data-part')))],
      buttons: all('main button').map(
        (each) => `${said(each)}${(each as HTMLButtonElement).disabled ? ' (deshabilitado)' : ''}`,
      ),
      invalid: all('[aria-invalid="true"]').map(
        (each) => each.getAttribute('name') ?? each.getAttribute('aria-label') ?? each.tagName,
      ),
    };
  });
  return redact(JSON.stringify({ path: pathname, ...seen }, null, 1)).slice(0, 6000);
}
