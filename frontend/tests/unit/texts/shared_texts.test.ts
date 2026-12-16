/**
 * Los textos de las piezas comunes llegan con la primera ruta, no con el arranque (NFR-APP-01). Si un
 * módulo del arranque citara uno, `text()` fallaría antes de pintar: aquí se recorren sus
 * importaciones estáticas y se comprueba que ninguno lo hace.
 */
import { existsSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

import { deferredTextFiles, sharedTextFiles } from '@/texts';

const SRC = join(process.cwd(), 'src');
const ENDINGS = ['', '.ts', '.tsx', '/index.ts', '/index.tsx'];

function resolved(from: string, specifier: string): string | null {
  const base = specifier.startsWith('@/')
    ? join(SRC, specifier.slice(2))
    : specifier.startsWith('.')
      ? join(dirname(from), specifier)
      : null;
  if (base === null) return null;
  return (
    ENDINGS.map((ending) => `${base}${ending}`).find(
      (path) => existsSync(path) && statSync(path).isFile(),
    ) ?? null
  );
}

/** Los módulos que trae el arranque: la entrada y `main`, con sus importaciones estáticas. */
function initialModules(entries: readonly string[]): ReadonlyMap<string, string> {
  const found = new Map<string, string>();
  const queue = [...entries];
  for (let file = queue.pop(); file !== undefined; file = queue.pop()) {
    if (found.has(file) || !/\.tsx?$/.test(file)) continue;
    const code = readFileSync(file, 'utf8');
    found.set(file, code);
    const imports =
      /(?:^|\n)\s*(?:import|export)\s+(type\s+)?(?:[^;'"]*?\sfrom\s+)?['"]([^'"]+)['"]/g;
    for (const [, type, specifier = ''] of code.matchAll(imports)) {
      const next = type === undefined ? resolved(file, specifier) : null;
      if (next !== null) queue.push(next);
    }
  }
  return found;
}

describe('textos de las piezas comunes', () => {
  const entries = ['bootstrap/check.ts', 'main.tsx'].map((file) => join(SRC, file));
  const modules = initialModules(entries);

  it('m_arranque_sin_texto: ningún módulo del arranque los cita', () => {
    // El recorrido llega al armazón: sin él, la prueba no diría nada.
    expect(modules.size).toBeGreaterThan(100);
    expect(modules.has(join(SRC, 'app/AppShell.tsx'))).toBe(true);
    const cited = sharedTextFiles().flatMap((file) => {
      const content = JSON.parse(readFileSync(join(SRC, 'texts', file), 'utf8')) as object;
      const keys = Object.keys(content);
      return [...modules]
        .filter(([, code]) =>
          keys.some(
            (key) => code.includes(`'${key}'`) || code.includes(`\`${key.split('.')[0] ?? ''}.`),
          ),
        )
        .map(([path]) => `${relative(SRC, path)} cita ${file}`);
    });
    expect(cited).toEqual([]);
  });

  it('no son de ninguna pantalla', () => {
    expect(sharedTextFiles().length).toBeGreaterThan(0);
    expect(deferredTextFiles().filter((file) => sharedTextFiles().includes(file))).toEqual([]);
  });
});
