/**
 * Las zonas retiradas (`realZones.ts`) de `GET /zones/standing`, con la misma caché que «Zonas»: una
 * sola petición para todas las pantallas abiertas.
 *
 * - `useRetiredZones()`: cuáles son; vacío mientras no se sabe, sin `catalog.read` o si la lectura
 *   falló (fallo abierto: antes una zona de más que una real escondida).
 * - `useRealZones(query, { keep })`: una lectura de `GET /hierarchy` sin ellas, para los selectores
 *   y los resúmenes. `keep` es la zona que pide la dirección: se enseña aunque esté retirada, con su
 *   marca. Mientras no se sabe cuáles son, la jerarquía sigue «cargando»: así ninguna pantalla elige
 *   por defecto una zona retirada antes de saberlo. `full` es la jerarquía con todas, para nombrar lo
 *   que ya existe de una zona retirada; `retired`, las que se apartaron.
 */
import { useMemo } from 'react';

import type { ScreenQueryResult } from '@/state/query/useScreenQuery';

import { hiddenOf, retiredIds, withoutRetired } from './realZones';
import { useZoneStanding } from './useZoneStanding';

interface WithPlants {
  readonly plants: readonly {
    readonly zones: readonly { readonly zone_id: string; readonly name?: string }[];
  }[];
}

export interface RealZones<T> extends ScreenQueryResult<T> {
  /** La jerarquía completa, con las retiradas. */
  readonly full: T | undefined;
  /** Las zonas retiradas que se apartaron (no la que pide la dirección); vacío si no se sabe. */
  readonly retired: ReadonlySet<string>;
}

interface Options {
  /** La zona que pide la dirección: no se aparta. */
  readonly keep?: string | null;
  /** `false`: no se pide nada todavía (el menú cerrado). */
  readonly enabled?: boolean;
}

const NONE: ReadonlySet<string> = new Set();

export function useRetiredZones(enabled = true) {
  const standing = useZoneStanding(enabled);
  // Si falla volver a leer, vale lo que ya se sabía.
  const known = standing.data;
  const retired = useMemo(
    () => (Array.isArray(known?.zones) ? retiredIds(known.zones) : NONE),
    [known],
  );
  /** Se puede saber y aún no se sabe. */
  const waiting = standing.allowed && enabled && known === undefined && standing.error === null;
  return { retired, waiting, standing };
}

export function useRealZones<T extends WithPlants>(
  query: ScreenQueryResult<T>,
  { keep = null, enabled = true }: Options = {},
): RealZones<T> {
  const { retired: all, waiting, standing } = useRetiredZones(enabled);
  const retired = useMemo(() => hiddenOf(all, keep), [all, keep]);
  const full = query.data;
  const data = useMemo(() => {
    if (full === undefined || waiting) return undefined;
    const plants = withoutRetired(full.plants, all, keep);
    return plants === full.plants ? full : { ...full, plants };
  }, [full, waiting, all, keep]);
  return {
    ...query,
    data,
    full,
    retired,
    status: waiting && query.status === 'success' ? 'pending' : query.status,
    isFetching: query.isFetching || (waiting && standing.isFetching),
    refresh: async () => {
      await Promise.all([query.refresh(), standing.allowed ? standing.refresh() : undefined]);
    },
  };
}
