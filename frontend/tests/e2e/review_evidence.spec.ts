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
