/**
 * La celda de la exposición de un periodo en los indicadores de Proceso (A-154, E7): el tiempo en
 * zona que **suma** (`counted_ms`), del servidor y sin recalcular, con el único formateador de
 * duraciones (R-EXP-12), y sus notas (lo por revisar, el porcentaje, que entre varias zonas se
 * lee «hasta» como en Métricas (R-EXP-10, A-154 E5), parcial, «suma de las zonas», «en curso, hasta
 * ahora»). Sin cifra, por qué: «No calculable» sin señal dura
 * (nunca 0, D11) o «Sin dato» si faltó un insumo.
 */
import type { Totals } from '@/ports/scr13Process';
import { text } from '@/texts';
import { duration } from '@/texts/duration';

import { fill, percent } from './format';

type InZone = Totals['in_zone'];

/** La exposición del periodo (A-154, E7): la cifra que suma y sus notas, o por qué no la hay. */
export function InZoneCell({ figures }: { readonly figures: InZone }) {
  const counted = figures.counted_ms;
  if (counted === null || figures.status === 'not_computable' || figures.status === 'unavailable')
    return (
      <td data-part="in_zone" data-status={figures.status}>
        {text(
          figures.status !== 'not_computable'
            ? 'scr13_process.indicators.unavailable'
            : figures.zones > 1
              ? 'scr13_process.indicators.not_computable_zones'
              : 'scr13_process.indicators.not_computable',
        )}
      </td>
    );
  const pending = figures.pending_ms ?? 0;
  const notes = [
    pending > 0 &&
      fill('scr13_process.indicators.in_zone_pending', { duration: duration(pending) }),
    figures.ratio !== null &&
      fill(
        figures.zones > 1
          ? 'scr13_process.indicators.in_zone_ratio_up_to'
          : 'scr13_process.indicators.in_zone_ratio',
        { percent: percent(figures.ratio) },
      ),
    figures.status === 'partial' && text('scr13_process.indicators.in_zone_partial'),
    figures.zones > 1 && text('scr13_process.indicators.zones_sum'),
    figures.in_progress && text('scr13_process.indicators.in_progress'),
  ].filter((note): note is string => typeof note === 'string');
  return (
    <td data-part="in_zone" data-status={figures.status}>
      <span data-part="in_zone_value">{duration(counted)}</span>
      {notes.map((note) => (
        <p key={note} data-part="in_zone_note">
          {note}
        </p>
      ))}
    </td>
  );
}
