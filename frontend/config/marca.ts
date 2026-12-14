/**
 * Carpeta de la marca (`@marca/*`): `src/marca/` o, si existe, `marca-local/`.
 *
 * `marca-local/` es propia de un despliegue y git la ignora: permite que la aplicación construida
 * lleve la marca de un cliente (su sello en el casco de AngeLIA y su firma en el acceso) sin que
 * esa marca entre en el repositorio. Sustituye a la carpeta entera, así que si falta un archivo la
 * construcción falla con su nombre en vez de mezclar las dos marcas.
 *
 * `ayudas.ts` es la excepción (A-141): las ayudas por zona son de la planta y pueden faltar; sin ellas
 * valen las comunes. `marca-local/` no pasa por `npm run typecheck`, así que quien comprueba su tipo
 * es la construcción: una categoría que no existe en el contrato la detiene.
 */
import { existsSync, readdirSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';

import ts from 'typescript';
import type { Plugin } from 'vite';

export const BRAND_DIRECTORY = 'src/marca';
export const LOCAL_BRAND_DIRECTORY = 'marca-local';
/** El único archivo de la marca que un despliegue puede no poner. */
export const HELPS_FILE = 'ayudas.ts';

/** Ruta de la marca que se construye, bajo `root` (la carpeta `frontend/`). */
export function brandDirectory(root: string): string {
  const common = join(root, BRAND_DIRECTORY);
  const local = join(root, LOCAL_BRAND_DIRECTORY);
  if (!existsSync(local)) return common;
  const present = new Set(readdirSync(local));
  const missing = readdirSync(common).filter((name) => name !== HELPS_FILE && !present.has(name));
  if (missing.length > 0) {
    throw new Error(`${LOCAL_BRAND_DIRECTORY}/ está incompleta: falta ${missing.join(', ')}.`);
  }
  return local;
}

/** Las ayudas que se construyen: las del despliegue o, si no las trae, las comunes. */
export function helpsFile(root: string): string {
  const local = join(root, LOCAL_BRAND_DIRECTORY, HELPS_FILE);
  return existsSync(local) ? local : join(root, BRAND_DIRECTORY, HELPS_FILE);
}

/** Los errores de tipo del archivo `file`, con la configuración de la aplicación. */
export function typeErrors(root: string, file: string): readonly string[] {
  const config = ts.getParsedCommandLineOfConfigFile(
    join(root, 'tsconfig.json'),
    { noEmit: true },
    { ...ts.sys, onUnRecoverableConfigFileDiagnostic: () => undefined },
  );
  if (config === undefined) throw new Error('tsconfig.json no se puede leer.');
  const program = ts.createProgram([file], config.options);
  const source = program.getSourceFile(file);
  return [
    ...program.getSyntacticDiagnostics(source),
    ...program.getSemanticDiagnostics(source),
  ].map((found) => {
    const line =
      source === undefined || found.start === undefined
        ? 0
        : source.getLineAndCharacterOfPosition(found.start).line + 1;
    return `línea ${String(line)}: ${ts.flattenDiagnosticMessageText(found.messageText, ' ')}`;
  });
}

/** Detiene la construcción si las ayudas propias del despliegue no cumplen su tipo. */
export function brandHelps(root: string): Plugin {
  const file = helpsFile(root);
  return {
    name: 'vigia-brand-helps',
    apply: 'build',
    buildStart() {
      if (file === resolve(root, BRAND_DIRECTORY, HELPS_FILE)) return;
      const errors = typeErrors(root, file);
      if (errors.length > 0)
        throw new Error(
          `${LOCAL_BRAND_DIRECTORY}/${HELPS_FILE} no es válido:\n${errors.join('\n')}`,
        );
    },
  };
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
