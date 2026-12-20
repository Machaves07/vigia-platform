/* eslint-disable no-restricted-imports -- la prueba mira los validadores del cliente generado. */
/**
 * Dos operaciones con el mismo esquema espejo comparten su validador (`render.mjs`): el código se
 * compila una vez y el paquete inicial no lo carga dos veces. Lo compartido valida igual.
 */
import { describe, expect, it } from 'vitest';

import { queries } from '@/client/validators.js';

describe('validadores compartidos', () => {
  it('el resumen de la exposición medida tiene el suyo: admite varias zonas (O-101)', () => {
    const day = queries.get_measured_exposure_accreditation_measured_exposure_get;
    const summary = queries.get_measured_summary_accreditation_measured_exposure_summary_get;
    expect(summary).not.toBe(day);
    expect(summary({ from: '2026-03-01', to: '2026-03-31' })).toBe(true);
    const zones = ['0190a1b2-0000-7000-8000-000000000001', '0190a1b2-0000-7000-8000-000000000002'];
    expect(summary({ from: '2026-03-01', to: '2026-03-31', zone_id: zones })).toBe(true);
    expect(summary({ from: '2026-03-01' })).toBe(false);
    expect(summary({ from: '2026-03-01', to: '2026-03-31', otro: 'x' })).toBe(false);
  });

  it('cada validador compilado sigue teniendo su propio nombre en la tabla', () => {
    const names = Object.keys(queries);
    expect(new Set(names).size).toBe(names.length);
    expect(names.every((name) => typeof queries[name as keyof typeof queries] === 'function')).toBe(
      true,
    );
  });
});
