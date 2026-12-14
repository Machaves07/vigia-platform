/**
 * SCR-13 · Métricas, exposición y resumen del gerente (U-04), VIG-316. Grupos: `metrics` y
 * `weekly` (resumen semanal, inicio del gerente de planta). Claves de §6: `executive_summary.read`,
 * `metrics.read` y `exposure.read`. Cada grupo tiene su entrada en el menú con el nombre de su
 * página (VIG-363): el resumen del gerente deja de ser solo una dirección. `process` (TASK-625) ya no
 * es una pantalla: su dirección lleva a Métricas, que tiene el minuto a minuto en el Día y los
 * indicadores por turno, día y mes en Mes (A-139).
 * `metrics` es el inicio del coordinador SST, con lo que le toca (A-141, BR-APP-04).
 */
import type { ScreenDescriptor } from '@/app/descriptor';

export const descriptor: ScreenDescriptor = {
  screen_id: 'SCR-13',
  title_text: 'navigation.scr13',
  route: '/metrics',
  required_permissions: ['executive_summary.read', 'metrics.read', 'exposure.read'],
  route_groups: [
    {
      id: 'metrics',
      paths: ['/metrics'],
      access: 'permission',
      required_permissions: ['metrics.read', 'exposure.read'],
      // Desde el inicio del coordinador se abren las observaciones y sus pasos.
      linked_screens: ['SCR-08', 'SCR-09'],
      menu: { title_text: 'navigation.menu.metrics' },
      load: () => import('./metrics'),
    },
    {
      id: 'weekly',
      paths: ['/metrics/weekly'],
      access: 'permission',
      required_permissions: ['executive_summary.read'],
      linked_screens: ['SCR-03', 'SCR-14'],
      menu: { title_text: 'navigation.menu.weekly' },
      load: () => import('./weekly'),
    },
    {
      id: 'process',
      paths: ['/metrics/process'],
      access: 'permission',
      required_permissions: ['metrics.read'],
      load: () => import('./process'),
    },
  ],
  sections: [
    { id: 'metrics', group: 'metrics', required_permissions: ['metrics.read'] },
    { id: 'exposure', group: 'metrics', required_permissions: ['exposure.read'] },
    { id: 'overdue', group: 'weekly', required_permissions: ['executive_summary.read'] },
    { id: 'weekly_metrics', group: 'weekly', required_permissions: ['metrics.read'] },
    { id: 'process', group: 'process', required_permissions: ['metrics.read'] },
  ],
  expected_roles: ['coordinator_sst', 'plant_manager'],
  backend_unit: 'U-04',
  home_for_roles: ['coordinator_sst', 'plant_manager'],
  home_group: 'weekly',
  home_group_for: { coordinator_sst: 'metrics' },
  device_classes: ['desktop'],
  // Clasificar desde el día reutiliza la clasificación de SCR-09 y sus avisos (A-139).
  texts_from: ['SCR-09'],
};
