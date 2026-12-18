/**
 * A-143 · Lo que seguía abierto al cerrar el mes: los casos con control temporal se cuentan dentro de
 * los abiertos y de los vencidos, y lo que un paquete de antes no trae no se dice como cero.
 */
import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { PackageView } from '@/pages/scr12/package/PackageView';
import { OverdueView } from '@/pages/scr13/Views';
import type { MonthlyPackage } from '@/ports/scr12Monthly';
import { overdueData } from '../scr13/support';

const SUMMARY: MonthlyPackage['findings_summary'] = {
  received: 8,
  classified: 7,
  confirmed: 5,
  discarded: 2,
  closed: 3,
  overdue: 1,
  unclosable: 0,
  reopened: 0,
  open_at_end: 4,
  open_with_interim_control: 2,
  overdue_at_end: 1,
  overdue_with_interim_control: 1,
};

function counts(changes: Partial<MonthlyPackage['findings_summary']> = {}) {
  const data: MonthlyPackage = {
    package_id: '0190a1b2-2222-7000-8000-000000000101',
    zone_id: '0190a1b2-1111-7000-8000-000000000101',
    period: '2026-02',
    state: 'sealed',
    generated_at: '2026-03-02T12:00:00.000Z',
    findings_summary: { ...SUMMARY, ...changes },
    recurrence_summary: [],
    coverage_summary: [],
    commitments_from_previous_period: [],
    audit_sample_id: null,
    record_id: '0190a1b2-4444-7000-8000-000000000101',
  };
  const { container, unmount } = render(<PackageView data={data} timeZone="America/Bogota" />);
  const found: Record<string, string> = {};
  for (const each of container.querySelectorAll<HTMLElement>('[data-count]'))
    found[each.dataset.count ?? ''] = each.querySelector('dd')?.textContent ?? '';
  unmount();
  return found;
}

describe('el paquete del mes', () => {
  it('dice cuántos seguían abiertos y cuántos de ellos tenían un control temporal', () => {
    const said = counts();
    expect(said.open_at_end).toBe('4');
    expect(said.open_with_interim_control).toBe('2');
    expect(said.overdue_at_end).toBe('1');
    expect(said.overdue_with_interim_control).toBe('1');
    expect(said).not.toHaveProperty('unclosable');
  });

  it('m_cero_inventado: uno de antes no lo trae, y no se dice como cero', () => {
    const said = counts({
      open_at_end: null,
      open_with_interim_control: null,
      overdue_at_end: null,
      overdue_with_interim_control: null,
      unclosable: 1,
    });
    expect(Object.keys(said).filter((key) => /at_end|interim/u.test(key))).toEqual([]);
    // Una declaración de antes se sigue contando.
    expect(said.unclosable).toBe('1');
  });
});

describe('los vencidos del gerente', () => {
  it('m_aparte: el control se cuenta dentro, y la revisión atrasada se destaca', () => {
    const data = overdueData();
    const [zone] = data.zones;
    if (zone === undefined) throw new Error('falta la zona');
    const view = (late_reviews: number) =>
      render(
        <OverdueView
          data={{ ...data, zones: [{ ...zone, with_control_count: 1 }], late_reviews }}
          zoneName="Zona sintética"
        />,
      ).container;
    const late = view(1);
    expect(late.querySelector('[data-part="with_control"]')?.textContent).toBe('1');
    expect(late.querySelector('[data-part="late_reviews"]')?.textContent).toContain('1 control');
    expect(view(0).querySelector('[data-part="late_reviews"]')).toBeNull();
  });
});
