/**
 * Variante nocturna de los escenarios FS-APP (LC-APP-26, PAT-APP-RES-08) contra la plataforma
 * real del mundo de U-05, con la construcción de producción y el intermediario de fallos de U-02
 * entre el balanceador de la aplicación y la API (`faults.ts`).
 *
 * - FS-APP-01: la API deja de responder 2 minutos (`freeze`). La lectura agota sus reintentos, el
 *   circuito se abre, el aviso dice «sin conexión», el expediente de SCR-14 conserva lo elegido y
 *   ninguna escritura sale; la sonda `GET /health/live` lo cierra cuando la API vuelve.
 * - FS-APP-06: la sesión termina en el servidor a mitad del formulario. La escritura recibe
 *   `unauthenticated`, la pantalla se bloquea y, tras iniciar sesión otra vez en la misma pestaña
 *   (con el segundo factor), se vuelve a `/exports` con el borrador; la escritura no se reenvía.
 *
 * La semilla es `FC_SEED` (por omisión 452) y se registra en el informe
 * `test-results/fs-app-e2e-<semilla>-<proyecto>.json`, junto al resultado de cada escenario.
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';

import type { Locator, Page, Request, Route } from '@playwright/test';
import fc from 'fast-check';

import { systemClock } from '../../src/state/clock';

import { nextTotp } from './authenticator';
import { restorePlatform, rewindExportWindow, setPlatformFault } from './faults';
import { authenticatedTest as test, expect } from './fixtures';

/** Un archivo del catálogo de textos (Node exige atributos para importar JSON). */
function texts(name: string): Readonly<Record<string, string>> {
  return JSON.parse(
    readFileSync(new URL(`../../src/texts/${name}.json`, import.meta.url), 'utf8'),
  ) as Record<string, string>;
}

/** El texto de `key`; una clave que no existe detiene la prueba en vez de buscar `undefined`. */
function catalogText(catalog: Readonly<Record<string, string>>, key: string): string {
  const value = catalog[key];
  if (value === undefined) throw new Error(`Falta la clave ${key} en el catálogo de textos.`);
  return value;
}

const appShell = texts('app_shell');
const errors = texts('errors');
const scr01 = texts('scr01');
const dossier = texts('scr14_dossier');

const SEED = (() => {
  const raw = process.env.FC_SEED;
  const seed = raw === undefined || raw.trim() === '' ? 452 : Number(raw);
  if (!Number.isSafeInteger(seed)) throw new Error('FC_SEED debe ser un entero.');
  return seed;
})();
const OUTAGE_MS = 120_000;
const WRITE = '/accreditation/exports';

interface Draft {
  readonly zones: number;
  readonly day: number;
  readonly packageForm: 'with_clips' | 'without_clips';
}

/** Parámetros del escenario con su propia semilla, derivada de la de la corrida. */
function draftFor(id: string): Draft {
  let hash = 0x811c9dc5;
  for (const char of id) {
    hash ^= char.codePointAt(0) ?? 0;
    hash = Math.imul(hash, 0x01000193);
  }
  const [draft] = fc.sample(
    fc.record({
      zones: fc.integer({ min: 1, max: 2 }),
      day: fc.integer({ min: 1, max: 27 }),
      packageForm: fc.constantFrom('with_clips' as const, 'without_clips' as const),
    }),
    { seed: (hash ^ SEED) | 0, numRuns: 1 },
  );
  if (draft === undefined) throw new Error(`${id}: sin parámetros.`);
  return draft;
}

interface Outcome {
  readonly id: string;
  readonly status: 'passed' | 'failed';
  readonly parameters: Draft;
}
const outcomes: Outcome[] = [];

test.afterAll(({}, testInfo) => {
  if (outcomes.length === 0) return;
  mkdirSync('test-results', { recursive: true });
  writeFileSync(
    `test-results/fs-app-e2e-${String(SEED)}-${testInfo.project.name}.json`,
    `${JSON.stringify({ report: 'fs-app-e2e', run_seed: SEED, project: testInfo.project.name, scenarios: outcomes }, null, 2)}\n`,
  );
});

/** Peticiones de la página (método y ruta, sin consulta ni cuerpo). */
function traffic(page: Page) {
  const entries: { method: string; path: string }[] = [];
  const listener = (request: Request) => {
    entries.push({ method: request.method(), path: new URL(request.url()).pathname });
  };
  page.on('request', listener);
  return {
    count: (method: string, path: string) =>
      entries.filter((entry) => entry.method === method && entry.path === path).length,
  };
}

/** El formulario del coordinador: «Preparar uno nuevo», del expediente para una auditoría (7C). */
const dossierForm = (page: Page): Locator =>
  page.getByRole('form', { name: catalogText(dossier, 'scr14_dossier.new') });
const prepareButton = (form: Locator): Locator =>
  form.getByRole('button', { name: catalogText(dossier, 'scr14_dossier.prepare'), exact: true });
const dateField = (form: Locator, end: 'from' | 'to'): Locator =>
  form.getByLabel(catalogText(dossier, `scr14_dossier.date_${end}`));
const clipsBox = (form: Locator): Locator =>
  form.getByRole('checkbox', { name: catalogText(dossier, 'scr14_dossier.clips') });

/** Un día como lo escribe la persona (VIG-366): `dd/mm/aaaa`. */
const day = (value: number): string => `${String(value).padStart(2, '0')}/01/2026`;

/** Abre el expediente y elige fechas, zonas y, si la zona los tiene, los videos. */
async function openAndFill(page: Page, draft: Draft): Promise<Locator> {
  await page.goto('/exports');
  const form = dossierForm(page);
  // Primera carga de la construcción de producción (arranque y GET /me) en un mundo que puede
  // compartir la máquina con otros: tope explícito.
  await expect(form).toBeVisible({ timeout: 30_000 });
  await form
    .getByRole('button', { name: catalogText(dossier, 'scr14_dossier.range.custom') })
    .click();
  await dateField(form, 'from').fill(day(draft.day));
  await dateField(form, 'to').fill(day(draft.day + 1));
  const zones = form
    .getByRole('group', { name: catalogText(dossier, 'scr14_dossier.which_zones') })
    .getByRole('button');
  // La primera es «Todas las zonas».
  await expect(zones.nth(draft.zones)).toBeVisible();
  for (let index = 1; index <= draft.zones; index += 1) await zones.nth(index).click();
  if (draft.packageForm === 'with_clips' && (await clipsBox(form).count()) > 0)
    await clipsBox(form).check();
  // Elegido de verdad: las fechas propias y cada zona, y no «Todas».
  expect((await formValues(form)).pressed).toHaveLength(draft.zones + 1);
  return form;
}

/** Todo lo elegido: los botones pulsados, las fechas y los videos (`null` si no se ofrecen). */
async function formValues(form: Locator) {
  const clips = clipsBox(form);
  return {
    pressed: await form.locator('button[aria-pressed="true"]').allTextContents(),
    from: await dateField(form, 'from').inputValue(),
    to: await dateField(form, 'to').inputValue(),
    clips: (await clips.count()) > 0 ? await clips.isChecked() : null,
  };
}

async function track(id: string, parameters: Draft, run: () => Promise<void>): Promise<void> {
  try {
    await run();
    outcomes.push({ id, status: 'passed', parameters });
  } catch (error) {
    outcomes.push({ id, status: 'failed', parameters });
    throw error;
  }
}

test.describe('FS-APP con la plataforma real y el intermediario de fallos', () => {
  test.use({ role: 'coordinator_sst' });
  // Cada escenario con el cupo de exportación de una hora nueva (VIG-356).
  test.beforeEach(async ({ world }) => {
    await rewindExportWindow(world);
  });

  test('FS-APP-01 · la API no responde 2 minutos', async ({ authenticatedPage: page, world }) => {
    test.setTimeout(420_000);
    const draft = draftFor('FS-APP-01');
    await track('FS-APP-01', draft, async () => {
      const log = traffic(page);
      const form = await openAndFill(page, draft);
      const written = await formValues(form);
      const notice = page.getByRole('region', {
        name: catalogText(appShell, 'app_shell.connection.label'),
      });
      await setPlatformFault(world, 'freeze');
      const outageStart = systemClock.now();
      try {
        // Nadie toca nada: la próxima lectura periódica (60 s) agota sus 4 intentos de 10 s.
        await expect(notice).toHaveAttribute('data-state', 'offline', { timeout: 150_000 });
        await expect(notice.getByRole('status')).toHaveText(
          catalogText(appShell, 'app_shell.connection.offline'),
        );
        await expect(
          notice.locator('[data-text-key="app_shell.connection.writes_disabled"]'),
        ).toHaveCount(1);
        // Lo elegido sigue intacto; la escritura no sale con el circuito abierto.
        expect(await formValues(form)).toEqual(written);
        await prepareButton(form).click();
        await page.waitForTimeout(2_000);
        expect(log.count('POST', WRITE)).toBe(0);
        // La sonda sale en half_open (30 s después de abrir) y falla mientras dura la caída.
        await expect
          .poll(() => log.count('GET', '/health/live'), { timeout: 60_000 })
          .toBeGreaterThan(0);
        // La caída dura 2 minutos, como poco, desde que se congeló la API.
        await page.waitForTimeout(Math.max(0, outageStart + OUTAGE_MS - systemClock.now()));
      } finally {
        await restorePlatform(world);
      }
      // Vuelve la API: la sonda cierra el circuito y el aviso desaparece.
      await expect(notice).toHaveCount(0, { timeout: 75_000 });
      expect(log.count('GET', '/health/live')).toBeGreaterThanOrEqual(2);
      expect(await formValues(form)).toEqual(written);
      const accepted = page.waitForResponse(
        (response) =>
          response.request().method() === 'POST' && new URL(response.url()).pathname === WRITE,
      );
      await prepareButton(form).click();
      expect((await accepted).status()).toBe(202);
      expect(log.count('POST', WRITE)).toBe(1);
    });
  });

  test('FS-APP-06 · la sesión vence a mitad del formulario', async ({
    authenticatedPage: page,
    world,
  }) => {
    test.setTimeout(240_000);
    const draft = draftFor('FS-APP-06');
    await track('FS-APP-06', draft, async () => {
      const log = traffic(page);
      const form = await openAndFill(page, draft);
      const written = await formValues(form);

      // La sesión termina en el servidor (como al vencer o al cerrarla desde otra pestaña): el
      // cierre sale del propio navegador, con su `Sec-Fetch-Site`, y la cookie deja de valer.
      // Termina mientras la escritura ya enviada espera, sin cambiarla (VIG-361): cerrada antes del
      // clic, una lectura de la pantalla podía recibir `unauthenticated` primero y el bloqueo
      // retiraba el formulario bajo el clic (`element was detached`, Chromium y WebKit).
      let ended = 0;
      let sent = false;
      const write = (url: URL) => url.pathname === WRITE;
      const endSession = async (route: Route) => {
        if (route.request().method() !== 'POST') {
          await route.continue();
          return;
        }
        ended = await page.evaluate(async () => {
          const response = await fetch('/auth/logout', {
            method: 'POST',
            credentials: 'same-origin',
          });
          return response.status;
        });
        await route.continue();
        sent = true;
      };
      await page.route(write, endSession);
      await prepareButton(form).click();
      await expect.poll(() => sent).toBe(true);
      await page.unroute(write, endSession);
      expect(ended).toBe(204);
      const lock = page.locator('[data-part="session_lock"]');
      await expect(lock.getByRole('alert')).toHaveText(catalogText(errors, 'errors.reauth'));
      await expect(page).toHaveURL(/\/exports$/);
      await expect(dossierForm(page)).toHaveCount(0);
      expect(log.count('POST', WRITE)).toBe(1);

      // Reautenticación en la misma pestaña, con el segundo factor de la cuenta sintética.
      const accounts = JSON.parse(readFileSync(world.credentials_file, 'utf8')) as Record<
        string,
        { readonly password: string; readonly totp_hex: string }
      >;
      const account = accounts.coordinator_sst;
      if (account === undefined) throw new Error('Sin cuenta sintética del coordinador.');
      try {
        await lock
          .getByLabel(catalogText(scr01, 'scr01.login.email'), { exact: true })
          .fill(world.users.coordinator_sst.email);
        await lock
          .getByLabel(catalogText(scr01, 'scr01.login.password'), { exact: true })
          .fill(account.password);
        await lock.getByRole('button', { name: catalogText(scr01, 'scr01.login.submit') }).click();
        await page
          .getByLabel(catalogText(scr01, 'scr01.second_factor.code'), { exact: true })
          .fill(await nextTotp(account.totp_hex, 'coordinator_sst', world.credentials_file));
        await page
          .getByRole('button', { name: catalogText(scr01, 'scr01.second_factor.submit') })
          .click();
      } catch {
        // No propagar errores de fill que puedan adjuntar la contraseña o el código.
        throw new Error('No se pudo reautenticar por la interfaz con segundo factor');
      }

      // Misma ruta, mismo borrador; la escritura que recibió `unauthenticated` no se reenvió.
      await expect(page).toHaveURL(/\/exports$/, { timeout: 30_000 });
      const restored = dossierForm(page);
      await expect(restored).toBeVisible({ timeout: 30_000 });
      await expect.poll(() => formValues(restored)).toEqual(written);
      await page.waitForTimeout(3_000);
      expect(log.count('POST', WRITE)).toBe(1);
      const accepted = page.waitForResponse(
        (response) =>
          response.request().method() === 'POST' && new URL(response.url()).pathname === WRITE,
      );
      await prepareButton(restored).click();
      expect((await accepted).status()).toBe(202);
      expect(log.count('POST', WRITE)).toBe(2);
    });
  });
});
