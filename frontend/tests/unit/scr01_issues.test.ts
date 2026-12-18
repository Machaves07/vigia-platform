/**
 * Los formularios de días de la administración marcan todo lo que falla a la vez: un campo vacío no
 * tapa a otro fuera de rango (revisión del 423).
 */
import { expect, it } from 'vitest';

import { concessionLimits, settingsIssues } from '@/ports/scr01Hierarchy';
import { loadBodies } from '@/ports/validation';

it('m_uno_tapa_al_otro: un campo vacío y otro fuera de rango se marcan a la vez', async () => {
  await loadBodies();
  const { max } = concessionLimits.concession_default_days;
  const issues = settingsIssues({
    concession_max_days: Number.NaN,
    concession_default_days: max + 1,
  });
  expect(issues.map(({ field }) => field)).toEqual([
    'concession_max_days',
    'concession_default_days',
  ]);
  expect(issues[0]?.key).toBe('validation.type');
});
