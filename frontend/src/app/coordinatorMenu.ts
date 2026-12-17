/**
 * El menú del coordinador SST (A-141; BR-APP-04, UI-07): cinco entradas, cada una con una frase que
 * dice qué hay dentro. Solo cambia la presentación de ese rol: los permisos son los de siempre
 * (BR-APP-01) y ninguna ruta deja de existir.
 *
 * - Cada entrada tiene su dirección y su grupo de rutas (`slot`). La entrega que construya la
 *   pantalla de un grupo sustituye `src/pages/scrNN/<grupo>/index.tsx`: el menú no se toca.
 * - `slots` son las pantallas que quedan dentro de la entrada, y de ahí sale cuál se marca.
 * - `OUT_OF_MENU` sale del menú de quien solo es coordinador. Si además tiene otro rol con entradas
 *   propias, esas entradas (y estas) van aparte, en «Más»: nadie pierde una pantalla.
 * - Dentro de una observación se marca la entrada por la que se llegó; si no se sabe, «Pendientes».
 */
import { matchPath } from 'react-router';

import type { ScreenDescriptor } from './descriptor';
import type { NavigationMap } from './navigation';

export type CoordinatorEntryId = 'home' | 'pending' | 'zones' | 'history' | 'reports';

export interface CoordinatorEntry {
  readonly id: CoordinatorEntryId;
  /** Clave del catálogo con el nombre; la de la frase termina en `_hint`. */
  readonly title_text: string;
  readonly path: string;
  /** El grupo de rutas de la entrada, como `pantalla:grupo`. */
  readonly slot: string;
  /** Las pantallas que quedan dentro. */
  readonly slots: readonly string[];
}

export const COORDINATOR_MENU: readonly CoordinatorEntry[] = [
  {
    id: 'home',
    title_text: 'coordinator.menu.home',
    path: '/metrics',
    slot: 'SCR-13:metrics',
    slots: ['SCR-13:metrics', 'SCR-08:home'],
  },
  {
    id: 'pending',
    title_text: 'coordinator.menu.pending',
    path: '/pending',
    slot: 'SCR-08:pending',
    slots: ['SCR-08:pending', 'SCR-08:inbox', 'SCR-08:loops', 'SCR-08:labels', 'SCR-10:queue'],
  },
  {
    id: 'zones',
    title_text: 'coordinator.menu.zones',
    path: '/zones',
    slot: 'SCR-03:zones',
    slots: [
      'SCR-03:zones',
      'SCR-03:coverage',
      'SCR-04:catalog',
      'SCR-08:solutions',
      'SCR-05:gates',
      'SCR-05:policy',
      'SCR-16:entry',
      'SCR-16:zone',
    ],
  },
  {
    id: 'history',
    title_text: 'coordinator.menu.history',
    path: '/history',
    slot: 'SCR-08:record',
    slots: ['SCR-08:record', 'SCR-08:history'],
  },
  {
    id: 'reports',
    title_text: 'coordinator.menu.reports',
    path: '/reports',
    slot: 'SCR-12:reports',
    slots: [
      'SCR-12:reports',
      'SCR-12:month',
      'SCR-12:entry',
      'SCR-12:package',
      'SCR-13:weekly',
      'SCR-13:process',
      'SCR-14:exports',
      'SCR-03:integrity',
    ],
  },
];

/** Salen del menú del coordinador (A-141): son decisiones del administrador. */
export const OUT_OF_MENU: readonly string[] = ['SCR-01:hierarchy', 'SCR-04:admissions'];

/** Una observación y sus pasos: se llega desde varias entradas. */
export const OBSERVATION: readonly string[] = [
  'SCR-08:detail',
  'SCR-08:timeline',
  'SCR-09:classify',
  'SCR-09:loop',
  'SCR-09:loop/closure',
  'SCR-09:loop/unclosable',
  'SCR-09:loop/reopening',
  'SCR-11:root_cause',
];

/** Las cinco entradas de la sesión, o `null` si su inicio no es el del coordinador. */
export function coordinatorEntries(navigation: NavigationMap): readonly CoordinatorEntry[] | null {
  if (navigation.home?.role !== 'coordinator_sst') return null;
  const visible = new Set(
    navigation.screens.flatMap((screen) =>
      screen.groups
        .filter((group) => screen.visible && group.visible)
        .map((group) => `${screen.screen_id}:${group.id}`),
    ),
  );
  const entries = COORDINATOR_MENU.filter((entry) => visible.has(entry.slot));
  return entries.length === 0 ? null : entries;
}

/** El grupo de rutas de `pathname`, como `pantalla:grupo`: entre varios, el más literal. */
function slotAt(pathname: string, screens: readonly ScreenDescriptor[]): string | null {
  const found = screens.flatMap((screen) =>
    screen.route_groups.flatMap((group) =>
      group.paths
        .filter((path) => matchPath(path, pathname) !== null)
        .map((path) => ({
          slot: `${screen.screen_id}:${group.id}`,
          parameters: path.split(':').length,
        })),
    ),
  );
  return found.sort((a, b) => a.parameters - b.parameters)[0]?.slot ?? null;
}

/**
 * La única entrada marcada en `pathname`: la suya o, dentro de una observación, `last` (la última en
 * que se estuvo). `null` fuera de las cinco: la cuenta y los avisos están en la cabecera.
 */
export function entryAt(
  pathname: string,
  screens: readonly ScreenDescriptor[],
  last: CoordinatorEntryId | null,
): CoordinatorEntryId | null {
  if (pathname === '/') return 'home';
  const slot = slotAt(pathname, screens);
  if (slot === null) return null;
  if (OBSERVATION.includes(slot)) return last === 'home' || last === 'history' ? last : 'pending';
  return COORDINATOR_MENU.find((entry) => entry.slots.includes(slot))?.id ?? null;
}
