import { fileURLToPath } from 'node:url';

import { authenticatedTest as test, expect } from './fixtures';
import {
  commitAction,
  confirmFinding,
  expectNoPageOverflow,
  expectOneRefresh,
  expectOwnHome,
  expectStep,
  expectSteps,
  fillDateTime,
  spanishDate,
  logout,
  nextSteps,
  openFromInbox,
  openInbox,
  reopenFromInbox,
  technical,
} from './journeys';

test.use({ role: 'coordinator_sst', actionTimeout: 30_000, reuseRoleSession: false });
test.skip(({ hasTouch }) => hasTouch, 'Escritorio');

test('el coordinador recorre el lazo real con evidencia, firma y revisión humana', async ({
  authenticatedPage: page,
  browserName,
  world,
}) => {
  test.setTimeout(240_000);
  const selected = world.journeys.findings[browserName];
  expect(selected).toBeDefined();
  if (!selected) throw new Error('Faltan los hallazgos del motor en el mundo');
  process.stdout.write(
    `Perfil ${world.journeys.profile}; semilla ${String(world.journeys.seed)}\n`,
  );

  await test.step('TOTP del arnés, inicio con lo que le toca y bandeja con vencidos', async () => {
    // A-141: su inicio son las métricas, con lo que le toca de todos los días y un solo botón.
    await expectOwnHome(page, /^Inicio: Todas las zonas, /, '/metrics');
    const tasks = page.locator('[data-part="tasks"]');
    for (const task of ['to_review', 'without_action', 'in_progress'])
      await expect(tasks.locator(`[data-task="${task}"] [data-value]`)).toHaveText(/^\d+$/);
    await expect(page.locator('a[data-start]')).toHaveCount(1);
    // Cinco entradas, y una sola marcada.
    const menu = page.getByRole('navigation', { name: 'Navegación principal' });
    await expect(menu.getByRole('link')).toHaveCount(5);
    await expect(menu.locator('[aria-current="page"]')).toHaveCount(1);
    // H-11: alguna zona dice si se está viendo ahora.
    await expect(page.locator('[data-part="zone_now"]').first()).toBeVisible();
    await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
    expect(page.viewportSize()?.width).toBe(1280);
    await expectNoPageOverflow(page);
    await openInbox(page);
    await expect(page.locator('tbody tr').first()).toBeVisible();
    await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
    await expectOneRefresh(page);
    await expectNoPageOverflow(page);
    // S3-10: la columna «Siguiente paso» queda fija dentro de la caja, sin cortarse. Se mide en una
    // fila de hallazgo: la de una zona no productiva es una sola celda con su estado de compuertas.
    const next = await page
      .locator('tbody tr')
      .filter({ has: page.locator('td:nth-child(2)') })
      .first()
      .locator('td')
      .last()
      .evaluate((cell) => {
        let box = cell.parentElement;
        while (box && getComputedStyle(box).overflowX !== 'auto') box = box.parentElement;
        return {
          cell: cell.getBoundingClientRect().right,
          box: box?.getBoundingClientRect().right ?? Number.NaN,
          sticky: getComputedStyle(cell).position,
        };
      });
    expect(next.sticky).toBe('sticky');
    expect(next.cell).toBeLessThanOrEqual(Math.min(next.box, 1280) + 1);
    await expect(
      page.getByRole('heading', { name: 'Acciones vencidas en el alcance, sin filtros' }),
    ).toBeVisible();
    await expect(
      page
        .getByRole('region', { name: 'Acciones vencidas en el alcance, sin filtros' })
        .locator('[data-part="overdue"] strong'),
    ).toHaveText(/^\d+$/);
  });

  await test.step('detalle auditado y reproducción real, URL solo tras el clic', async () => {
    let grants = 0;
    page.on('request', (request) => {
      if (/\/evidence\/[^/]+\/read-url$/.test(request.url())) grants += 1;
    });
    await openFromInbox(page, selected.closure);
    // A-141: sus cuatro pasos, en el que toca, y la vuelta a la lista de la que se abrió.
    await expect(page.locator('[data-part="review"] h2').first()).toContainText(', ');
    await expectStep(page, 'answer');
    await expect(page.locator('[data-part="panel"]')).toBeFocused();
    await expect(page.getByRole('button', { name: '‹ Volver a la búsqueda' })).toBeVisible();
    await expect(page.locator('[data-entry][aria-current="page"]')).toHaveAttribute(
      'data-entry',
      'pending',
    );
    await expectNoPageOverflow(page);
    const fold = await technical(page);
    const play = fold.getByRole('button', { name: 'Reproducir clip', exact: true }).first();
    await expect(play).toBeVisible();
    expect(grants).toBe(0);
    const grant = page.waitForResponse(/\/evidence\/[^/]+\/read-url$/);
    await play.click();
    expect((await grant).status()).toBe(200);
    expect(grants).toBe(1);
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

  await test.step('la respuesta se registra en su paso y queda, con su rol', async () => {
    const reason = 'Coexistencia real observada junto al acceso de la zona sintética';
    await confirmFinding(page, selected.closure, reason);
    await reopenFromInbox(page, selected.closure);
    // Confirmada, lo que toca es la acción.
    await expectStep(page, 'action');
    const history = (await technical(page)).getByRole('region', {
      name: 'Historial de clasificaciones',
    });
    await expect(history).toContainText(reason);
    await expect(history).toContainText('Coordinador SST');
  });

  await test.step('las direcciones de antes llevan a la misma pantalla, y «atrás» sale de ella', async () => {
    for (const rest of ['', '/classify', '/loop', '/loop/closure']) {
      await page.goto('/pending');
      await page.goto(`/findings/${selected.closure}${rest}`);
      await expectSteps(page, selected.closure);
      await page.goBack();
      await expect(page).toHaveURL(/\/pending$/);
    }
  });

  await test.step('de la bandeja a la cola: la detección se resuelve junto a su fila', async () => {
    const reason = 'Coexistencia sintética confirmada al revisar el clip de la detección';
    await openInbox(page);
    await page
      .locator('tbody tr')
      .filter({ has: page.locator('a[data-access="review_queue"]') })
      .first()
      .locator('td a')
      .first()
      .click();
    await expect(nextSteps(page)).toBeVisible();
    await nextSteps(page)
      .getByRole('link', { name: 'Revisar en la cola de revisión', exact: true })
      .click();
    // Sin consulta en la URL: la detección viaja en el estado de la navegación.
    await expect(page).toHaveURL(/\/review-queue$/);
    const target = page.locator('tbody tr[aria-current="true"]');
    await expect(target).toHaveCount(1);
    await expect(target.getByRole('rowheader')).toBeFocused();
    const resolve = target.getByRole('button', { name: 'Resolver', exact: true });
    await resolve.click();
    await expect(resolve).toHaveAttribute('aria-expanded', 'true');
    // El panel se abre en la fila siguiente a la de su detección, con el foco en su encabezado.
    const panel = page.locator('tbody tr[aria-current="true"] + tr [data-part="panel"]');
    await expect(panel.getByRole('heading', { level: 2 }).first()).toBeFocused();
    const form = panel.getByRole('form', { name: 'Registrar resolución individual' });
    await form.getByRole('radio', { name: 'Confirmado en revisión', exact: true }).check();
    await form.getByLabel('Categoría del motivo').selectOption('real_coexistence');
    await form.getByLabel('Motivo de la decisión (Obligatorio)', { exact: true }).fill(reason);
    const written = page.waitForResponse(
      (response) =>
        response.url().endsWith('/resolution') && response.request().method() === 'POST',
      { timeout: 60_000 },
    );
    await form.getByRole('button', { name: 'Registrar resolución', exact: true }).click();
    expect((await written).status()).toBe(201);
    await expect(page.getByText('Resolución registrada', { exact: true })).toBeVisible();
    // De vuelta al detalle: la resolución está en el historial y el hallazgo ya tiene lazo.
    await page.goBack();
    await expect(nextSteps(page)).toBeVisible();
    const resolution = page
      .getByRole('region', { name: 'Historial completo de clasificaciones' })
      .getByRole('region', { name: 'Resolución de la cola de revisión' });
    await expect(resolution).toContainText(reason);
    await expect(resolution).toContainText('Confirmado en revisión');
    await expect(resolution).toContainText('Coordinador SST');
    await page.locator('main [data-part="loop_link"]').click();
    await expect(page.getByRole('heading', { level: 1 })).toHaveText(
      'Lazo de cierre de la observación',
    );
  });

  await test.step('acción, PNG declarado sin personas y cierre firmado, en la misma pantalla', async () => {
    const description = 'Instalar un resguardo fijo en el acceso de la zona sintética';
    const panel = page.locator('[data-part="panel"]');
    await reopenFromInbox(page, selected.closure);
    await commitAction(page, selected.closure, description);
    await reopenFromInbox(page, selected.closure);
    await expectStep(page, 'evidence');
    // R-4: quién responde y hasta cuándo, a la vista.
    await expect(panel.locator('[data-part="owed"]')).toContainText(/Responde .+ vence el /);
    await expect(panel).toContainText(description);
    await panel
      .locator('textarea[name="description"]')
      .fill('Resguardo fijo instalado y anclado al piso del acceso de la zona');
    // Fecha `dd/mm/aaaa` y hora `hh:mm` en sus dos campos (VIG-366: sin `datetime-local`).
    await fillDateTime(
      panel.locator('[data-field-name="performed_at"]').first(),
      `${new Date(Date.parse(world.journeys.today) - 86_400_000).toISOString().slice(0, 10)}T08:00`,
    );
    await panel.locator('input[name="performed_by_role"]').fill('Mantenimiento');
    await panel
      .locator('input[type="file"]')
      .setInputFiles(fileURLToPath(new URL('./data/guard.png', import.meta.url)));
    // Al declararlo, sube solo.
    await panel.getByLabel('El adjunto no contiene ninguna persona identificable').check();
    await expect(panel.locator('[data-part="attachments"] li')).toContainText('guard.png');
    const added = page.waitForResponse(
      (response) => response.url().endsWith('/evidence') && response.request().method() === 'POST',
    );
    await panel.locator('button[type="submit"]').click();
    const addedResponse = await added;
    expect(addedResponse.status()).toBe(201);
    const addedBody: unknown = await addedResponse.json();
    expect(addedBody).toMatchObject({ attachment_ids: [expect.any(String)] });
    // Registrada, sigue la firma; el adjunto se puede abrir desde todo lo registrado.
    await expectStep(page, 'closure');
    await expect(
      (await technical(page)).getByRole('button', { name: 'Preparar el enlace del adjunto' }),
    ).toBeVisible();
    await panel
      .locator('textarea[name="closure_description"]')
      .fill('Resguardo fijo verificado con la evidencia de la acción sobre la zona');
    await expect(panel.locator('[data-part="license"]')).toHaveText('SST-SINTETICA-E2E');
    const signed = page.waitForResponse(
      (response) => response.url().endsWith('/closure') && response.request().method() === 'POST',
    );
    await panel.locator('button[type="submit"]').click();
    const response = await signed;
    expect(response.status()).toBe(201);
    expect(await response.json()).toMatchObject({ lifecycle_state: 'closed' });
    // Cerrada sale de la bandeja: se vuelve a ella por su dirección.
    await page.goto(`/findings/${selected.closure}`);
    await expectSteps(page, selected.closure);
    await expectStep(page, 'closure');
    await expect(panel.locator('[data-part="signature"]')).toContainText('SST-SINTETICA-E2E');
    await expect(panel.locator('[data-part="reopen"]')).toBeVisible();
    await expect(panel.locator('button[type="submit"]')).toHaveCount(0);
    await panel.locator('[data-part="life_sheet"]').click();
    await expect(page).toHaveURL(new RegExp(`/findings/${selected.closure}/timeline$`));
    await page.locator('[data-part="to_observation"]').click();
    await expectSteps(page, selected.closure);
  });

  await test.step('incerrable con política real y fecha de revisión', async () => {
    await reopenFromInbox(page, selected.unclosable);
    await confirmFinding(
      page,
      selected.unclosable,
      'Coexistencia real documentada en el acceso de la zona sintética',
    );
    await reopenFromInbox(page, selected.unclosable);
    await commitAction(
      page,
      selected.unclosable,
      'Evaluar un resguardo fijo para el acceso de la zona sintética',
    );
    await reopenFromInbox(page, selected.unclosable);
    await expectStep(page, 'evidence');
    await page.locator('[data-part="cannot_close_open"]').click();
    await expect(page.getByRole('region', { name: 'Política de planta' })).toContainText(
      'Criterios sintéticos de hallazgos sin alternativa segura',
    );
    const declaration = page.getByRole('region', {
      name: 'No se puede cerrar todavía',
      exact: true,
    });
    await declaration
      .getByLabel('Alternativa evaluada (Obligatorio)', { exact: true })
      .fill('Resguardo fijo evaluado en el acceso de la zona sintética');
    await declaration.getByRole('button', { name: 'Siguiente', exact: true }).click();
    await declaration
      .getByLabel('Motivo de descarte (Obligatorio)', { exact: true })
      .fill('La geometría del acceso no permite instalar el resguardo fijo');
    await declaration.getByRole('button', { name: 'Siguiente', exact: true }).click();
    await declaration.getByRole('button', { name: 'Siguiente', exact: true }).click();
    await declaration
      .getByLabel('Fecha de la decisión', { exact: true })
      .fill(spanishDate(world.journeys.today));
    await declaration.getByRole('button', { name: 'Siguiente', exact: true }).click();
    await declaration
      .getByLabel('Medida compensatoria (Obligatorio)', { exact: true })
      .fill('Delimitar el acceso con una barrera física temporal en la zona');
    await declaration.getByRole('button', { name: 'Siguiente', exact: true }).click();
    await declaration
      .getByLabel('Fecha de revisión en la planta', { exact: true })
      .fill(spanishDate(world.journeys.review_date));
    await declaration.getByRole('button', { name: 'Firmar', exact: true }).click();
    await declaration.getByRole('button', { name: 'Siguiente', exact: true }).click();
    const declared = page.waitForResponse(
      (response) =>
        response.url().endsWith('/unclosable') && response.request().method() === 'POST',
    );
    await declaration.getByRole('button', { name: 'Enviar', exact: true }).click();
    const response = await declared;
    expect(response.status()).toBe(201);
    expect(await response.json()).toMatchObject({ lifecycle_state: 'unclosable' });
    // Declarada, en su paso están la medida y el día en que se vuelve a mirar.
    const read = page.locator('[data-part="unclosable_read"]');
    await expect(read).toContainText(
      'Delimitar el acceso con una barrera física temporal en la zona',
    );
    await expect(read.locator('dd time')).toHaveCount(1);
    await expect(read.locator('[data-part="unclosable_reopen"]')).toBeVisible();
    await expect(
      (await technical(page)).getByRole('region', {
        name: 'Historial de evidencia, cierres y declaraciones',
      }),
    ).toContainText('Declaración de hallazgo incerrable');
    await read.locator('[data-part="unclosable_review"]').click();
    await expect(page).toHaveURL(new RegExp(`/findings/${selected.unclosable}/loop/unclosable$`));
    await page.getByRole('button', { name: 'Consultar el expediente de cierre' }).click();
    await expect(
      page.getByRole('region', { name: 'Revisar una declaración', exact: true }),
    ).toBeVisible();
  });

  await test.step('causa raíz guardada en servidor y borrador del asistente marcado', async () => {
    const why = 'El acceso de la zona no dispone de un resguardo fijo compatible';
    await page.goto(`/findings/${selected.unclosable}/root-cause`);
    // Sin análisis en curso se inicia; si otro recorrido de este mundo dejó uno (a11y.spec), se
    // retoma: «Iniciar» solo aparece si no hay ninguno (VIG-363).
    const start = page.getByRole('button', { name: 'Iniciar el análisis de causa raíz' });
    const resume = page.getByRole('button', { name: 'Continuar el análisis', exact: true });
    await expect(start.or(resume)).toBeVisible();
    await ((await start.isVisible()) ? start : resume).click();
    await page.locator('textarea[name="why-1"]').fill(why);
    await page.getByRole('button', { name: 'Guardar este porqué en el servidor' }).click();
    await expect(page.getByText('Porqué guardado en el servidor.', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Pedir un borrador al asistente' }).click();
    await expect(
      page.getByText('Borrador del asistente, requiere revisión', { exact: true }),
    ).toBeVisible({ timeout: 120_000 });
    await expect(page.getByRole('heading', { name: 'Citas de evidencia' })).toBeVisible();
    await expect(
      page.getByRole('list', { name: 'Citas de evidencia' }).getByRole('listitem').first(),
    ).toBeVisible();
    await expect(page.getByRole('button', { name: /aceptar y cerrar/i })).toHaveCount(0);
    await page
      .getByRole('button', { name: 'Copiar el borrador a la causa raíz para editarlo' })
      .click();
    await expect(
      page.getByText('Borrador copiado al paso de causa raíz: revísalo y edítalo antes de firmar.'),
    ).toBeVisible();
    await page.getByRole('button', { name: 'Guardar sin terminar', exact: true }).click();
    await expect(
      page.getByText('Progreso guardado en el servidor.', { exact: true }),
    ).toBeVisible();
    // La firma del análisis queda deliberadamente humana, separada del borrador (P8). Las
    // notificaciones están en la cabecera (VIG-364), no en el menú agrupado del coordinador.
    await page
      .getByRole('banner')
      .getByRole('link', { name: /^Avisos/ })
      .click();
    const leave = page.getByRole('button', { name: 'Salir sin guardar', exact: true });
    await expect(leave).toBeVisible();
    await leave.click();
    await expect(page).toHaveURL(/\/notifications$/);
    // VIG-363 (hallazgo 21): al volver, el análisis guardado se retoma; no se crea otro.
    await page.goto(`/findings/${selected.unclosable}/root-cause`);
    const saved = page.getByRole('region', { name: 'Análisis en curso', exact: true });
    await expect(saved.locator('[data-part="summary-whys"] li')).toHaveText([why]);
    await expect(saved.locator('[data-part="draft-notice"]')).toHaveText(
      'Tienes un borrador del asistente para revisar: se muestra al continuar.',
    );
    await expect(start).toHaveCount(0);
    const starts: string[] = [];
    const countStart = (request: { method(): string; url(): string }) => {
      if (request.method() === 'POST' && request.url().endsWith('/root-cause-analyses'))
        starts.push(request.url());
    };
    page.on('request', countStart);
    await saved.getByRole('button', { name: 'Continuar el análisis', exact: true }).click();
    await expect(page.locator('textarea[name="why-1"]')).toHaveValue(why);
    await expect(
      page.getByText('Borrador del asistente, requiere revisión', { exact: true }),
    ).toBeVisible({ timeout: 120_000 });
    page.off('request', countStart);
    expect(starts).toEqual([]);
    await page
      .getByRole('banner')
      .getByRole('link', { name: /^Avisos/ })
      .click();
    await expect(page).toHaveURL(/\/notifications$/);
  });

  await test.step('notificación leída y cierre de sesión sin almacenamiento residual', async () => {
    // A-141, 7A: los avisos se leen abriéndolos. Los repetidos van juntos, en una fila que los enseña.
    const list = page.locator('[data-part="asks"], [data-part="know"]');
    const waiting = list.locator('li[data-read="false"]').first();
    await expect(waiting).toBeVisible();
    const group = waiting.locator('> button[data-part="group"]');
    if ((await group.count()) > 0) await group.click();
    const notice = list.locator('li[data-notice][data-read="false"]').first();
    const id = (await notice.getAttribute('data-notice')) ?? '';
    expect(id).not.toBe('');
    const marked = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/notifications/${id}/read`) &&
        response.request().method() === 'POST',
    );
    await notice.locator('[data-part="open"]').click();
    expect((await marked).status()).toBe(204);
    // Abrirlo lleva a su sitio; «atrás» vuelve a ese mismo aviso, ya leído.
    if (!page.url().endsWith('/notifications')) await page.goBack();
    await expect(page).toHaveURL(/\/notifications$/);
    await expect(list.locator(`li[data-notice="${id}"]`)).toHaveAttribute('data-read', 'true');
    await logout(page);
  });
});

// A-139, entrega 3: la Semana y el Mes caben a 360, 390 y 1366 px. Nada de lo que pintan es más ancho
// que la caja que lo recorta (la de desplazamiento propio, o la página), y la página no desborda.
test('la Semana y el Mes caben en el teléfono y en el portátil', async ({
  authenticatedPage: page,
}) => {
  test.setTimeout(180_000);
  // Una planta con los nombres de zona largos, como los de verdad: la lista mide lo que el más largo.
  await page.route('**/hierarchy', async (route) => {
    const response = await route.fetch();
    if (response.headers()['content-type']?.includes('json') !== true) {
      await route.fulfill({ response });
      return;
    }
    const body = (await response.json()) as { plants: { zones: { name: string }[] }[] };
    for (const plant of body.plants)
      for (const zone of plant.zones)
        zone.name = `${zone.name} del acceso lateral de alimentación de la línea sintética`;
    await route.fulfill({ response, json: body });
  });
  for (const width of [360, 390, 1366]) {
    await page.setViewportSize({ width, height: 900 });
    for (const view of ['semana', 'mes']) {
      await page.goto(`/metrics?v=${view}`);
      // Con más zonas de las que el resumen lee de una vez, la Semana o el Mes lo dicen: también cabe.
      await expect(
        page.locator('[data-part="period_days"], [data-part="too_many"]').first(),
      ).toBeVisible();
      await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
      const outside = await page.locator('[data-part="period"]').evaluate((root) => {
        const clips = (element: Element) => {
          const style = getComputedStyle(element);
          return style.overflowX === 'auto' || style.overflowX === 'hidden';
        };
        const found: string[] = [];
        for (const element of root.querySelectorAll('*')) {
          let box = element.parentElement;
          while (box && box !== root && !clips(box)) box = box.parentElement;
          const edge = (box ?? root).getBoundingClientRect().right;
          const right = element.getBoundingClientRect().right;
          if (right > edge + 1 && (box === null || box === root))
            found.push(
              `${element.tagName.toLowerCase()}.${element.className} (${String(right)} > ${String(edge)})`,
            );
        }
        return found;
      });
      expect(outside, `${view} a ${String(width)} px`).toEqual([]);
      await expectNoPageOverflow(page);
    }
  }
});
