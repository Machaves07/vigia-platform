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
  logout,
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

  await test.step('de la bandeja a una dudosa: se responde en los mismos cuatro pasos', async () => {
    const reason = 'Coexistencia sintética confirmada al revisar las fotos de la detección';
    const panel = page.locator('[data-part="panel"]');
    await openInbox(page);
    // La suya: la de `untouched` la necesitan los recorridos que solo miran.
    const own = world.journeys.doubtful[browserName] ?? '';
    await page.locator(`tbody a[data-access="review_queue"][href*="${own}"]`).click();
    // No está en el día medido: se abre con su detalle, y la dirección lo dice.
    await expect(page).toHaveURL(/[?&]dudosa=1$/);
    await expectStep(page, 'answer');
    await expect(panel.locator('[data-part="doubt"]')).toContainText(
      'No suma tiempo de exposición',
    );
    await expect(
      page.locator('[data-part="no_photos"], [data-part="finding_photo"]').first(),
    ).toBeVisible();
    await expect(page.locator('[data-fact="exposure"]')).toHaveCount(0);
    await panel.locator('[data-answer="confirmed"]').click();
    await panel.locator('[data-help="other"]').click();
    await panel.locator('textarea[name="reason_text"]').fill(reason);
    const written = page.waitForResponse(
      (response) =>
        response.url().endsWith('/resolution') && response.request().method() === 'POST',
      { timeout: 60_000 },
    );
    await panel.locator('button[type="submit"]').click();
    expect((await written).status()).toBe(201);
    // Confirmada, sigue con su acción sin cambiar de pantalla, y su respuesta queda en el historial.
    await expectStep(page, 'action');
    await expect(page).toHaveURL(/[?&]dudosa=1$/);
    const resolution = (await technical(page)).getByRole('region', {
      name: 'Resolución de la cola de revisión',
    });
    await expect(resolution).toContainText(reason);
    await expect(resolution).toContainText('Coordinador SST');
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

  await test.step('control temporal: el caso sigue abierto y con su fecha, y la zona lo dice', async () => {
    const panel = page.locator('[data-part="panel"]');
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
    const owed = await panel.locator('[data-part="owed"]').textContent();
    await panel.locator('[data-part="control_open"]').click();
    const form = panel.locator('[data-part="control_form"]');
    await form.locator('[data-option="restricted_access"]').click();
    // Sin uno que funcione no hay nada que enviar.
    await form.locator('[data-option="no"]').click();
    await expect(form.locator('[data-part="unsafe"]')).toContainText('para la máquina');
    await expect(form.locator('button[type="submit"]')).toHaveCount(0);
    await form.locator('[data-option="yes"]').click();
    await form.locator('[data-option="machine_stop"]').click();
    const recorded = page.waitForResponse(
      (response) =>
        response.url().endsWith('/interim-controls') && response.request().method() === 'POST',
    );
    await form.locator('button[type="submit"]').click();
    const response = await recorded;
    expect(response.status()).toBe(201);
    expect(await response.json()).toMatchObject({ lifecycle_state: 'action_assigned' });
    await expect(panel.locator('[data-part="protects"]')).toContainText('Acceso restringido');
    await expectStep(page, 'evidence');
    await expect(panel.locator('[data-part="owed"]')).toHaveText(owed ?? '');
    // «Soluciones en curso» de su zona lo enseña, y de él se vuelve aquí.
    const zone = new URL(page.url()).searchParams.get('z') ?? '';
    await page.goto(`/zones/${zone}/solutions`);
    // La suya, por su identificador: los tres motores comparten el mundo y cada uno deja una igual.
    const solution = page
      .locator('[data-part="solution"]')
      .filter({ has: page.locator(`a[href$="ver=${selected.unclosable}"]`) });
    await expect(solution.locator('[data-part="protects"]')).toContainText('Acceso restringido');
    await solution.locator('[data-part="control"]').click();
    await expect(panel.locator('[data-part="control_form"]')).toBeVisible();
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
    await expect(page.locator('[data-part="asks"]')).toBeVisible();
    const others = page.locator('[data-part="asks"], [data-part="know"]');
    const own = page.locator('[data-part="own"]');
    // Los motores comparten el mundo: si otro ya leyó lo que pedía algo, quedan los de este recorrido.
    const left = (await others.locator('li[data-read="false"]').count()) > 0;
    const list = left ? others : own;
    if (!left) await own.locator('> summary').click();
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
    const opener = notice.locator('[data-part="open"]');
    const leads = (await opener.getAttribute('href')) !== null;
    await opener.click();
    expect((await marked).status()).toBe(204);
    // Abrirlo lleva a su sitio; «atrás» vuelve a ese mismo aviso, ya leído. Se espera al cambio: si la
    // pantalla aún se está trayendo, la dirección sigue siendo la de «Avisos».
    if (leads) {
      await expect(page).not.toHaveURL(/\/notifications$/);
      await page.goBack();
    }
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
