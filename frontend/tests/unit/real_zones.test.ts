/**
 * Zonas retiradas (pedido del dueño): cuáles son, dicho por sus compuertas, y que se apartan sin tocar
 * las demás. Datos sintéticos: una retirada, una en puesta en marcha, una en uso y una nueva.
 */
import { describe, expect, it } from 'vitest';

import { isRetired, retiredIds, withoutRetired } from '@/pages/shared/realZones';
import type { ZoneStanding } from '@/ports/zoneStanding';

const PLANT = '0190a1b2-0000-7000-8000-0000000000a1';
const RETIRED = '0190a1b2-0000-7000-8000-0000000000a2';
const COMMISSIONING = '0190a1b2-0000-7000-8000-0000000000a3';
const IN_USE = '0190a1b2-0000-7000-8000-0000000000a4';
const NEW = '0190a1b2-0000-7000-8000-0000000000a5';

type Gates = Pick<ZoneStanding, 'mounting_status' | 'usage_status'>;

function standing(zone_id: string, gates: Gates): ZoneStanding {
  const inUse = gates.mounting_status === 'approved' && gates.usage_status === 'approved';
  return {
    plant_id: PLANT,
    zone_id,
    in_use: inUse,
    not_in_use: inUse ? null : 'usage_not_approved',
    ...gates,
    mounting_decided_at: null,
    usage_decided_at: null,
    usage_basis: null,
    node_assigned: true,
    last_heartbeat_at: null,
    reporting: false,
    catalog_version: null,
    scope_record: false,
    site_test_closed_at: null,
    site_test_repeat: false,
    agreement_approved_at: null,
  };
}

const STANDINGS = [
  standing(RETIRED, { mounting_status: 'revoked', usage_status: 'approved' }),
  standing(COMMISSIONING, { mounting_status: 'approved', usage_status: 'pending' }),
  standing(IN_USE, { mounting_status: 'approved', usage_status: 'approved' }),
  standing(NEW, { mounting_status: 'pending', usage_status: 'pending' }),
];

function plantOf(...ids: string[]) {
  return { plant_id: PLANT, zones: ids.map((zone_id) => ({ zone_id, name: zone_id })) };
}

describe('zonas retiradas', () => {
  it('retirada es el montaje revocado, o el uso revocado sin montaje aprobado', () => {
    expect(isRetired({ mounting_status: 'revoked', usage_status: 'approved' })).toBe(true);
    expect(isRetired({ mounting_status: 'revoked', usage_status: 'revoked' })).toBe(true);
    expect(isRetired({ mounting_status: 'revoked', usage_status: 'pending' })).toBe(true);
    expect(isRetired({ mounting_status: 'pending', usage_status: 'revoked' })).toBe(true);
  });

  it('no lo es la que está en puesta en marcha, en uso, nueva o con solo el acuerdo revocado', () => {
    // Puesta en marcha: montaje aprobado y uso pendiente.
    expect(isRetired({ mounting_status: 'approved', usage_status: 'pending' })).toBe(false);
    expect(isRetired({ mounting_status: 'approved', usage_status: 'approved' })).toBe(false);
    // Nueva, aún sin montar.
    expect(isRetired({ mounting_status: 'pending', usage_status: 'pending' })).toBe(false);
    // Sin acuerdo de uso, sus hallazgos siguen a la vista a propósito (P9).
    expect(isRetired({ mounting_status: 'approved', usage_status: 'revoked' })).toBe(false);
  });

  it('de la lectura de compuertas solo salen las retiradas', () => {
    expect([...retiredIds(STANDINGS)]).toEqual([RETIRED]);
    expect(retiredIds([]).size).toBe(0);
  });

  it('aparta solo las retiradas y conserva el orden y las plantas', () => {
    const plants = [plantOf(RETIRED, COMMISSIONING, IN_USE, NEW), plantOf()];
    const shown = withoutRetired(plants, retiredIds(STANDINGS));
    expect(shown.map((plant) => plant.zones.map((zone) => zone.zone_id))).toEqual([
      [COMMISSIONING, IN_USE, NEW],
      [],
    ]);
    // Nada se borra: la jerarquía de entrada sigue entera.
    expect(plants[0]?.zones).toHaveLength(4);
  });

  it('sin retiradas, o sin saber cuáles son, devuelve las mismas plantas', () => {
    const plants = [plantOf(COMMISSIONING, IN_USE)];
    expect(withoutRetired(plants, retiredIds(STANDINGS))).toBe(plants);
    expect(withoutRetired(plants, new Set())).toBe(plants);
  });
});
