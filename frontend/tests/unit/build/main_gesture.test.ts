/**
 * El arranque deja puesta la descarga de los esquemas de los cuerpos con el primer gesto
 * (`src/main.tsx`): sin ella, el primer envío de cada visita iría sin la comprobación local.
 */
import { expect, it, vi } from 'vitest';

import { bodiesArriving } from '@/ports/validation';

vi.mock('@/ports/validation/bodies', () => new Promise(() => undefined));
vi.mock('@/app/AppShell', () => ({ App: () => null }));
vi.mock('@/app/bootstrap', () => ({
  createAppServices: () => ({ transport: null, errors: {}, currentRoute: () => '/' }),
}));
vi.mock('@/app/version', () => ({
  appVersion: { start: () => Promise.resolve(), check: () => Promise.resolve() },
}));
vi.mock('@/app/fonts', () => ({ preloadFonts: () => undefined }));
vi.mock('@/app/GlobalErrorHandler', () => ({
  installGlobalErrorHandler: () => undefined,
  rootErrorOptions: {},
}));

it('m_arranque_sin_gesto: el primer toque los pide, y antes no', async () => {
  const container = document.createElement('div');
  container.id = 'vigia-app';
  document.body.append(container);
  await import('@/main');
  await Promise.resolve();
  expect(bodiesArriving()).toBe(false);
  window.dispatchEvent(new Event('pointerdown'));
  expect(bodiesArriving()).toBe(true);
});
