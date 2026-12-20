/**
 * Los días de retraso que se enseñan cuentan desde el último día del plazo (O-106): si venció el 7, el
 * 9 lleva 2 días, como dice «Soluciones en curso». El servidor da uno menos (`overdue_days`).
 */
import { render } from '@testing-library/react';
import { expect, it } from 'vitest';

import { StatusChip } from '@/components/StatusChip/StatusChip';

it.each([
  [0, 'Vencida hace 1 día'],
  [1, 'Vencida hace 2 días'],
])('m_dia_de_menos: con %i del servidor dice «%s»', (overdueDays, said) => {
  const { container } = render(<StatusChip state="overdue" overdueDays={overdueDays} />);
  expect(container.textContent).toContain(said);
});
