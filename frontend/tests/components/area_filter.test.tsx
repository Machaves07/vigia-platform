/**
 * `AreaFilter` (TASK-622; V3.10): el área se traduce a **las zonas actuales del área** y se envía
 * como `zone_id` en la bandeja y el histórico de SCR-08 y en la solicitud de exportación de SCR-14;
 * la URL conserva el área (`?area=`). MSW con datos sintéticos: dos zonas de nombre casi igual en
 * áreas distintas («Zona Azul Pope» en Fabricación y «Zona Azul Pope 2» en Bodega).
 *
 * Mutación con nombre que estas pruebas detectan (ver el PR): `m_filtro_por_nombre` (filtrar por el
 * texto del nombre de zona en lugar de por `zone.area_id`): la zona de Bodega entraría en el filtro
 * de Fabricación.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { useLocation } from 'react-router';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import { areaChoices, zonesOfArea } from '@/components/AreaFilter/AreaFilter';
import History from '@/pages/scr08/history';
import Inbox from '@/pages/scr08/inbox';
import { RequestForm } from '@/pages/scr14/RequestForm';
import type { Plant } from '@/ports/scr08Findings';
import { text } from '@/texts';
import { server } from '../msw/server';
import { fixture, page, plant, PLANT, zone } from './scr08/support';

const WAIT = { timeout: 10_000 };
const FAB = '0190a1b2-5555-7000-8000-000000000001';
const BODEGA = '0190a1b2-5555-7000-8000-000000000002';
const RETIRED = '0190a1b2-5555-7000-8000-000000000003';

function zones() {
  return {
    blue: { ...zone(1), name: 'Zona Azul Pope', area_id: FAB },
    red: { ...zone(2), name: 'Zona Roja Pope Peligro', area_id: FAB },
    // Nombre casi igual en otra área: un filtro por nombre la confundiría.
    other: { ...zone(3), name: 'Zona Azul Pope 2', area_id: BODEGA },
    loose: { ...zone(4), name: 'Zona sin área', area_id: null },
  };
}

function plantWithAreas(): Plant {
  const z = zones();
  return {
    ...plant([z.blue, z.red, z.other, z.loose]),
    areas: [
      { area_id: FAB, plant_id: PLANT, code: 'FAB', name: 'Fabricación', status: 'active' },
      { area_id: BODEGA, plant_id: PLANT, code: 'BOD', name: 'Bodega', status: 'active' },
      { area_id: RETIRED, plant_id: PLANT, code: 'OLD', name: 'Antigua', status: 'retired' },
    ],
  };
}

/** La URL del enrutador, para comprobar que conserva el filtro. */
function LocationProbe() {
  const location = useLocation();
  return <output data-part="location">{location.search}</output>;
}

function search(container: HTMLElement): string | null | undefined {
  return container.querySelector('[data-part="location"]')?.textContent;
}

function captured(path: string): URL[] {
  const requests: URL[] = [];
  server.use(
    http.get(`http://localhost${path}`, ({ request }) => {
      const url = new URL(request.url);
      requests.push(url);
      return HttpResponse.json(
        path === '/loop/findings' ? page() : { items: [], partitions: [], next_cursor: null },
      );
    }),
  );
  return requests;
}

describe('AreaFilter (TASK-622)', { timeout: 60_000 }, () => {
  it('las áreas se traducen a sus zonas actuales, nunca por el nombre', () => {
    const plants = [plantWithAreas()];
    const z = zones();
    expect(zonesOfArea(plants, FAB)).toEqual([z.blue.zone_id, z.red.zone_id]);
    expect(zonesOfArea(plants, BODEGA)).toEqual([z.other.zone_id]);
    // Solo áreas vigentes con alguna zona.
    expect(areaChoices(plants).map((choice) => choice.areaId)).toEqual([FAB, BODEGA]);
  });

  it('bandeja: «Fabricación» pide solo sus zonas actuales, la URL lo conserva y quitarlo vuelve a todo (m_filtro_por_nombre)', async () => {
    const { Wrapper } = await fixture({ path: '/findings', plants: [plantWithAreas()] });
    const requests = captured('/loop/findings');
    const view = render(
      <>
        <Inbox />
        <LocationProbe />
      </>,
      { wrapper: Wrapper },
    );
    const area = await screen.findByRole('combobox', { name: text('area_filter.label') }, WAIT);
    await waitFor(() => {
      expect(requests).toHaveLength(1);
    }, WAIT);
    expect(requests[0]?.searchParams.getAll('zone_id')).toEqual([]);
    fireEvent.change(area, { target: { value: FAB } });
    fireEvent.submit(screen.getByRole('form', { name: text('scr08.inbox.filters') }));
    await waitFor(() => {
      expect(requests).toHaveLength(2);
    }, WAIT);
    const z = zones();
    expect(requests[1]?.searchParams.getAll('zone_id')).toEqual([z.blue.zone_id, z.red.zone_id]);
    expect(search(view.container)).toBe(`?area=${FAB}`);
    // Quitar el filtro vuelve a todo.
    fireEvent.change(area, { target: { value: '' } });
    fireEvent.submit(screen.getByRole('form', { name: text('scr08.inbox.filters') }));
    await waitFor(() => {
      expect(search(view.container)).toBe('');
    }, WAIT);
    // Vuelve a la consulta sin filtro (la caché de la pantalla puede servirla sin otra petición):
    // ninguna petición posterior lleva zonas.
    expect(requests.slice(2).every((url) => url.searchParams.getAll('zone_id').length === 0)).toBe(
      true,
    );
    expect(
      screen.getByRole<HTMLSelectElement>('combobox', { name: text('area_filter.label') }).value,
    ).toBe('');
  });

  it('bandeja: al abrir con ?area= en la URL, el filtro ya se aplica', async () => {
    const { Wrapper } = await fixture({
      path: `/findings?area=${BODEGA}`,
      plants: [plantWithAreas()],
    });
    const requests = captured('/loop/findings');
    render(<Inbox />, { wrapper: Wrapper });
    await waitFor(() => {
      expect(requests).toHaveLength(1);
    }, WAIT);
    expect(requests[0]?.searchParams.getAll('zone_id')).toEqual([zones().other.zone_id]);
    expect(
      screen.getByRole<HTMLSelectElement>('combobox', { name: text('area_filter.label') }).value,
    ).toBe(BODEGA);
  });

  it('el selector de zona agrupa las zonas por su área', async () => {
    const { Wrapper } = await fixture({ path: '/findings', plants: [plantWithAreas()] });
    captured('/loop/findings');
    render(<Inbox />, { wrapper: Wrapper });
    const select = await screen.findByRole('combobox', { name: text('scr08.inbox.zone') }, WAIT);
    await waitFor(() => {
      expect(select.querySelectorAll('optgroup')).toHaveLength(3);
    }, WAIT);
    expect([...select.querySelectorAll('optgroup')].map((group) => group.label)).toEqual([
      'Fabricación',
      'Bodega',
      text('area_filter.no_area'),
    ]);
  });

  it('histórico: el área llega como sus zonas y la URL la conserva', async () => {
    const { Wrapper } = await fixture({
      path: '/findings/history',
      plants: [plantWithAreas()],
      permissions: ['findings.read'],
    });
    const requests = captured('/loop/closed-findings');
    const view = render(
      <>
        <History />
        <LocationProbe />
      </>,
      { wrapper: Wrapper },
    );
    const area = await screen.findByRole('combobox', { name: text('area_filter.label') }, WAIT);
    fireEvent.change(area, { target: { value: BODEGA } });
    fireEvent.submit(screen.getByRole('search'));
    await waitFor(() => {
      expect(requests.at(-1)?.searchParams.getAll('zone_id')).toEqual([zones().other.zone_id]);
    }, WAIT);
    expect(search(view.container)).toBe(`?area=${BODEGA}`);
  });

  it('exportaciones: elegir el área marca sus zonas actuales de la planta', async () => {
    const { Wrapper } = await fixture({ path: '/exports', plants: [plantWithAreas()] });
    render(
      <RequestForm
        plants={[plantWithAreas()]}
        scope="sintético"
        concession={null}
        onRequested={() => undefined}
      />,
      { wrapper: Wrapper },
    );
    fireEvent.change(screen.getByLabelText(text('scr14.plant')), { target: { value: PLANT } });
    const zonesBox = screen.getByRole('group', { name: text('scr14.zones') });
    fireEvent.change(within(zonesBox).getByRole('combobox', { name: text('area_filter.label') }), {
      target: { value: FAB },
    });
    const checked = (name: string) =>
      within(zonesBox).getByRole<HTMLInputElement>('checkbox', { name }).checked;
    expect(checked('Zona Azul Pope')).toBe(true);
    expect(checked('Zona Roja Pope Peligro')).toBe(true);
    expect(checked('Zona Azul Pope 2')).toBe(false);
    expect(checked('Zona sin área')).toBe(false);
  });

  it('accesibilidad: axe sin violaciones en el filtro de la bandeja', async () => {
    const { Wrapper } = await fixture({ path: '/findings', plants: [plantWithAreas()] });
    captured('/loop/findings');
    const view = render(<Inbox />, { wrapper: Wrapper });
    await screen.findByRole('combobox', { name: text('area_filter.label') }, WAIT);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('bandeja: con zona y área a la vez, prevalece la zona elegida', async () => {
    const { Wrapper } = await fixture({ path: '/findings', plants: [plantWithAreas()] });
    const requests = captured('/loop/findings');
    render(<Inbox />, { wrapper: Wrapper });
    const area = await screen.findByRole('combobox', { name: text('area_filter.label') }, WAIT);
    await waitFor(() => {
      expect(requests).toHaveLength(1);
    }, WAIT);
    const z = zones();
    fireEvent.change(area, { target: { value: BODEGA } });
    fireEvent.change(screen.getByRole('combobox', { name: text('scr08.inbox.zone') }), {
      target: { value: z.blue.zone_id },
    });
    fireEvent.submit(screen.getByRole('form', { name: text('scr08.inbox.filters') }));
    await waitFor(() => {
      expect(requests).toHaveLength(2);
    }, WAIT);
    expect(requests[1]?.searchParams.getAll('zone_id')).toEqual([z.blue.zone_id]);
  });

  it('histórico: abrir con ?area= de un área sin zonas actuales muestra vacío sin traer todo', async () => {
    const empty: Plant = {
      ...plantWithAreas(),
      zones: [zones().loose],
    };
    const { Wrapper } = await fixture({
      path: `/findings/history?area=${FAB}`,
      plants: [empty],
      permissions: ['findings.read'],
    });
    const requests = captured('/loop/closed-findings');
    render(<History />, { wrapper: Wrapper });
    expect(await screen.findByText(text('area_filter.empty_area'), {}, WAIT)).toBeDefined();
    expect(requests).toEqual([]);
  });

  it('histórico: abrir con ?area= aplica el filtro de sus zonas actuales', async () => {
    const { Wrapper } = await fixture({
      path: `/findings/history?area=${FAB}`,
      plants: [plantWithAreas()],
      permissions: ['findings.read'],
    });
    const requests = captured('/loop/closed-findings');
    render(<History />, { wrapper: Wrapper });
    const z = zones();
    await waitFor(() => {
      expect(requests).toHaveLength(1);
    }, WAIT);
    expect(requests[0]?.searchParams.getAll('zone_id')).toEqual([z.blue.zone_id, z.red.zone_id]);
  });

  it('con varias plantas, los grupos del selector de zona dicen «Planta · Área»', async () => {
    const second: Plant = {
      ...plantWithAreas(),
      plant_id: '0190a1b2-0000-7000-8000-000000000002',
      name: 'Planta dos',
      zones: [{ ...zone(9), plant_id: '0190a1b2-0000-7000-8000-000000000002', area_id: null }],
      areas: [],
    };
    const { Wrapper } = await fixture({ path: '/findings', plants: [plantWithAreas(), second] });
    captured('/loop/findings');
    render(<Inbox />, { wrapper: Wrapper });
    const select = await screen.findByRole('combobox', { name: text('scr08.inbox.zone') }, WAIT);
    await waitFor(() => {
      expect(select.querySelectorAll('optgroup')).toHaveLength(3);
    }, WAIT);
    expect([...select.querySelectorAll('optgroup')].map((group) => group.label)).toEqual([
      'Planta sintética · Fabricación',
      'Planta sintética · Bodega',
      text('area_filter.no_area'),
    ]);
  });
});
