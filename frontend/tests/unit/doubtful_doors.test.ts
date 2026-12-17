/**
 * 7E (O-99) · Desde el historial y la hoja de vida, una dudosa vuelve a sus cuatro pasos y la dirección
 * dice que no está en el día medido; las demás, como estaban.
 */
import { describe, expect, it } from 'vitest';

import { recordTarget } from '@/pages/scr08/record/target';
import { stepsLink } from '@/pages/scr08/timeline/LifeSheet';
import type { ClosedFinding } from '@/ports/scr08History';
import type { FindingTimeline } from '@/ports/scr08Timeline';

const ID = '0190a1b2-2222-7000-8000-000000000501';
const ZONE = '0190a1b2-0000-7000-8000-000000000031';
const STEPS = `/metrics?z=${ZONE}&d=2026-03-10&ver=${ID}`;
const KINDS = [
  ['detection', `${STEPS}&dudosa=1`],
  ['finding', STEPS],
] as const;

describe('7E · las puertas a una dudosa ya respondida', () => {
  it.each(KINDS)('m_dudosa_en_el_historial: «%s»', (subject_kind, to) => {
    const item = { finding_state_id: ID, zone_id: ZONE, subject_kind } as ClosedFinding;
    const row = { item, day: '2026-03-10', time: '08:20', timeZone: 'America/Bogota' };
    expect(recordTarget(row as never, ['metrics.read'], 't=excluded').to).toBe(to);
    expect(recordTarget(row as never, [], 't=excluded').to).toBe(`/findings/${ID}`);
  });

  it.each(KINDS)('m_dudosa_en_la_hoja: «%s»', (subject_kind, to) => {
    const timeline = {
      finding_state_id: ID,
      zone_id: ZONE,
      subject_kind,
      occurred_at: '2026-03-10T13:20:00.000Z',
    } as FindingTimeline;
    expect(stepsLink(timeline, 'America/Bogota')).toBe(to);
  });
});
