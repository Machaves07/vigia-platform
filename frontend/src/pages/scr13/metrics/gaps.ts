/** Los días y los minutos sin dato de una zona en un periodo (A-139). */
import type { MeasuredSummaryZone } from '@/ports/scr13Measured';

/** Por debajo de esta parte de minutos con dato, el total no se compara con otro periodo. */
const PARTIAL = 0.9;

/** `null` si no falta nada que cambie la lectura; `days: 0` si solo faltan minutos. */
export function gapsOf(zone: MeasuredSummaryZone): { readonly days: number } | null {
  const days = zone.days_expected - zone.days_with_data;
  if (days > 0) return { days };
  const { minutes_expected: expected, minutes_received: received } = zone.totals;
  return expected > 0 && received < expected * PARTIAL ? { days: 0 } : null;
}
