/** ¿Trabaja la sesión como coordinador SST? El rol es el de su inicio (BR-APP-04, A-141). */
import { homeScreen, type NavigationPrincipal } from '@/app/navigation';

export function isCoordinator(principal: NavigationPrincipal | null): boolean {
  if (principal === null) return false;
  const home = homeScreen(principal.assignments, new Set(principal.effective_permissions));
  return home?.role === 'coordinator_sst';
}
