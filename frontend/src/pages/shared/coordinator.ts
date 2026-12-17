import { homeScreen, type NavigationPrincipal } from '@/app/navigation';

/**
 * ¿Es **solo** coordinador SST? Con otro rol más, sus avisos también son los de ese otro (la
 * integridad del expediente, los accesos del proveedor): no se le puede filtrar ninguno.
 */
export function onlyCoordinator(principal: NavigationPrincipal | null): boolean {
  return (
    isCoordinator(principal) &&
    principal?.assignments.every(({ role }) => role === 'coordinator_sst') === true
  );
}

/** ¿Trabaja la sesión como coordinador SST? El rol es el de su inicio (BR-APP-04, A-141). */
export function isCoordinator(principal: NavigationPrincipal | null): boolean {
  if (principal === null) return false;
  const home = homeScreen(principal.assignments, new Set(principal.effective_permissions));
  return home?.role === 'coordinator_sst';
}

/** El coordinador que no instala: lee las compuertas, pero no las mueve (SCR-05). */
export const readsOnly = (principal: Parameters<typeof isCoordinator>[0]): boolean =>
  isCoordinator(principal) &&
  principal?.effective_permissions.includes('commissioning.run') !== true;
