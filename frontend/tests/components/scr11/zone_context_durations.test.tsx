/**
 * SCR-11, las duraciones del contexto objetivo (A-154, E7): primero el tiempo en zona (A-153), la
 * exposición del episodio, con el único formateador; después, como datos aparte, la del episodio
 * («incluye la espera de cierre», o «puede incluir» si el servidor no pudo descontarla) y la de la
 * condición. Un análisis anterior a E7 se lee como antes y una zona unipersonal no da cifras.
 * Comparaciones por `data-part` y claves del catálogo.
 *
 * Mutaciones con nombre: `m_scr11_duracion_con_espera` (la duración con la espera vuelve a ser la
 * cifra del episodio), `m_scr11_aproximado_dice_incluye` y `m_scr11_unipersonal_con_cifra`.
 */
import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ZoneContextPanel } from '@/pages/scr11/root_cause/ZoneContextPanel';
import type { ZoneContext } from '@/ports/scr11RootCause';
import { text } from '@/texts';
import { duration } from '@/texts/duration';

import { analysis } from './support';

type Durations = ZoneContext['episode_durations'];

function panel(durations: Durations) {
  const context: ZoneContext = { ...analysis().zone_context, episode_durations: durations };
  const view = render(<ZoneContextPanel context={context} timeZone="America/Bogota" />);
  const names = [...view.container.querySelectorAll('dt')].map((dt) => dt.textContent);
  const part = (name: string) => view.container.querySelector<HTMLElement>(`[data-part="${name}"]`);
  return { names, part };
}

describe('SCR-11 · duraciones del contexto (A-154, E7)', () => {
  it('el tiempo en zona primero; la duración con la espera, aparte y rotulada (m_scr11_duracion_con_espera)', () => {
    const { names, part } = panel({
      time_in_zone_ms: 38_200,
      time_in_zone_approximate: false,
      episode_ms: 68_200,
      condition_ms: 19_900,
      single_occupancy: false,
    });
    expect(names).toEqual([
      ...names.slice(0, names.indexOf(text('scr11.context_time_in_zone'))),
      text('scr11.context_time_in_zone'),
      text('scr11.context_episode'),
      text('scr11.context_condition'),
    ]);
    expect(part('time-in-zone-value')?.textContent).toBe(duration(38_200));
    expect(part('time-in-zone')?.textContent).toBe(
      `${duration(38_200)} · ${text('episode_photo_panel.time_in_zone_hint')}`,
    );
    expect(part('episode-duration')?.textContent).toBe(duration(68_200));
    expect(part('approximate_mark')).toBeNull();
  });

  it('aproximado: «≈», su aclaración y «puede incluir la espera de cierre» (m_scr11_aproximado_dice_incluye)', () => {
    const { names, part } = panel({
      time_in_zone_ms: 38_200,
      time_in_zone_approximate: true,
      episode_ms: 68_200,
      condition_ms: 19_900,
      single_occupancy: false,
    });
    expect(names).toContain(text('scr11.context_episode_approximate'));
    expect(names).not.toContain(text('scr11.context_episode'));
    expect(part('approximate_mark')?.getAttribute('aria-hidden')).toBe('true');
    expect(part('time-in-zone')?.dataset.approximate).toBe('true');
  });

  it('un análisis anterior a E7 (sin tiempo en zona) se lee como antes', () => {
    const { names, part } = panel({ episode_ms: 42_000, condition_ms: 12_000 });
    expect(names).not.toContain(text('scr11.context_time_in_zone'));
    expect(part('episode-duration')?.textContent).toBe(duration(42_000));
  });

  it('zona unipersonal: ninguna cifra por observación (m_scr11_unipersonal_con_cifra)', () => {
    const { names, part } = panel({
      time_in_zone_ms: null,
      time_in_zone_approximate: null,
      episode_ms: null,
      condition_ms: null,
      single_occupancy: true,
    });
    expect(part('durations-single')?.textContent).toBe(text('scr11.context_durations_single'));
    expect(names).not.toContain(text('scr11.context_episode'));
    expect(part('episode-duration')).toBeNull();
  });
});
