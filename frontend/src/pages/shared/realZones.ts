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
 * Si no se sabe (sin `catalog.read` o la lectura falló), no se aparta ninguna: antes una zona de
 * más que una real escondida.
 */
import type { ZoneStanding } from '@/ports/zoneStanding';

interface Zoned {
  readonly zone_id: string;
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

/** Las plantas sin sus zonas retiradas; las mismas si no hay ninguna. */
export function withoutRetired<P extends Planted>(
  plants: readonly P[],
  retired: ReadonlySet<string>,
): readonly P[] {
  if (!plants.some((plant) => plant.zones.some((zone) => retired.has(zone.zone_id)))) return plants;
  return plants.map((plant) => ({
    ...plant,
    zones: plant.zones.filter((zone) => !retired.has(zone.zone_id)),
  }));
}
