/**
 * `p_mismo_ms_mismo_texto` (A-154, E7; R-EXP-12): para cualquier número de milisegundos, la
 * exposición de un periodo en Proceso, el tiempo en zona del contexto de SCR-11 y el del detalle
 * del hallazgo se leen con el mismo texto, el del único formateador: la misma cifra nunca sale de
 * dos maneras entre pantallas.
 */
import { cleanup, render } from '@testing-library/react';
import fc from 'fast-check';
import { describe, expect, it } from 'vitest';

import { TimeInZoneValue } from '@/components/EpisodePhotoPanel/TimeInZone';
import { InZoneCell } from '@/pages/scr13/process/InZoneCell';
import { ZoneContextPanel } from '@/pages/scr11/root_cause/ZoneContextPanel';
import { duration } from '@/texts/duration';

import { analysis } from '../components/scr11/support';
import { PROPERTY_TIMEOUT_MS } from '../support/timeouts';

function shown(container: HTMLElement, part: string): string | null {
  return container.querySelector(`[data-part="${part}"]`)?.textContent ?? null;
}

describe('A-154, E7 · la misma cifra, el mismo texto', () => {
  it(
    'p_mismo_ms_mismo_texto: Proceso, SCR-11 y el detalle dan el mismo texto para los mismos ms',
    () => {
      fc.assert(
        fc.property(fc.integer({ min: 0, max: 400 * 3_600_000 }), (ms) => {
          const process = render(
            <table>
              <tbody>
                <tr>
                  <InZoneCell
                    figures={{
                      status: 'computed',
                      in_progress: false,
                      confirmed_ms: ms,
                      pending_ms: 0,
                      controlled_ms: 0,
                      counted_ms: ms,
                      observable_ms: null,
                      ratio: null,
                      zones: 1,
                    }}
                  />
                </tr>
              </tbody>
            </table>,
          );
          const context = render(
            <ZoneContextPanel
              context={{
                ...analysis().zone_context,
                episode_durations: {
                  time_in_zone_ms: ms,
                  time_in_zone_approximate: false,
                  episode_ms: ms,
                  condition_ms: 0,
                  single_occupancy: false,
                },
              }}
              timeZone="America/Bogota"
            />,
          );
          const detail = render(
            <TimeInZoneValue
              inZone={{
                enteredAt: '2026-01-01T00:00:00.000Z',
                lastSeenAt: '2026-01-01T00:00:00.000Z',
                ms,
                approximate: false,
                continues: false,
              }}
            />,
          );
          const said = [
            shown(process.container, 'in_zone_value'),
            shown(context.container, 'time-in-zone-value'),
            shown(detail.container, 'time_in_zone_value'),
          ];
          cleanup();
          expect(said).toEqual([duration(ms), duration(ms), duration(ms)]);
        }),
      );
    },
    PROPERTY_TIMEOUT_MS,
  );
});
