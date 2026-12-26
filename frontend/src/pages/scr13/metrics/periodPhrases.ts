/**
 * Lo que dice AngeLIA en la Semana y el Mes (A-139, entrega 3): frases fijas elegidas por reglas,
 * en primera persona y de tú, con las cifras del servidor.
 *
 * - Ninguna frase dice que una zona está segura (P2): si no contó tiempo en zona, que no lo contó en
 *   lo observable; sin datos, que no sabe qué pasó. La cifra es la exposición, el tiempo en zona de
 *   la serie (A-154, E6); lo visto con la máquina en marcha (A-139) no sale en la frase.
 * - Si faltan días o minutos con dato, aconseja comparar con otro periodo por el porcentaje y no
 *   por el total (`gapsOf`): un total con huecos no se compara con otro completo.
 */
import { createElement, Fragment, type ReactNode } from 'react';

import { countedOf, missingOf, ratioValue, type InZone } from '@/pages/shared/inZone';
import type { MeasuredNode, MeasuredSummaryZone } from '@/ports/scr13Measured';
import { text } from '@/texts';

import { counted, fill, rich } from './format';
import { duration } from '@/texts/duration';
import { gapsOf } from './gaps';
import type { Speech } from './phrases';
import { periodThis, periodWhen, type Period } from './periods';

export interface ZonePeriod {
  readonly zone: MeasuredSummaryZone;
  readonly name: string;
}

const capital = (value: string) => value.charAt(0).toLocaleUpperCase('es-CO') + value.slice(1);

/** ¿Faltan días o minutos con dato? Entonces se compara solo por porcentaje, y se dice. */
function gapsAdvice(zone: MeasuredSummaryZone, period: Period): string | null {
  const gaps = gapsOf(zone);
  if (gaps === null) return null;
  const values = { this: periodThis(period) };
  return gaps.days > 0
    ? counted('scr13_period.say.gaps', gaps.days, values)
    : fill('scr13_period.say.partial', values);
}

function joined(parts: readonly (string | null)[]): string | null {
  const found = parts.filter((part): part is string => part !== null);
  return found.length === 0 ? null : found.join(' ');
}

/**
 * La exposición del periodo (A-154, E6): el tiempo en zona que suma y su porcentaje sobre lo
 * observable; con varias zonas, su suma y el porcentaje «hasta». Sin cifras, por qué (D11).
 */
function periodSaid(
  inZone: InZone | null | undefined,
  values: Readonly<Record<string, string>>,
  zones = 1,
): ReactNode {
  const found = countedOf(inZone);
  if (found === null) return fill(`scr13_period.say.in_zone_${missingOf(inZone)}`, values);
  if (found.counted === 0) return fill('scr13_period.say.none', values);
  const ratio = ratioValue(inZone, zones);
  const key = `scr13_period.say.measured${zones > 1 ? '_zones' : ''}${ratio === null ? '' : '_ratio'}`;
  const said = rich(key, { ...values, exposure: duration(found.counted), ratio: ratio ?? '' });
  return found.inProgress
    ? createElement(Fragment, null, said, ' ', text('scr13_period.say.in_progress'))
    : said;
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
  const said = periodSaid(zone.in_zone, values);
  return {
    said,
    advice: joined([
      counts.pending > 0 ? counted('scr13_period.say.review', counts.pending) : null,
      gapsAdvice(zone, period),
    ]),
  };
}

/** Lo que dice de todas las zonas: con un solo nodo, «hasta» su porcentaje (BR-LAZ: el mayor
 * tiempo en marcha del nodo); con varios, en cuántas zonas vio a alguien con la máquina en marcha. */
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
  const measured = heard.filter(({ zone }) => (countedOf(zone.in_zone)?.counted ?? 0) > 0);
  const [node] = nodes;
  let said: ReactNode;
  if (nodes.length === 1 && node !== undefined && countedOf(node.in_zone) !== null)
    // Un solo nodo: la suma de sus zonas y el porcentaje «hasta» (R-EXP-10).
    said = periodSaid(node.in_zone, values, node.zone_ids.length);
  else if (measured.length === 0) said = fill('scr13_period.say.zones_none', values);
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
