/**
 * A-139, entrega 3 · la Semana y el Mes caben a 390 y a 1366 px: ninguna rejilla pide una columna
 * más ancha que su contenedor y lo que puede ser más ancho (las tiras de días y horas, la tabla de
 * franjas) va en una caja con desplazamiento propio. El recorrido en un navegador real lo mide en
 * `tests/e2e/coordinator.spec.ts`; esto fija las reglas que lo hacen posible.
 */
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

const css = readFileSync(
  resolve(
    dirname(fileURLToPath(import.meta.url)),
    '../../src/pages/scr13/metrics/period.module.css',
  ),
  'utf8',
);

/** Las declaraciones de la regla `selector` (la primera que la nombra). */
function rule(selector: string): string {
  const match = new RegExp(
    `(?:^|\\n)[^{}]*${selector.replace('.', '\\.')}\\b[^{}]*\\{([^}]*)\\}`,
  ).exec(css);
  if (match?.[1] === undefined) throw new Error(`Falta la regla ${selector}`);
  return match[1];
}

describe('la Semana y el Mes no desbordan', () => {
  it('m_columna_fija: toda columna mínima de una rejilla cede al ancho que hay', () => {
    for (const grid of ['.cards', '.zones']) expect(rule(grid)).toMatch(/minmax\(min\(100%, /);
    // Fuera de esas dos, solo la barra de la franja, que ya va dentro de su caja con desplazamiento.
    const fixed = [...css.matchAll(/minmax\((?!min\(100%)/g)].length;
    expect(fixed).toBe(1);
    expect(rule('.meter')).toMatch(/minmax\(2\.5rem, 1fr\)/);
  });

  it('m_tabla_fuera: lo ancho se desplaza dentro de su caja', () => {
    for (const box of ['.scroll', '.tableBox']) {
      expect(rule(box)).toMatch(/overflow-x: auto/);
      expect(rule(box)).toMatch(/max-width: 100%/);
    }
    expect(rule('.bands thead th')).toMatch(/white-space: normal/);
  });
});
