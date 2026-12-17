/** El plazo se dice por su último día (A-141): `due_at` es la medianoche siguiente, no un día más. */
import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { DueDay } from '@/components/DueDay/DueDay';
import { dueDayOf } from '@/components/DueDay/lastMoment';
import { StatusChip } from '@/components/StatusChip/StatusChip';
import { lastDay } from '@/pages/scr08/observations/rows';
import { text } from '@/texts';

/** Las 00:00 del 23 en Bogotá: el plazo es hasta el final del 22. */
const DUE = '2026-12-23T05:00:00.000Z';

describe('el último día del plazo', () => {
  it.each([
    ['America/Bogota', '2027-01-08T05:00:00.000Z'],
    ['UTC', '2027-01-08T00:00:00.000Z'],
    ['Pacific/Kiritimati', '2027-01-07T10:00:00.000Z'],
    ['America/St_Johns', '2027-01-08T03:30:00.000Z'],
  ])('m_un_dia_de_mas: todas las pantallas dicen el mismo día, en %s', (timeZone, dueAt) => {
    const { container } = render(<DueDay dueAt={dueAt} timeZone={timeZone} zone="header" />);
    expect(container.textContent).toBe('07/01/2027');
    expect(dueDayOf(dueAt, timeZone)).toBe('2027-01-07');
    expect(lastDay(dueAt, timeZone)).toBe('jueves 7 de enero');
  });

  it.each([
    [DUE, 'America/Bogota', '22/12/2026'],
    // El cambio de año y de mes también.
    ['2027-01-01T05:00:00.000Z', 'America/Bogota', '31/12/2026'],
    ['2026-12-23T00:00:00.000Z', 'UTC', '22/12/2026'],
  ])('m_un_dia_de_mas: %s en %s se lee %s, sin hora', (dueAt, timeZone, day) => {
    const { container } = render(<DueDay dueAt={dueAt} timeZone={timeZone} zone="header" />);
    expect(container.textContent).toBe(day);
  });

  it('un plazo ilegible se dice, nunca se inventa', () => {
    const { container } = render(<DueDay dueAt="ayer" timeZone="America/Bogota" />);
    expect(container.textContent).toBe(text('components_status.timestamp.unavailable'));
  });

  it.each([
    ['2026-12-22T15:00:00.000Z', text('status_chip.due_today')],
    ['2026-12-21T15:00:00.000Z', `${text('status_chip.due_in')} dentro de 1 día`],
    ['2026-12-20T15:00:00.000Z', `${text('status_chip.due_in')} dentro de 2 días`],
  ])('m_vence_manana: a las %s el estado dice «%s», como la fecha', (now, caption) => {
    const { container } = render(
      <StatusChip state="action_assigned" dueAt={DUE} now={Date.parse(now)} />,
    );
    expect(container.textContent).toContain(caption);
  });
});
