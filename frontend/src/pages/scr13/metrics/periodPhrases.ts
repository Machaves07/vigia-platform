/**
 * Lo que dice AngeLIA en la Semana y el Mes (A-139, entrega 3): frases fijas elegidas por reglas,
 * en primera persona y de tú, con las cifras del servidor.
 *
 * - Ninguna frase dice que una zona está segura (P2): sin exposición, que no la midió en los
 *   minutos con dato; sin datos, que no sabe qué pasó.
 * - Si faltan días o minutos con dato, aconseja comparar con otro periodo por el porcentaje y no
 *   por el total (``PARTIAL``): un total con huecos no se compara con otro completo.
 */
import type { MeasuredNode, MeasuredSummaryZone } from '@/ports/scr13Measured';
import { text } from '@/texts';

import { counted, duration, fill, percent, rich } from './format';
import type { Speech } from './phrases';
import { periodThis, periodWhen, type Period } from './periods';

/** Por debajo de esta parte de minutos con dato, el total no se compara con otro periodo. */
const PARTIAL = 0.9;

export interface ZonePeriod {
  readonly zone: MeasuredSummaryZone;
  readonly name: string;
}

const capital = (value: string) => value.charAt(0).toLocaleUpperCase('es-CO') + value.slice(1);

/** ¿Faltan días o minutos con dato? Entonces se compara solo por porcentaje, y se dice. */
function gapsAdvice(zone: MeasuredSummaryZone, period: Period): string | null {
  const missing = zone.days_expected - zone.days_with_data;
  const values = { this: periodThis(period) };
  if (missing > 0) return counted('scr13_period.say.gaps', missing, values);
  const { minutes_expected: expected, minutes_received: received } = zone.totals;
  if (expected > 0 && received < expected * PARTIAL)
    return fill('scr13_period.say.partial', values);
  return null;
}

function joined(parts: readonly (string | null)[]): string | null {
  const found = parts.filter((part): part is string => part !== null);
  return found.length === 0 ? null : found.join(' ');
}

/** Lo que dice de una zona en el periodo. */
export function zonePeriodSpeech({ zone, name }: ZonePeriod, period: Period): Speech {
  const values = { When: capital(periodWhen(period)), place: name };
  const { totals, counts } = zone;
  if (totals.minutes_received === 0)
    return totals.minutes_expected === 0
      ? { said: fill('scr13_period.say.too_soon', values), advice: null }
      : {
          said: fill('scr13_period.say.no_data', values),
          advice: text('scr13_period.say.no_data_hint'),
        };
  const said =
    totals.exposure_ms === 0
      ? fill('scr13_period.say.none', values)
      : rich('scr13_period.say.measured', {
          ...values,
          exposure: duration(totals.exposure_ms),
          ratio: percent(totals.exposure_ratio),
        });
  return {
    said,
    advice: joined([
      counts.pending > 0 ? counted('scr13_period.say.review', counts.pending) : null,
      gapsAdvice(zone, period),
    ]),
  };
}

/** Lo que dice de todas las zonas: con un solo nodo, «hasta» su porcentaje (BR-LAZ: el mayor
 * tiempo en marcha del nodo); con varios, cuántas zonas tuvieron exposición. */
export function allPeriodSpeech(
  zones: readonly ZonePeriod[],
  nodes: readonly MeasuredNode[],
  period: Period,
): Speech {
  const values = { When: capital(periodWhen(period)), place: text('scr13_period.say.the_zones') };
  const heard = zones.filter(({ zone }) => zone.totals.minutes_received > 0);
  if (heard.length === 0)
    return zones.some(({ zone }) => zone.totals.minutes_expected > 0)
      ? {
          said: fill('scr13_period.say.no_data', values),
          advice: text('scr13_period.say.no_data_hint'),
        }
      : { said: fill('scr13_period.say.too_soon', values), advice: null };
  const measured = heard.filter(({ zone }) => zone.totals.exposure_ms > 0);
  const [node] = nodes;
  let said;
  if (measured.length === 0) said = fill('scr13_period.say.zones_none', values);
  else if (nodes.length === 1 && node !== undefined && node.totals.exposure_ratio !== null)
    said = rich('scr13_period.say.measured_up_to', {
      ...values,
      exposure: duration(node.totals.exposure_ms),
      ratio: percent(node.totals.exposure_ratio),
    });
  else
    said = fill('scr13_period.say.zones', {
      ...values,
      measured: measured.length,
      count: zones.length,
    });
  const pending = nodes.reduce((sum, each) => sum + each.counts.pending, 0);
  const gaps = heard.map(({ zone }) => gapsAdvice(zone, period)).find((advice) => advice !== null);
  return {
    said,
    advice: joined([
      pending > 0 ? counted('scr13_period.say.review', pending) : null,
      gaps ?? null,
    ]),
  };
}
