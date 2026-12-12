/**
 * Carpeta de la marca (`@marca/*`): `src/marca/` o, si existe, `marca-local/`.
 *
 * `marca-local/` es propia de un despliegue y git la ignora: permite que la aplicación construida
 * lleve la marca de un cliente (su sello en el casco de AngeLIA y su firma en el acceso) sin que
 * esa marca entre en el repositorio. Sustituye a la carpeta entera, así que si falta un archivo la
 * construcción falla con su nombre en vez de mezclar las dos marcas.
 */
import { existsSync, readdirSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

import type { Plugin } from 'vite';

export const BRAND_DIRECTORY = 'src/marca';
export const LOCAL_BRAND_DIRECTORY = 'marca-local';

/** Ruta de la marca que se construye, bajo `root` (la carpeta `frontend/`). */
export function brandDirectory(root: string): string {
  const common = join(root, BRAND_DIRECTORY);
  const local = join(root, LOCAL_BRAND_DIRECTORY);
  if (!existsSync(local)) return common;
  const present = new Set(readdirSync(local));
  const missing = readdirSync(common).filter((name) => !present.has(name));
  if (missing.length > 0) {
    throw new Error(`${LOCAL_BRAND_DIRECTORY}/ está incompleta: falta ${missing.join(', ')}.`);
  }
  return local;
}

/** El icono que nombra `index.html` también sale de la marca que se construye. */
export function brandIcon(root: string): Plugin {
  const directory = relative(root, brandDirectory(root)).split(sep).join('/');
  return {
    name: 'vigia-brand-icon',
    transformIndexHtml: {
      order: 'pre',
      handler: (html) => html.replaceAll(`/${BRAND_DIRECTORY}/`, `/${directory}/`),
    },
  };
}
