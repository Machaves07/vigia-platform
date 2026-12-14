/**
 * «Observación» en el flujo del coordinador SST (A-141, punto 4): ningún texto suyo dice «hallazgo»,
 * salvo los nombres de documentos firmados y lo que no es de su flujo; los demás roles leen lo mismo.
 */
import { afterEach, beforeAll, describe, expect, it } from 'vitest';

import loop from '../../../../backend/resources/labels.loop.es.json';
import { hasText, inOwnWords, loadObservationWords, sayObservation, text, texts } from '@/texts';
import { hasLabel, label } from '@/texts/labels';
import words from '@/texts/vocabulary/observation.json';

/** Siguen diciendo «hallazgo», con su motivo. */
const KEPT: Readonly<Record<string, string>> = {
  'scr05.policy_notice.body': 'nombra la política firmada de la planta',
  'scr05.policy.title': 'nombra la política firmada de la planta',
  'scr05.policy.link': 'nombra la política firmada de la planta',
  'scr09.closure.record.unclosable_state_declared': 'nombra un registro firmado del expediente',
  'media.episode_photo.commissioning_notice': 'es de la puesta en marcha, no de su flujo',
  'label.loop_detail_code.loop_unclosable_policy_not_signed': 'nombra la política firmada',
  'label.loop_detail_code.loop_unclosable_policy_unavailable': 'nombra la política firmada',
  'label.loop_detail_code.loop_unclosable_policy_revoked': 'nombra la política firmada',
};
const SAYS = /hallazgo/i;

beforeAll(loadObservationWords);
afterEach(() => {
  sayObservation(false);
});

describe('las palabras del coordinador', () => {
  it('m_hallazgo_olvidado: todo texto con «hallazgo» tiene el suyo, o su motivo', () => {
    const base = [
      ...Object.entries(texts),
      ...Object.entries(loop as Record<string, Record<string, string>>).flatMap(([name, values]) =>
        Object.entries(values).map(
          ([value, caption]) => [`label.${name}.${value}`, caption] as const,
        ),
      ),
    ];
    const saying = base.filter(([, caption]) => SAYS.test(caption)).map(([key]) => key);
    const replaced = new Set(Object.keys(words));
    expect(saying.filter((key) => !replaced.has(key)).sort()).toEqual(Object.keys(KEPT).sort());
  });

  it('cada texto propio sustituye a uno que existe, y ninguno dice «hallazgo»', () => {
    for (const [key, caption] of Object.entries(words)) {
      const [, name = '', value = ''] = key.split('.');
      const known =
        key.startsWith('scr15.event.') ||
        (key.startsWith('label.') ? hasLabel(name, value) : hasText(key));
      expect(known, key).toBe(true);
      expect(caption, key).not.toMatch(SAYS);
    }
  });

  it('m_otros_roles_leen_igual: solo valen mientras la sesión es la del coordinador', () => {
    expect(text('scr08.detail.title')).toBe('Detalle del hallazgo');
    expect(inOwnWords('scr08.detail.title')).toBeUndefined();
    sayObservation(true);
    expect(text('scr08.detail.title')).toBe('Detalle de la observación');
    expect(label('finding_lifecycle_state', 'open')).toBe('Abierta');
    sayObservation(false);
    expect(text('scr08.detail.title')).toBe('Detalle del hallazgo');
    expect(label('finding_lifecycle_state', 'open')).toBe('Abierto');
  });
});
