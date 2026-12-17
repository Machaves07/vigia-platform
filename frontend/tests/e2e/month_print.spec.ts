/**
 * El PDF de la reunión del mes es la impresión del navegador (R-16): lo plegado tiene que salir. El
 * navegador compone el papel en cuanto acaba `beforeprint`, así que solo lo prueba un PDF de verdad.
 */
import { chromium, type Page } from '@playwright/test';

import { authenticatedTest as test, expect } from './fixtures';

test.use({ role: 'coordinator_sst' });

/** Las filas de tabla del PDF etiquetado: su árbol de estructura va sin comprimir. */
const rowsOf = (pdf: Buffer) => pdf.toString('latin1').split(/\/S\s*\/TR\b/).length - 1;

/**
 * El resumen del mes admite cinco zonas con sus 31 días, y el recorrido del administrador, que va
 * antes, crea una más: se pide el de la primera zona, que está en uso. Lo contesta el servidor.
 */
async function oneZone(page: Page, zoneId: string): Promise<void> {
  await page.route('**/accreditation/measured-exposure/summary?*', async (route) => {
    const url = new URL(route.request().url());
    url.searchParams.set('zone_id', zoneId);
    await route.continue({ url: url.toString() });
  });
}

test('las franjas horarias salen en el PDF aunque estén plegadas', async ({
  authenticatedPage: page,
  browserName,
  world,
}, testInfo) => {
  test.skip(
    browserName !== 'chromium' || testInfo.project.name !== 'chromium-desktop',
    'Solo Chromium sabe imprimir a PDF.',
  );
  const zoneId = world.zone_ids[0] ?? '';
  await oneZone(page, zoneId);
  await page.goto('/reports/month');
  await expect(page.locator('[data-part="bands"]')).toBeVisible();
  // Imprimir a PDF pide un navegador sin ventana: el mismo, con la misma sesión.
  const browser = await chromium.launch({ channel: 'chromium', headless: true });
  try {
    const context = await browser.newContext({
      storageState: await page.context().storageState(),
      ignoreHTTPSErrors: true,
      userAgent: await page.evaluate(() => navigator.userAgent),
    });
    const paper = await context.newPage();
    await oneZone(paper, zoneId);
    await paper.goto(page.url());
    const bands = paper.locator('[data-part="bands"]');
    await expect(bands).toBeVisible();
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
