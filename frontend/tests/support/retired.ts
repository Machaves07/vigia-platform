/**
 * Compuertas sintéticas de `GET /zones/standing` para probar las zonas retiradas: una retirada
 * (montaje revocado), una en puesta en marcha (montaje aprobado y uso pendiente) y una en uso.
 */
import type { ZoneStanding } from '@/ports/zoneStanding';

export type Kind = 'retired' | 'commissioning' | 'in_use';

const GATES: Readonly<Record<Kind, Pick<ZoneStanding, 'mounting_status' | 'usage_status'>>> = {
  retired: { mounting_status: 'revoked', usage_status: 'approved' },
  commissioning: { mounting_status: 'approved', usage_status: 'pending' },
  in_use: { mounting_status: 'approved', usage_status: 'approved' },
};

export function standingOf(plant_id: string, zone_id: string, kind: Kind): ZoneStanding {
  const inUse = kind === 'in_use';
  return {
    plant_id,
    zone_id,
    in_use: inUse,
    not_in_use: kind === 'retired' ? 'mounting_not_approved' : inUse ? null : 'usage_not_approved',
    ...GATES[kind],
    mounting_decided_at: '2026-01-10T15:00:00.000Z',
    usage_decided_at: kind === 'commissioning' ? null : '2026-01-11T15:00:00.000Z',
    usage_basis: kind === 'commissioning' ? null : 'unrecorded',
    node_assigned: true,
    last_heartbeat_at: inUse ? '2026-03-11T14:59:00.000Z' : null,
    reporting: inUse,
    catalog_version: 1,
    scope_record: false,
    site_test_closed_at: null,
    site_test_repeat: false,
    agreement_approved_at: null,
  };
}
