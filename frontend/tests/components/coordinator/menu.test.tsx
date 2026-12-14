/**
 * El menú del coordinador SST (A-141; BR-APP-04, UI-07): cinco entradas con todas sus pantallas
 * dentro, una sola marcada, y ningún otro rol cambia. Cada regla, con su mutación por nombre.
 */
import { render, screen, waitFor, within } from '@testing-library/react';
import { useNavigate } from 'react-router';
import { act, useEffect, type ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { axe } from 'vitest-axe';

import {
  COORDINATOR_MENU,
  coordinatorEntries,
  entryAt,
  OBSERVATION,
  OUT_OF_MENU,
} from '@/app/coordinatorMenu';
import type { Role } from '@/app/descriptor';
import { buildNavigationMap } from '@/app/navigation';
import { beyondCoordinator, NavMenu, navItems } from '@/app/NavMenu';
import { SCREENS } from '@/app/screens';
import { text } from '@/texts';

import { effectivePermissions } from '../../generators';
import { world, workOf } from './support';

const FINDING = '/findings/0190a1b2-0000-7000-8000-000000000001';

function navigationOf(...roles: readonly Role[]) {
  return buildNavigationMap(
    {
      effective_permissions: effectivePermissions('customer_organization', [...roles]),
      assignments: roles.map((role) => ({ role })),
    },
    SCREENS,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('el inicio por rol (BR-APP-04)', () => {
  it.each([
    [['coordinator_sst'], '/metrics'],
    [['plant_manager'], '/metrics/weekly'],
    [['administrator'], '/fleet'],
    [['line_manager'], '/zones/monthly'],
    [['copasst'], '/transparency'],
    // Con varios roles manda el más operativo, como siempre.
    [['plant_manager', 'coordinator_sst'], '/metrics'],
  ] as const)('m_inicio_por_rol: %s empieza en %s', (roles, path) => {
    expect(navigationOf(...roles).home?.path).toBe(path);
  });
});

describe('las cinco entradas', () => {
  it('m_pantalla_perdida: todo lo que el coordinador tenía en el menú está dentro de una', () => {
    const items = navItems(navigationOf('coordinator_sst'), SCREENS).map(
      (item) => `${item.screen_id}:${item.group}`,
    );
    const inside = COORDINATOR_MENU.flatMap((entry) => entry.slots);
    const left = items.filter((slot) => !inside.includes(slot));
    // La cuenta y los avisos están en la cabecera; las otras dos salen a propósito.
    expect(left.sort()).toEqual([...OUT_OF_MENU, 'SCR-01:account', 'SCR-15:list'].sort());
    expect(beyondCoordinator(navItems(navigationOf('coordinator_sst'), SCREENS))).toEqual([]);
  });

  it('m_otro_rol_pierde: quien además administra conserva lo suyo en «Más»', () => {
    const navigation = navigationOf('coordinator_sst', 'administrator');
    const beyond = beyondCoordinator(navItems(navigation, SCREENS)).map((item) => item.path);
    for (const path of ['/admin/users', '/admin/hierarchy', '/fleet', '/admin/vocabulary'])
      expect(beyond).toContain(path);
    expect(beyond).toContain('/plants/:plant_id/admissions');
  });

  it('cada ruta que el coordinador abre tiene su entrada o está fuera a propósito', () => {
    const navigation = navigationOf('coordinator_sst');
    const outside = navigation.screens.flatMap((entry) =>
      entry.groups
        .filter((group) => group.visible)
        .map((group) => `${entry.screen_id}:${group.id}`)
        .filter(
          (slot) =>
            !OBSERVATION.includes(slot) &&
            !COORDINATOR_MENU.some((candidate) => candidate.slots.includes(slot)),
        ),
    );
    expect(outside.sort()).toEqual([
      'SCR-01:account',
      'SCR-01:hierarchy',
      'SCR-01:invitation',
      'SCR-01:login',
      'SCR-04:admissions',
      // Del instalador: la clave de la cámara en vivo también la abre.
      'SCR-06:session',
      'SCR-15:list',
      'SCR-15:preferences',
    ]);
  });
});

describe('una sola entrada marcada', () => {
  it.each([
    ['/', null, 'home'],
    ['/metrics', null, 'home'],
    ['/metrics/weekly', null, 'reports'],
    ['/pending', null, 'pending'],
    ['/findings', null, 'pending'],
    ['/findings/loops', null, 'pending'],
    ['/review-queue', null, 'pending'],
    ['/findings/closed', null, 'history'],
    ['/history', null, 'history'],
    ['/zones', null, 'zones'],
    ['/zones/abc/coverage', null, 'zones'],
    ['/zones/abc/catalog', null, 'zones'],
    ['/plants/abc/policy', null, 'zones'],
    ['/transparency/abc', null, 'zones'],
    ['/zones/monthly', null, 'reports'],
    ['/zones/abc/monthly/2026-03', null, 'reports'],
    ['/exports', null, 'reports'],
    ['/integrity', null, 'reports'],
    // Dentro de una observación, la entrada por la que se llegó.
    [FINDING, null, 'pending'],
    [`${FINDING}/loop/closure`, 'home', 'home'],
    [`${FINDING}/timeline`, 'history', 'history'],
    [`${FINDING}/classify`, 'zones', 'pending'],
    ['/notifications', 'home', null],
    ['/account', 'home', null],
  ] as const)('m_entrada_activa: %s viniendo de %s marca %s', (path, last, expected) => {
    expect(entryAt(path, SCREENS, last)).toBe(expected);
  });
});

const router: { navigate: (to: string, state?: unknown) => void } = { navigate: () => undefined };
function Router(): ReactNode {
  const navigate = useNavigate();
  useEffect(() => {
    router.navigate = (to, state) => void navigate(to, { state });
  }, [navigate]);
  return null;
}
const go = (to: string, state?: unknown) => {
  act(() => {
    router.navigate(to, state);
  });
};

/** El menú real sobre la sesión del inicio simulado. */
async function menu(path: string, options: Parameters<typeof world>[0] = {}) {
  const base = await world({ route: '/nada', ...options });
  base.unmount();
  const view = render(
    <>
      <NavMenu navigation={navigationOf(options.role ?? 'coordinator_sst')} screens={SCREENS} />
      <Router />
    </>,
    { wrapper: base.Wrapper },
  );
  go(path);
  return { ...view, asked: base.asked, cache: base.cache };
}

const marked = () =>
  screen
    .getAllByRole('link')
    .filter((link) => link.getAttribute('aria-current') === 'page')
    .map((link) => link.dataset.entry);

describe('el menú pintado', { timeout: 40_000 }, () => {
  it('cinco entradas con su frase, el número del servidor y una marcada también al entrar a una', async () => {
    const { container } = await menu('/history');
    const nav = screen.getByRole('navigation', { name: text('app_shell.nav.label') });
    const links = within(nav).getAllByRole('link');
    expect(links.map((link) => [link.dataset.entry, link.getAttribute('href')])).toEqual([
      ['home', '/metrics'],
      ['pending', '/pending'],
      ['zones', '/zones'],
      ['history', '/history'],
      ['reports', '/reports'],
    ]);
    for (const { title_text: title } of COORDINATOR_MENU)
      expect(nav.textContent).toContain(text(`${title}_hint`));
    await screen.findByRole('link', { name: /29 esperan algo de ti/ }, { timeout: 10_000 });
    expect(container.querySelector('[data-part="pending_count"]')?.getAttribute('data-value')).toBe(
      '29',
    );
    expect(marked()).toEqual(['history']);
    go(`${FINDING}/timeline`);
    expect(marked()).toEqual(['history']);
    go('/pending');
    go(FINDING);
    expect(marked()).toEqual(['pending']);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('m_salta_a_inicio: en una observación abierta desde una lista sigue marcada su entrada', async () => {
    await menu('/pending');
    go('/metrics?ver=una', { origin: { from: 'history' } });
    expect(marked()).toEqual(['history']);
    go(`${FINDING}/timeline`);
    expect(marked()).toEqual(['history']);
    // «Avisos» está en la cabecera: lo que pide un aviso es un pendiente, se viniera de donde se viniera.
    go('/reports');
    go('/notifications');
    expect(marked()).toEqual([]);
    go('/metrics?ver=una', { origin: { from: 'notices' } });
    expect(marked()).toEqual(['pending']);
    go(`${FINDING}/timeline`);
    expect(marked()).toEqual(['pending']);
    go('/metrics?ver=una');
    expect(marked()).toEqual(['home']);
  });

  it('m_cero_inventado: si no se pudo contar, o no hay nada, no hay número', async () => {
    for (const work of ['fails', workOf({ to_review: 0, without_action: 0 })] as const) {
      const { container, unmount, asked, cache } = await menu('/metrics', { work });
      await waitFor(() => {
        expect(asked.pending).toBeGreaterThan(0);
        expect(cache.client.isFetching()).toBe(0);
      });
      expect(container.querySelector('[data-part="pending_count"]')).toBeNull();
      unmount();
    }
  });

  it('m_barra_de_cinco: en el teléfono, abajo y las cinco, sin «Menú»', async () => {
    vi.stubGlobal('matchMedia', () => ({
      matches: true,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }));
    const { container } = await menu('/zones');
    const nav = screen.getByRole('navigation');
    expect(within(nav).getAllByRole('link')).toHaveLength(5);
    expect(within(nav).queryByRole('button')).toBeNull();
    expect(marked()).toEqual(['zones']);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('m_otros_roles: el gerente conserva su menú por grupos', async () => {
    await menu('/metrics/weekly', { role: 'plant_manager' });
    expect(document.querySelector('[data-entry]')).toBeNull();
    expect(
      [...document.querySelectorAll('[data-section]')].map((each) =>
        each.getAttribute('data-section'),
      ),
    ).toEqual(['summary', 'tracking', 'providers', 'more']);
  });
});

describe('con menos permisos', () => {
  it('m_entrada_sin_permiso: una entrada que no se puede abrir no aparece', () => {
    const navigation = buildNavigationMap(
      {
        effective_permissions: ['metrics.read', 'findings.read'],
        assignments: [{ role: 'coordinator_sst' }],
      },
      SCREENS,
    );
    expect(coordinatorEntries(navigation)?.map((entry) => entry.id)).toEqual([
      'home',
      'pending',
      'history',
    ]);
    expect(coordinatorEntries(navigationOf('plant_manager'))).toBeNull();
  });
});
