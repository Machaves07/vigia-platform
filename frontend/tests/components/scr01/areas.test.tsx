/**
 * «Plantas y zonas» con áreas (TASK-622; API de TASK-620): planta → área → zona, crear y retirar
 * áreas, asignar la zona a su área, renombrar planta y zona, y la zona nueva con su área. MSW con
 * un servidor de jerarquía sintético que cambia con cada operación: el árbol refleja cada cambio sin
 * recargar la página (relee `GET /hierarchy`). Las comprobaciones van por `data-part`, clave de
 * texto y textos exactos del catálogo.
 *
 * Mutaciones con nombre que estas pruebas detectan (ver el PR):
 * - `m_zona_sin_area` (el formulario envía la zona sin área en una planta con áreas): «zona nueva»;
 * - `m_botones_sin_permiso` (los formularios de cambio sin `hierarchy.manage`): «permisos».
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import Page from '@/pages/scr01/hierarchy';
import type { Area, Hierarchy } from '@/ports/scr01Hierarchy';
import { text } from '@/texts';
import { server as msw } from '../../msw/server';
import { hierarchy, PLANT, renderAdmin, WAIT, ZONE } from './hierarchySupport';

const ZONE_POPE = '0190a1b2-1111-7000-8000-000000000622';
const AREA = '0190a1b2-5555-7000-8000-000000000622';
const OTHER_AREA = '0190a1b2-5555-7000-8000-000000000623';

interface Calls {
  readonly method: string;
  readonly path: string;
  readonly body: unknown;
}

/** Un servidor de jerarquía sintético: cada escritura cambia el estado que devuelve `GET /hierarchy`. */
function platform(initialAreas: Area[] = []) {
  const state: Hierarchy = hierarchy();
  const [plant] = state.plants;
  if (plant === undefined) throw new Error('Sin planta sintética.');
  plant.zones.push({
    zone_id: ZONE_POPE,
    plant_id: PLANT,
    code: 'Z-POPE',
    name: 'Fabricación · POPE',
    node_id: null,
  });
  plant.areas.push(...initialAreas);
  const calls: Calls[] = [];
  let reads = 0;
  const record = async (request: Request, path: string) => {
    const body: unknown = await request.json();
    calls.push({ method: request.method, path, body });
    return body as Record<string, unknown>;
  };
  msw.use(
    http.post('http://localhost/plants/:plantId/areas', async ({ request }) => {
      const body = await record(request, '/plants/:plantId/areas');
      const area: Area = {
        area_id: AREA,
        plant_id: PLANT,
        code: String(body.code),
        name: String(body.name),
        status: 'active',
      };
      plant.areas.push(area);
      return HttpResponse.json(area, { status: 201 });
    }),
    http.patch('http://localhost/areas/:areaId', async ({ request, params }) => {
      const body = await record(request, `/areas/${String(params.areaId)}`);
      const area = plant.areas.find((item) => item.area_id === params.areaId);
      if (area === undefined) return HttpResponse.json({}, { status: 404 });
      if (typeof body.name === 'string') area.name = body.name;
      if (body.status === 'retired') area.status = 'retired';
      return HttpResponse.json(area);
    }),
    http.put('http://localhost/zones/:zoneId/area', async ({ request, params }) => {
      const body = await record(request, `/zones/${String(params.zoneId)}/area`);
      const zone = plant.zones.find((item) => item.zone_id === params.zoneId);
      if (zone === undefined) return HttpResponse.json({}, { status: 404 });
      zone.area_id = String(body.area_id);
      return HttpResponse.json(zone);
    }),
    http.patch('http://localhost/zones/:zoneId', async ({ request, params }) => {
      const body = await record(request, `/zones/${String(params.zoneId)}`);
      const zone = plant.zones.find((item) => item.zone_id === params.zoneId);
      if (zone === undefined) return HttpResponse.json({}, { status: 404 });
      zone.name = String(body.name);
      return HttpResponse.json(zone);
    }),
    http.patch('http://localhost/plants/:plantId', async ({ request }) => {
      const body = await record(request, '/plants/:plantId');
      plant.name = String(body.name);
      // PlantSummaryView: sin zonas ni áreas.
      return HttpResponse.json({
        plant_id: plant.plant_id,
        code: plant.code,
        name: plant.name,
        country: plant.country,
        data_region: plant.data_region,
        timezone: plant.timezone,
        status: plant.status,
      });
    }),
    http.post('http://localhost/plants/:plantId/zones', async ({ request }) => {
      const body = await record(request, '/plants/:plantId/zones');
      const zone = {
        zone_id: '0190a1b2-1111-7000-8000-000000000999',
        plant_id: PLANT,
        code: String(body.code),
        name: String(body.name),
        node_id: null,
        area_id: typeof body.area_id === 'string' ? body.area_id : null,
      };
      plant.zones.push(zone);
      return HttpResponse.json(zone, { status: 201 });
    }),
  );
  return {
    calls,
    reads: () => reads,
    /** Para `renderAdmin`: cada lectura de `GET /hierarchy` devuelve el estado actual. */
    read: (): Hierarchy => {
      reads += 1;
      return structuredClone(state);
    },
  };
}

async function ready(source: { read: () => Hierarchy }, permissions?: readonly string[]) {
  const view = await renderAdmin(<Page />, {
    hierarchy: source.read,
    ...(permissions === undefined ? {} : { permissions }),
  });
  await screen.findByRole('heading', { name: 'PLANTA-SINT — Planta sintética' }, WAIT);
  return view;
}

function acknowledgement(container: HTMLElement): Element | null {
  return container.querySelector('[data-part="acknowledgement"]');
}

async function ack(container: HTMLElement, key: string, content: string): Promise<void> {
  await waitFor(() => {
    const region = acknowledgement(container);
    expect(region?.getAttribute('data-text-key')).toBe(key);
    expect(region?.textContent).toBe(content);
  }, WAIT);
}

function areaItem(container: HTMLElement, areaId: string): HTMLElement {
  const item = container.querySelector<HTMLElement>(`[data-part="area"][data-area-id="${areaId}"]`);
  if (item === null) throw new Error(`Sin el área ${areaId}.`);
  return item;
}

function zoneItem(container: HTMLElement, zoneId: string): HTMLElement {
  const item = container.querySelector<HTMLElement>(`[data-part="zone"][data-zone-id="${zoneId}"]`);
  if (item === null) throw new Error(`Sin la zona ${zoneId}.`);
  return item;
}

function fill(form: HTMLElement, label: string, value: string): void {
  fireEvent.change(within(form).getByRole('textbox', { name: label }), { target: { value } });
}

describe('SCR-01 áreas (TASK-622)', { timeout: 60_000 }, () => {
  it('alta y renombre: crea «Fabricación», asigna dos zonas, renombra zona y planta, con acuse y sin recargar', async () => {
    const server = platform();
    const view = await ready(server);
    const { container } = view;
    // Sin áreas: la lista de siempre, sin selectores.
    expect(container.querySelector('[data-part="area_tree"]')).toBeNull();
    const create = screen.getByRole('form', { name: text('scr01_hierarchy.create_area') });
    fill(create, text('scr01_hierarchy.code'), 'FAB');
    fill(create, text('scr01_hierarchy.name'), 'Fabricación');
    fireEvent.submit(create);
    await ack(
      container,
      'scr01_hierarchy.ack.area_created',
      `${text('scr01_hierarchy.ack.area_created')}: “Fabricación”`,
    );
    await waitFor(() => {
      expect(within(areaItem(container, AREA)).getByRole('heading', { level: 4 }).textContent).toBe(
        'FAB — Fabricación',
      );
    }, WAIT);
    // Las dos zonas, a Fabricación.
    for (const zoneId of [ZONE, ZONE_POPE]) {
      const form = within(zoneItem(container, zoneId)).getByRole('form', {
        name: new RegExp(`^${text('scr01_hierarchy.assign_area')} `, 'u'),
      });
      fireEvent.change(
        within(form).getByRole('combobox', { name: text('scr01_hierarchy.area_id') }),
        {
          target: { value: AREA },
        },
      );
      fireEvent.submit(form);
      await waitFor(() => {
        expect(
          areaItem(container, AREA).querySelector(`[data-zone-id="${zoneId}"]`),
        ).not.toBeNull();
      }, WAIT);
    }
    await ack(
      container,
      'scr01_hierarchy.ack.zone_assigned',
      `${text('scr01_hierarchy.ack.zone_assigned')}: “Fabricación · POPE” → “Fabricación”`,
    );
    expect(areaItem(container, '').querySelector('[data-part="zone"]')).toBeNull();
    // Renombrar la zona: solo el nombre, el código no cambia.
    const renameZone = within(zoneItem(container, ZONE_POPE)).getByRole('form', {
      name: `${text('scr01_hierarchy.rename_zone')} Z-POPE`,
    });
    expect(renameZone.querySelector('[data-part="fixed_code"]')?.textContent).toBe('Z-POPE');
    fill(renameZone, text('scr01_hierarchy.name'), 'Zona Azul Pope');
    fireEvent.submit(renameZone);
    await ack(
      container,
      'scr01_hierarchy.ack.zone_renamed',
      `${text('scr01_hierarchy.ack.zone_renamed')}: “Fabricación · POPE” → “Zona Azul Pope”`,
    );
    await screen.findByText('Z-POPE — Zona Azul Pope', {}, WAIT);
    // Renombrar la planta: la respuesta no trae zonas ni áreas y el árbol las conserva.
    const renamePlant = screen.getByRole('form', {
      name: `${text('scr01_hierarchy.rename_plant')} PLANTA-SINT`,
    });
    fill(renamePlant, text('scr01_hierarchy.name'), 'Planta Pope');
    fireEvent.submit(renamePlant);
    await ack(
      container,
      'scr01_hierarchy.ack.plant_renamed',
      `${text('scr01_hierarchy.ack.plant_renamed')}: “Planta sintética” → “Planta Pope”`,
    );
    await screen.findByRole('heading', { name: 'PLANTA-SINT — Planta Pope' }, WAIT);
    expect(areaItem(container, AREA).querySelectorAll('[data-part="zone"]')).toHaveLength(2);
    expect(server.calls).toEqual([
      {
        method: 'POST',
        path: '/plants/:plantId/areas',
        body: { code: 'FAB', name: 'Fabricación' },
      },
      { method: 'PUT', path: `/zones/${ZONE}/area`, body: { area_id: AREA } },
      { method: 'PUT', path: `/zones/${ZONE_POPE}/area`, body: { area_id: AREA } },
      { method: 'PATCH', path: `/zones/${ZONE_POPE}`, body: { name: 'Zona Azul Pope' } },
      { method: 'PATCH', path: '/plants/:plantId', body: { name: 'Planta Pope' } },
    ]);
    // Una lectura inicial y una por operación: nunca una recarga de la página.
    expect(server.reads()).toBe(6);
  });

  it('zona nueva con área: en una planta con áreas no se envía sin área (m_zona_sin_area)', async () => {
    const server = platform([
      { area_id: AREA, plant_id: PLANT, code: 'FAB', name: 'Fabricación', status: 'active' },
      { area_id: OTHER_AREA, plant_id: PLANT, code: 'OLD', name: 'Antigua', status: 'retired' },
    ]);
    const { container } = await ready(server);
    const form = screen.getByRole('form', { name: text('scr01_hierarchy.create_zone') });
    fill(form, text('scr01_hierarchy.code'), 'Z-ROJA');
    fill(form, text('scr01_hierarchy.name'), 'Zona Roja Pope Peligro');
    fireEvent.submit(form);
    await act(async () => {
      await Promise.resolve();
    });
    const select = within(form).getByRole('combobox', { name: text('scr01_hierarchy.area_id') });
    expect(select.getAttribute('aria-invalid')).toBe('true');
    expect(
      document.getElementById(select.getAttribute('aria-describedby') ?? '')?.textContent,
    ).toBe(text('validation.required'));
    expect(server.calls).toEqual([]);
    // Solo áreas vigentes: la retirada no se ofrece.
    expect([...select.querySelectorAll('option')].map((option) => option.value)).toEqual([
      '',
      AREA,
    ]);
    // En vivo: al elegir el área el aviso desaparece.
    fireEvent.change(select, { target: { value: AREA } });
    expect(select.getAttribute('aria-invalid')).toBe('false');
    fireEvent.submit(form);
    await ack(
      container,
      'scr01_hierarchy.ack.zone_created',
      `${text('scr01_hierarchy.ack.zone_created')}: “Zona Roja Pope Peligro”`,
    );
    expect(server.calls).toEqual([
      {
        method: 'POST',
        path: '/plants/:plantId/zones',
        body: { code: 'Z-ROJA', name: 'Zona Roja Pope Peligro', area_id: AREA },
      },
    ]);
    // El área retirada se muestra marcada y sin acciones.
    const retired = areaItem(container, OTHER_AREA);
    expect(retired.querySelector('[data-part="area_retired"]')?.getAttribute('data-text-key')).toBe(
      'scr01_hierarchy.area_retired',
    );
    expect(retired.querySelector('[data-part="area_actions"]')).toBeNull();
  });

  it('retirar un área pide confirmación y envía solo el estado', async () => {
    const server = platform([
      { area_id: AREA, plant_id: PLANT, code: 'FAB', name: 'Fabricación', status: 'active' },
    ]);
    const { container } = await ready(server);
    const area = areaItem(container, AREA);
    fireEvent.click(
      within(area).getByRole('button', { name: text('scr01_hierarchy.retire_area') }),
    );
    expect(
      area.querySelector('[data-text-key="scr01_hierarchy.retire_area_confirm"]'),
    ).not.toBeNull();
    expect(server.calls).toEqual([]);
    fireEvent.click(
      within(area).getByRole('button', { name: text('scr01_hierarchy.retire_area_confirmed') }),
    );
    await ack(
      container,
      'scr01_hierarchy.ack.area_retired',
      `${text('scr01_hierarchy.ack.area_retired')}: “Fabricación”`,
    );
    expect(server.calls).toEqual([
      { method: 'PATCH', path: `/areas/${AREA}`, body: { status: 'retired' } },
    ]);
    await waitFor(() => {
      expect(areaItem(container, AREA).getAttribute('data-status')).toBe('retired');
    }, WAIT);
  });

  it('permisos: sin hierarchy.manage no aparece ningún formulario de cambio (m_botones_sin_permiso)', async () => {
    const server = platform([
      { area_id: AREA, plant_id: PLANT, code: 'FAB', name: 'Fabricación', status: 'active' },
    ]);
    const { container } = await ready(server, ['hierarchy.read']);
    expect(container.querySelector('[data-part="area_tree"]')).not.toBeNull();
    expect(container.querySelectorAll('form')).toHaveLength(0);
    for (const key of [
      'scr01_hierarchy.create_zone',
      'scr01_hierarchy.create_area',
      'scr01_hierarchy.create_plant',
      'scr01_hierarchy.retire_area',
      'scr01_hierarchy.assign_area',
      'scr01_hierarchy.rename_zone',
      'scr01_hierarchy.rename_plant',
    ])
      expect(screen.queryByRole('button', { name: text(key) })).toBeNull();
  });

  it('accesibilidad: axe sin violaciones en el árbol y los formularios', async () => {
    const server = platform([
      { area_id: AREA, plant_id: PLANT, code: 'FAB', name: 'Fabricación', status: 'active' },
      { area_id: OTHER_AREA, plant_id: PLANT, code: 'OLD', name: 'Antigua', status: 'retired' },
    ]);
    const { container } = await ready(server);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('asignar área: el formulario de la zona no ofrece un área retirada', async () => {
    const server = platform([
      { area_id: AREA, plant_id: PLANT, code: 'FAB', name: 'Fabricación', status: 'active' },
      { area_id: OTHER_AREA, plant_id: PLANT, code: 'OLD', name: 'Antigua', status: 'retired' },
    ]);
    const { container } = await ready(server);
    const form = within(zoneItem(container, ZONE)).getByRole('form', {
      name: `${text('scr01_hierarchy.assign_area')} Z-SINT`,
    });
    const select = within(form).getByRole('combobox', { name: text('scr01_hierarchy.area_id') });
    expect([...select.querySelectorAll('option')].map((option) => option.value)).toEqual([
      '',
      AREA,
    ]);
  });
});
