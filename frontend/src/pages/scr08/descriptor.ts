/**
 * SCR-08 · Bandeja y detalle de hallazgo con semáforo; etiquetas (U-04; U-02). Grupos: `home` e
 * `inbox` (VIG-312), `detail` y `labels` (VIG-327). El detalle lleva `finding_state_id` (nota de
 * `frontend-components.md` §6). `home` es la dirección del inicio que había: lleva a cada sesión al
 * suyo (A-141). `pending` y `record` son «Pendientes» e «Historial» del menú del coordinador. La cola es visible con `findings.read` (diferencia 1 del PR #197).
 * `timeline` (TASK-585) es la ficha de vida de un hallazgo: va por `finding_state_id`, así
 * que no tiene entrada de menú (el menú solo elige zona o planta); se llega desde el detalle.
 * `history` (TASK-586, O-11) es el histórico de lo cerrado: los hallazgos cerrados y descartados,
 * aparte de la bandeja; tiene entrada de menú y se llega también desde la bandeja.
 */
import type { ScreenDescriptor } from '@/app/descriptor';

export const descriptor: ScreenDescriptor = {
  screen_id: 'SCR-08',
  title_text: 'navigation.scr08',
  route: '/findings',
  required_permissions: ['findings.read', 'evidence.read', 'labels.read', 'coverage.read'],
  route_groups: [
    {
      id: 'home',
      paths: ['/home'],
      access: 'permission',
      required_permissions: ['findings.read', 'coverage.read'],
      home_only: true,
      load: () => import('./home'),
    },
    {
      id: 'pending',
      paths: ['/pending'],
      access: 'permission',
      required_permissions: ['findings.read'],
      for_role: 'coordinator_sst',
      load: () => import('./pending'),
    },
    {
      id: 'record',
      paths: ['/history'],
      access: 'permission',
      required_permissions: ['findings.read'],
      for_role: 'coordinator_sst',
      load: () => import('./record'),
    },
    {
      // «Soluciones en curso» de la zona elegida (A-143): se llega desde «Zonas».
      id: 'solutions',
      paths: ['/zones/:zone_id/solutions'],
      access: 'permission',
      required_permissions: ['findings.read'],
      for_role: 'coordinator_sst',
      load: () => import('./solutions'),
    },
    {
      id: 'inbox',
      paths: ['/findings'],
      access: 'permission',
      required_permissions: ['findings.read'],
      menu: { title_text: 'navigation.menu.findings' },
      load: () => import('./inbox'),
    },
    {
      id: 'loops',
      paths: ['/findings/loops'],
      access: 'permission',
      required_permissions: ['findings.read'],
      menu: { title_text: 'navigation.menu.loops' },
      load: () => import('./loops'),
    },
    {
      id: 'history',
      paths: ['/findings/closed'],
      access: 'permission',
      required_permissions: ['findings.read'],
      menu: { title_text: 'navigation.menu.history' },
      load: () => import('./history'),
    },
    {
      id: 'labels',
      paths: ['/findings/labels'],
      access: 'permission',
      required_permissions: ['labels.read'],
      load: () => import('./labels'),
    },
    {
      id: 'detail',
      paths: ['/findings/:finding_state_id'],
      access: 'permission',
      required_permissions: ['findings.read', 'evidence.read'],
      load: () => import('./detail'),
    },
    {
      id: 'timeline',
      paths: ['/findings/:finding_state_id/timeline'],
      access: 'permission',
      required_permissions: ['findings.read'],
      load: () => import('./timeline'),
    },
  ],
  sections: [
    { id: 'pending', group: 'pending', required_permissions: ['findings.read'] },
    { id: 'solutions', group: 'solutions', required_permissions: ['findings.read'] },
    { id: 'inbox', group: 'inbox', required_permissions: ['findings.read'] },
    { id: 'finding', group: 'detail', required_permissions: ['findings.read'] },
    { id: 'clips', group: 'detail', required_permissions: ['evidence.read'] },
    { id: 'coverage_at', group: 'detail', required_permissions: ['coverage.read'] },
    { id: 'labels', group: 'labels', required_permissions: ['labels.read'] },
    { id: 'timeline', group: 'timeline', required_permissions: ['findings.read'] },
    { id: 'history', group: 'history', required_permissions: ['findings.read'] },
  ],
  expected_roles: ['coordinator_sst'],
  backend_unit: 'U-04',
  home_for_roles: [],
  home_group: null,
  device_classes: ['desktop'],
  // «Pendientes» e «Historial» (A-141) dicen las cosas como el día de la zona (SCR-13) y abren lo que
  // se registró en la observación (SCR-09).
  texts_from: ['SCR-09', 'SCR-13'],
};
