/**
 * Las zonas retiradas no se ofrecen (pedido del dueño): en los selectores y los resúmenes solo
 * salen las zonas reales. Nada se borra: el expediente, la exportación y el verificador las siguen
 * cubriendo, y las pantallas de administración e instalación las muestran todas.
 *
 * **Retirada** es una zona que se sacó del servicio a propósito, dicho por sus compuertas
 * (`GET /zones/standing`): el montaje revocado, o el uso revocado sin montaje aprobado. No lo es una
 * zona en puesta en marcha (montaje aprobado y uso pendiente) ni una nueva aún sin montar. Nunca se
 * deduce del nombre ni del código de la zona.
 *
 * La zona que pide la dirección (un enlace a una observación, a un filtro) no se aparta aunque esté
 * retirada: se enseña con su nombre y la marca «(retirada)».
 *
 * Si no se sabe (sin `catalog.read` o la lectura falló), no se aparta ninguna: antes una zona de
 * más que una real escondida.
 */
import type { ZoneStanding } from '@/ports/zoneStanding';
import { text } from '@/texts';

interface Zoned {
  readonly zone_id: string;
  readonly name?: string;
}
interface Planted {
  readonly zones: readonly Zoned[];
}

/** Se retiró: montaje revocado, o uso revocado sin montaje aprobado. */
export function isRetired(zone: Pick<ZoneStanding, 'mounting_status' | 'usage_status'>): boolean {
  return (
    zone.mounting_status === 'revoked' ||
    (zone.usage_status === 'revoked' && zone.mounting_status !== 'approved')
  );
}

/** Las zonas retiradas de una lectura de `GET /zones/standing`. */
export function retiredIds(standings: readonly ZoneStanding[]): ReadonlySet<string> {
  return new Set(standings.filter(isRetired).map((zone) => zone.zone_id));
}

/** «Nombre (retirada)». */
export function retiredName(name: string): string {
  return text('common.retired_zone').replace('{name}', name);
}

/** Las que se apartan: las retiradas, menos la que pide la dirección. */
export function hiddenOf(retired: ReadonlySet<string>, keep: string | null): ReadonlySet<string> {
  if (keep === null || !retired.has(keep)) return retired;
  return new Set([...retired].filter((id) => id !== keep));
}

/**
 * Las plantas sin sus zonas retiradas, salvo `keep`, que queda marcada; las mismas si no hay nada
 * que apartar ni marcar.
 */
export function withoutRetired<P extends Planted>(
  plants: readonly P[],
  retired: ReadonlySet<string>,
  keep: string | null = null,
): readonly P[] {
  const hidden = hiddenOf(retired, keep);
  const marked = keep !== null && retired.has(keep);
  if (!marked && !plants.some((plant) => plant.zones.some((zone) => hidden.has(zone.zone_id))))
    return plants;
  return plants.map((plant) => ({
    ...plant,
    zones: plant.zones
      .filter((zone) => !hidden.has(zone.zone_id))
      .map((zone) =>
        marked && zone.zone_id === keep && zone.name !== undefined
          ? { ...zone, name: retiredName(zone.name) }
          : zone,
      ),
  }));
}
