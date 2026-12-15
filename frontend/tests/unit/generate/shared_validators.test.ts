/* eslint-disable no-restricted-imports -- la prueba mira los validadores del cliente generado. */
/**
 * Dos operaciones con el mismo esquema espejo comparten su validador (`render.mjs`): el código se
 * compila una vez y el paquete inicial no lo carga dos veces. Lo compartido valida igual.
 */
import { describe, expect, it } from 'vitest';

import { queries } from '@/client/validators.js';

describe('validadores compartidos', () => {
  it('el resumen de la exposición medida reutiliza el validador de la consulta del día', () => {
    const day = queries.get_measured_exposure_accreditation_measured_exposure_get;
    const summary = queries.get_measured_summary_accreditation_measured_exposure_summary_get;
    expect(summary).toBe(day);
    expect(summary({ from: '2026-03-01', to: '2026-03-31' })).toBe(true);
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
