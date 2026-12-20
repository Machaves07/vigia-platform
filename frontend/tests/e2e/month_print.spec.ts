/**
 * El PDF de la reunión del mes es la impresión del navegador (R-16): lo plegado tiene que salir. El
 * navegador compone el papel en cuanto acaba `beforeprint`, así que solo lo prueba un PDF de verdad.
 */
import { chromium } from '@playwright/test';

import { authenticatedTest as test, expect } from './fixtures';

test.use({ role: 'coordinator_sst' });

/** Las filas de tabla del PDF etiquetado: su árbol de estructura va sin comprimir. */
const rowsOf = (pdf: Buffer) => pdf.toString('latin1').split(/\/S\s*\/TR\b/).length - 1;

test('las franjas horarias salen en el PDF aunque estén plegadas', async ({
  authenticatedPage: page,
  browserName,
}, testInfo) => {
  test.skip(
    browserName !== 'chromium' || testInfo.project.name !== 'chromium-desktop',
    'Solo Chromium sabe imprimir a PDF.',
  );
  await page.goto('/reports/month');
  // El mes de las zonas en uso, en una sola lectura: con el mundo cargado puede tardar.
  await expect(page.locator('[data-part="bands"]')).toBeVisible({ timeout: 60_000 });
  // Imprimir a PDF pide un navegador sin ventana: el mismo, con la misma sesión.
  const browser = await chromium.launch({ channel: 'chromium', headless: true });
  try {
    const context = await browser.newContext({
      storageState: await page.context().storageState(),
      ignoreHTTPSErrors: true,
      userAgent: await page.evaluate(() => navigator.userAgent),
    });
    const paper = await context.newPage();
    await paper.goto(page.url());
    const bands = paper.locator('[data-part="bands"]');
    await expect(bands).toBeVisible({ timeout: 60_000 });
    expect(await bands.evaluate((each) => (each as HTMLDetailsElement).open)).toBe(false);
    const own = await bands.locator('tr').count();
    expect(own).toBeGreaterThan(1);
    const whole = rowsOf(await paper.pdf({ tagged: true }));
    await bands.evaluate((each) => {
      each.remove();
    });
    const without = rowsOf(await paper.pdf({ tagged: true }));
    expect(without).toBeGreaterThan(0);
    expect(whole - without).toBe(own);
  } finally {
    await browser.close();
  }
});
