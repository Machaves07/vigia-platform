// @vitest-environment node
/** AngeLIA habla de tú: ningún texto del catálogo trata de usted a quien la usa. */
import { readdirSync, readFileSync } from 'node:fs';
import { basename, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

const TEXTS = fileURLToPath(new URL('../../src/texts', import.meta.url));
/** Etiquetas y rechazos del servidor que la consola pinta tal cual (`ports/errors/labels.ts`). */
const LABELS = ['labels.platform.es.json', 'labels.loop.es.json'].map((name) =>
  fileURLToPath(new URL(`../../../backend/resources/${name}`, import.meta.url)),
);

/** Todos los textos de un JSON de etiquetas, con la ruta de su clave. */
function leaves(value: unknown, path: string): [string, string][] {
  if (typeof value === 'string') return [[path, value]];
  if (typeof value !== 'object' || value === null) return [];
  return Object.entries(value).flatMap(([key, child]) => leaves(child, `${path}.${key}`));
}

/**
 * «usted», las fórmulas con «su» que solo pueden ser de quien lee y los imperativos de usted más
 * usados. «su» a secas no se puede prohibir: «la zona y su catálogo» es correcto.
 */
const FORMAL =
  /(?<![\p{L}])(?:usted(?:es)?|su (?:alcance|sesión|rol|perfil|cuenta|trabajo|inicio|panel|firma el)|desea|complete|pida|le dio|elija|escriba|seleccione|indique|revise|consulte|registre|vuelva a|pulse|espere|inténtelo|únalos|asígnela|complételo|divídala|reábrala|pídalo|confírmelo)(?![\p{L}])/iu;

/** Lo que no habla a quien lee: el alcance de la zona, el rol de un firmante o lo que otro registra. */
const ALLOWED: Readonly<Record<string, string>> = {
  'scr16.entry.intro': 'Elige una zona para ver su alcance declarado',
  'live_view.access_recorded': 'con el usuario, su rol',
  'scr05.agreement.create_intro': 'cada firmante con su rol',
  'scr06.occlusion.form.window_order': 'posterior a su inicio',
  'components_forms.signature.guide_license_missing': 'que registre tu licencia',
};

describe('trato de los textos', () => {
  const catalog = readdirSync(TEXTS)
    .filter((name) => name.endsWith('.json'))
    .flatMap((name) =>
      Object.entries(JSON.parse(readFileSync(join(TEXTS, name), 'utf8')) as Record<string, string>),
    );
  const labels = LABELS.flatMap((file) =>
    leaves(JSON.parse(readFileSync(file, 'utf8')), basename(file)),
  );
  const entries = [...catalog, ...labels];

  it('hay textos que comprobar', () => {
    expect(catalog.length).toBeGreaterThan(1000);
    expect(labels.length).toBeGreaterThan(200);
  });

  it('ninguno trata de usted', () => {
    const formal = entries
      .filter(([key, value]) => FORMAL.test(value.replace(ALLOWED[key] ?? '\u0000', '')))
      .map(([key, value]) => `${key}: ${value}`);
    expect(formal).toEqual([]);
  });

  it.each([
    'Elija una zona.',
    'No disponible en su alcance',
    'usted decide',
    'Complete el paso',
    'Vuelva a intentarlo',
  ])('la regla detecta «%s»', (sample) => {
    expect(FORMAL.test(sample)).toBe(true);
  });
});
