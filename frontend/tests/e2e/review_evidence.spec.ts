import { authenticatedTest as test, expect } from './fixtures';
import { expectNoPageOverflow, expectStep } from './journeys';

test.use({ role: 'coordinator_sst', actionTimeout: 30_000 });
test.skip(({ hasTouch }) => hasTouch, 'Escritorio');

/** 7E (O-99): la cola anterior buscaba un clip y no enseñaba nada con qué decidir. */
test('la dirección de la cola lleva a las dudosas, y mirarlas no las resuelve', async ({
  authenticatedPage: page,
}) => {
  const writes: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && request.url().includes('/loop/')) writes.push(request.url());
  });
  await page.goto('/review-queue');
  await expect(page).toHaveURL(/\/pending\?t=doubtful$/);
  const tab = page.locator('[data-tab="doubtful"]');
  await expect(tab).toBeVisible();
  const before = await tab.textContent();
  await page.locator('[data-row] a').first().click();
  await expectStep(page, 'answer');
  await expect(page.locator('[data-part="doubt"]')).toBeVisible();
  await expect(
    page.locator('[data-part="no_photos"], [data-part="finding_photo"]').first(),
  ).toBeVisible();
  // Umbrales y señales, plegados.
  const why = page.locator('[data-part="why_doubtful"]');
  await expect(why.locator('dl')).toBeHidden();
  await why.locator('summary').click();
  await expect(why.locator('[data-fact="confidence"] dd')).toHaveText(/^\d+ %$/);
  await expect(why.locator('[data-part="signal_readings"] li').first()).toBeVisible();
  await expectNoPageOverflow(page);
  await page.locator('[data-part="back"]').click();
  await expect(page).toHaveURL(/\/pending\?/);
  await expect(tab).toHaveText(before ?? '');
  expect(writes).toEqual([]);
});

// El gerente de planta la consulta, sin resolver: para él sigue la cola de siempre (7E).
test.describe('la cola anterior, para quien solo la consulta', () => {
  test.use({ role: 'plant_manager' });

  test('la cola abre señales y reproduce el clip real de la detección', async ({
    authenticatedPage: page,
  }) => {
    await page.goto('/review-queue');
    const row = page
      .getByRole('row')
      .filter({ has: page.getByRole('button', { name: 'Abrir clip y señales' }) })
      .first();
    const records = page.waitForResponse(
      (response) => new URL(response.url()).pathname === '/ledger/records',
    );
    await row.getByRole('button', { name: 'Abrir clip y señales' }).click();
    const response = await records;
    expect(response.status()).toBe(200);
    // La consulta del expediente usa el tipo persistido, sin ampliar la ventana de recepción.
    expect(new URL(response.url()).searchParams.get('record_type')).toBe(
      'detection_for_review_received',
    );
    await expect(page.getByRole('list', { name: 'Señales en el instante' })).toBeVisible();
    const evidence = page.getByRole('region', { name: 'Clip y señales de la detección' });
    await expect(evidence.locator('time')).toHaveCount(0);
    const play = page.getByRole('button', { name: 'Reproducir clip', exact: true }).first();
    await expect(play).toBeVisible();
    const grant = page.waitForResponse(/\/evidence\/[^/]+\/read-url$/);
    await play.click();
    expect((await grant).status()).toBe(200);
    const video = page.locator('video').first();
    await expect
      .poll(() => video.evaluate((element: HTMLVideoElement) => element.currentTime))
      .toBeGreaterThan(0);
    expect(
      await video.evaluate((element: HTMLVideoElement) => element.error?.code ?? null),
    ).toBeNull();
    await video.evaluate((element: HTMLVideoElement) => {
      element.pause();
    });
  });
});
