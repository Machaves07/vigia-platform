/**
 * SCR-06 · Consola de comisionamiento y walk-test (U-03; token U-02), escritorio y tableta.
 * Grupos: `session` y `matrix` (VIG-310), `occlusion`, `close` y `record` (segunda tarea de la
 * pantalla) y `episodes` (TASK-574, A-112): los episodios de la sombra con su foto difuminada,
 * solo con `commissioning.run` (la instaladora bajo concesión; QF10, BR-GOB-30). La entrada
 * canónica es `session`.
 */
import type { ScreenDescriptor } from '@/app/descriptor';

export const descriptor: ScreenDescriptor = {
  screen_id: 'SCR-06',
  title_text: 'navigation.scr06',
  route: '/zones/:zone_id/commissioning',
  required_permissions: ['commissioning.run', 'live_view.open'],
  route_groups: [
    {
      id: 'session',
      paths: ['/zones/:zone_id/commissioning'],
      access: 'permission',
      required_permissions: ['commissioning.run', 'live_view.open'],
      load: () => import('./session'),
    },
    {
      id: 'matrix',
      paths: ['/zones/:zone_id/commissioning/matrix'],
      access: 'permission',
      required_permissions: ['commissioning.run'],
      load: () => import('./matrix'),
    },
    {
      id: 'occlusion',
      paths: ['/zones/:zone_id/commissioning/occlusion'],
      access: 'permission',
      required_permissions: ['commissioning.run'],
      load: () => import('./occlusion'),
    },
    {
      id: 'close',
      paths: ['/zones/:zone_id/commissioning/close'],
      access: 'permission',
      required_permissions: ['commissioning.run'],
      load: () => import('./close'),
    },
    {
      id: 'record',
      paths: ['/zones/:zone_id/commissioning/records/:record_id'],
      access: 'permission',
      required_permissions: ['commissioning.run'],
      load: () => import('./record'),
    },
    {
      id: 'episodes',
      paths: [
        '/zones/:zone_id/commissioning/episodes',
        '/zones/:zone_id/commissioning/episodes/:photo_id',
      ],
      access: 'permission',
      required_permissions: ['commissioning.run'],
      menu: { title_text: 'navigation.menu.episodes', select: 'zone_id' },
      load: () => import('./episodes'),
    },
  ],
  sections: [
    { id: 'walk_test', group: 'session', required_permissions: ['commissioning.run'] },
    { id: 'live_view', group: 'session', required_permissions: ['live_view.open'] },
  ],
  expected_roles: ['provider_installer'],
  backend_unit: 'U-03',
  home_for_roles: [],
  home_group: null,
  // La vista en vivo se dice con los textos de la transparencia (SCR-16).
  texts_from: ['SCR-16'],
  device_classes: ['desktop', 'tablet'],
};
