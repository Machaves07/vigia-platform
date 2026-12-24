import { stat } from 'node:fs/promises';
import { formatInTimeZone, fromZonedTime } from 'date-fns-tz';
import { authenticatedTest as test, expect } from './fixtures';
import {
  expectOwnHome,
  fillDateTime,
  installerRoute,
  openMenu,
  prepare,
  required,
} from './journeys';
import { systemClock } from '../../src/state/clock';

test.use({ role: 'plant_manager' });
test.skip(({ hasTouch }) => hasTouch, 'Recorrido de escritorio del gerente.');

test('gerente: consultas del proveedor, cadena, 31 días, exposición y exportación sin clips', async ({
  authenticatedPage: page,
  roleSession,
  world,
}) => {
  test.setTimeout(360_000);
  const plant = required(world.plant_ids[0]);
  const zone = required(world.zone_ids[0]);
  // VIG-363 (hallazgo 18): su inicio es su resumen semanal; su bandeja, con su nombre.
  await expectOwnHome(page, 'Resumen semanal del gerente', '/metrics/weekly');
  // Revisión 1: el resumen llega cargado (primera zona, mes de la semana anterior), sin «Consultar».
  await expect(page.getByRole('table', { name: 'Días de vencimiento', exact: true })).toBeVisible();
  await expect(page.getByText('Selecciona zona y periodo y pulsa consultar.')).toHaveCount(0);
  // VIG-365: los 4 indicadores del servidor y las tarjetas de lo que puede abrir.
  await expect(
    page
      .getByRole('region', { name: 'Resumen de la semana', exact: true })
      .locator('[data-indicator]'),
  ).toHaveCount(4);
  await expect(
    page
      .getByRole('region', { name: 'También para tu revisión', exact: true })
      .locator('[data-slot]'),
  ).toHaveCount(3);
  await openMenu(page, 'Hallazgos');
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Bandeja de hallazgos');
  await expect(
    page
      .getByRole('navigation', { name: 'Inicio y bandeja' })
      .getByRole('link', { name: 'Inicio del coordinador' }),
  ).toHaveCount(0);
  const provider = await (await roleSession('provider_installer')).newPage();
  try {
    // La carga prepara por servicios internos: esta consulta HTTP produce un provider_query real.
    await installerRoute(provider, world, '/fleet');
    await expect(provider.getByRole('table').first()).toBeVisible();
  } finally {
    await provider.close();
  }
  await page.goto('/concessions');
  await page
    .getByRole('button', { name: /Ver accesos o intentos/ })
    .first()
    .click();
  await expect(
    page.getByRole('table', { name: 'Accesos o intentos del proveedor', exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole('cell', { name: 'Acceso o intento', exact: true }).first(),
  ).toBeVisible();
  await page.goto('/integrity');
  await page.getByLabel('Cadena que quieres verificar').selectOption(plant);
  await page.getByRole('button', { name: 'Verificar ahora' }).click();
  await expect(
    page.getByRole('status').filter({ hasText: 'Verificación solicitada' }),
  ).toBeVisible();
  const history = page.getByRole('region', { name: 'Histórico de verificación' });
  await test.step('Consultar hasta que el worker verifique la cadena', async () => {
    await expect(async () => {
      await history.getByRole('button', { name: 'Actualizar', exact: true }).click();
      await expect(
        history.getByRole('cell', { name: 'Continua', exact: true }).first(),
      ).toBeVisible();
    }).toPass({ timeout: 120_000, intervals: [2000, 5000] });
  });
  await page.goto(`/zones/${zone}/coverage`);
  const coverageResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === `/zones/${zone}/coverage` &&
      response.request().resourceType() === 'fetch',
    { timeout: 60_000 },
  );
  await page.getByLabel('Periodo', { exact: true }).selectOption({ label: 'Últimos 31 días' });
  const coverage = await coverageResponse;
  expect(coverage.ok()).toBe(true);
  const params = new URL(coverage.url()).searchParams;
  expect(Date.parse(required(params.get('to'))) - Date.parse(required(params.get('from')))).toBe(
    31 * 86400_000,
  );
  await expect(page.getByRole('table', { name: 'Resumen del periodo' })).toBeVisible();
  await page.goto('/metrics?v=mes');
  await expect(
    page.getByRole('heading', { name: 'Métricas del programa', exact: true }),
  ).toBeVisible();
  await expect(page.getByRole('combobox', { name: 'Zona', exact: true })).toBeVisible();
  await page.getByRole('combobox', { name: 'Zona', exact: true }).selectOption(zone);
  const exposureResponse = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/accreditation/exposure',
    { timeout: 60_000 },
  );
  await page.getByRole('button', { name: 'Consultar periodo y cobertura' }).click();
  expect((await exposureResponse).ok()).toBe(true);
  for (const name of [
    'Tiempo en zona confirmado',
    'Tiempo en zona pendiente de clasificación (no se suma)',
    'Cobertura observable del periodo (%)',
  ]) {
    await expect(
      page
        .getByRole('region', { name: 'Exposición (tiempo en zona)', exact: true })
        .locator('dt')
        .filter({ hasText: name }),
    ).toBeVisible();
  }
  await expect(page.getByRole('table', { name: 'Resumen del periodo' })).toBeVisible();
  await expect(page.getByLabel(/usuario|equipo|turno/i)).toHaveCount(0);
  await page.goto('/exports');
  const hierarchy = await prepare<{
    plants: { plant_id: string; timezone: string; zones: { zone_id: string }[] }[];
  }>(page, '/hierarchy', undefined, 'GET');
  const own = required(hierarchy.plants.find((entry) => entry.plant_id === plant));
  const zoneIndex = own.zones.findIndex((entry) => entry.zone_id === zone);
  expect(zoneIndex).toBeGreaterThanOrEqual(0);
  const form = page.getByRole('form', { name: 'Solicitar exportación' });
  await form.getByRole('combobox', { name: 'Planta', exact: true }).selectOption(plant);
  await form.getByRole('checkbox').nth(zoneIndex).check();
  // Las últimas 24 horas, en la hora de la planta: es la que piden los dos campos.
  const now = systemClock.now();
  const inPlant = (moment: number) => formatInTimeZone(moment, own.timezone, "yyyy-MM-dd'T'HH:mm");
  await fillDateTime(
    form.getByRole('textbox', { name: 'Desde (hora de la planta)', exact: true }),
    inPlant(now - 86_400_000),
  );
  await fillDateTime(
    form.getByRole('textbox', { name: 'Hasta, sin incluir (hora de la planta)', exact: true }),
    inPlant(now),
  );
  await form.getByLabel('Forma del paquete').selectOption('without_clips');
  const requested = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/accreditation/exports' &&
      response.request().method() === 'POST',
    { timeout: 60_000 },
  );
  await form.getByRole('button', { name: 'Solicitar exportación' }).click();
  const exportResponse = await requested;
  expect(exportResponse.ok()).toBe(true);
  const body = exportResponse.request().postDataJSON() as {
    zone_ids: string[];
    package_form: string;
  };
  expect(body.zone_ids).toEqual([zone]);
  expect(body.package_form).toBe('without_clips');
  const { export_id: exportId } = (await exportResponse.json()) as { export_id: string };
  const job = page.getByRole('region', { name: exportId, exact: true });
  await test.step('Consultar hasta que la exportación sin clips esté lista', async () => {
    await expect(async () => {
      await job.getByRole('button', { name: 'Actualizar', exact: true }).first().click();
      await expect(job.getByText('Lista', { exact: true })).toBeVisible();
    }).toPass({ timeout: 120_000, intervals: [2000, 5000] });
  });
  await page.getByRole('button', { name: 'Obtener descargas de los volúmenes' }).click();
  const link = page.getByRole('link', { name: 'Descargar volumen 1', exact: true });
  await expect(link).toBeVisible();
  // Se descarga por el enlace real: no se sustituye S3 ni se sigue solo la URL de la API.
  const download = page.waitForEvent('download', { timeout: 60_000 });
  await link.click();
  const volume = await download;
  expect((await volume.failure()) === null, 'Descarga real del volumen completada').toBe(true);
  // `saveAs` y no `path()`: con el navegador remoto de WebKit (run-server) no hay ruta local.
  const saved = test.info().outputPath('volumen-1');
  await volume.saveAs(saved);
  expect((await stat(saved)).size).toBeGreaterThan(0);
});

test.describe('gerente: el día 1 del mes en la hora de la planta', () => {
  // Contexto propio: el reloj fijado del navegador no pasa a la sesión que comparten los recorridos.
  test.use({ reuseRoleSession: false });

  test('VIG-369: el inicio carga el mes de la semana anterior con los 4 indicadores', async ({
    authenticatedPage: page,
  }) => {
    await page.goto('/account');
    const hierarchy = await prepare<{ plants: { timezone: string; zones: unknown[] }[] }>(
      page,
      '/hierarchy',
      undefined,
      'GET',
    );
    const timeZone = required(hierarchy.plants.find((entry) => entry.zones.length > 0)).timezone;
    // El día 1 de este mes a mediodía de la planta, sin pasar de la hora real del servidor: la
    // semana anterior empieza en el mes anterior, ya vencido, sea cual sea la fecha del nightly.
    const now = systemClock.now();
    const start = fromZonedTime(
      `${formatInTimeZone(now, timeZone, 'yyyy-MM')}-01T00:00:00`,
      timeZone,
    );
    const current = formatInTimeZone(start, timeZone, 'yyyy-MM');
    const previous = formatInTimeZone(start.getTime() - 1, timeZone, 'yyyy-MM');
    await page.clock.setFixedTime(Math.min(now, start.getTime() + 12 * 3600_000));
    const answers: { period: string | null; status: number }[] = [];
    page.on('response', (response) => {
      const url = new URL(response.url());
      if (url.pathname === '/accreditation/metrics')
        answers.push({ period: url.searchParams.get('period'), status: response.status() });
    });
    await page.goto('/metrics/weekly');
    await expect(
      page
        .getByRole('region', { name: 'Resumen de la semana', exact: true })
        .locator('[data-indicator]'),
    ).toHaveCount(4);
    // Primero el mes de la semana anterior. Si la zona precargada aún no existía ese mes (otro
    // recorrido la creó hoy: `E2E-…` va antes que `ZN-…`), el servidor lo rechaza y la carga
    // inicial cae al mes en curso; nunca otro mes ni un rechazo sin salida.
    const [first, ...rest] = answers;
    expect(first?.period).toBe(previous);
    const fallback = first?.status === 400;
    if (!fallback) expect(first?.status).toBe(200);
    expect(rest).toEqual(fallback ? [{ period: current, status: 200 }] : []);
    await expect(page.getByRole('combobox', { name: 'Periodo mensual', exact: true })).toHaveValue(
      fallback ? current : previous,
    );
  });
});
