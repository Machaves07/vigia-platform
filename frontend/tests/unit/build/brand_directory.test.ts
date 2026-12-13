// @vitest-environment node
/** Marca de un despliegue (`config/marca.ts`): sustituye a la del repositorio entera o falla. */
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import {
  BRAND_DIRECTORY,
  brandDirectory,
  brandIcon,
  LOCAL_BRAND_DIRECTORY,
} from '../../../config/marca.ts';

const ROOT = fileURLToPath(new URL('../../..', import.meta.url));

describe('carpeta de la marca', () => {
  let root = '';

  beforeEach(() => {
    root = mkdtempSync(join(tmpdir(), 'marca-'));
    mkdirSync(join(root, BRAND_DIRECTORY), { recursive: true });
    writeFileSync(join(root, BRAND_DIRECTORY, 'a.svg'), '');
    writeFileSync(join(root, BRAND_DIRECTORY, 'cliente.ts'), '');
  });

  afterEach(() => {
    rmSync(root, { recursive: true, force: true });
  });

  it('sin marca-local/ se construye con la del repositorio', () => {
    expect(brandDirectory(root)).toBe(join(root, BRAND_DIRECTORY));
  });

  it('con marca-local/ completa, la del despliegue', () => {
    mkdirSync(join(root, LOCAL_BRAND_DIRECTORY));
    for (const name of ['a.svg', 'cliente.ts', 'firma.png']) {
      writeFileSync(join(root, LOCAL_BRAND_DIRECTORY, name), '');
    }
    expect(brandDirectory(root)).toBe(join(root, LOCAL_BRAND_DIRECTORY));
  });

  it('con marca-local/ incompleta falla y nombra lo que falta: nunca mezcla dos marcas', () => {
    mkdirSync(join(root, LOCAL_BRAND_DIRECTORY));
    writeFileSync(join(root, LOCAL_BRAND_DIRECTORY, 'a.svg'), '');
    expect(() => brandDirectory(root)).toThrow('falta cliente.ts');
  });

  it('el icono de index.html sale de la misma carpeta', () => {
    const html = '<link rel="icon" href="/src/marca/angelia-observa.svg" />';
    const transform = () => {
      const hook = brandIcon(root).transformIndexHtml;
      if (typeof hook !== 'object') throw new Error('Se esperaba un gancho con orden.');
      return (hook.handler as (value: string) => string)(html);
    };
    expect(transform()).toBe(html);
    mkdirSync(join(root, LOCAL_BRAND_DIRECTORY));
    for (const name of ['a.svg', 'cliente.ts']) {
      writeFileSync(join(root, LOCAL_BRAND_DIRECTORY, name), '');
    }
    expect(transform()).toBe('<link rel="icon" href="/marca-local/angelia-observa.svg" />');
  });

  it('git ignora marca-local/ y la marca del repositorio no trae firma de cliente', () => {
    const ignored = execFileSync(
      'git',
      ['check-ignore', '--no-index', `${LOCAL_BRAND_DIRECTORY}/cliente.ts`],
      { cwd: ROOT, encoding: 'utf8' },
    );
    expect(ignored.trim()).toBe(`${LOCAL_BRAND_DIRECTORY}/cliente.ts`);
    expect(readFileSync(join(ROOT, BRAND_DIRECTORY, 'cliente.ts'), 'utf8')).toContain(
      'clientSignature: ClientSignature | null = null',
    );
  });
});
