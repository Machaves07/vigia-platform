/**
 * NFR-APP-32 y PAT-APP-SEG-07 (BR-APP-19): ningún dato personal ni texto libre en la URL, el
 * título de la pestaña ni el almacenamiento del navegador.
 *
 * - Rutas declaradas: cada segmento de cada ruta de `SCREENS` es una palabra fija en minúsculas o
 *   un parámetro de la lista cerrada (identificadores UUID, el mes `AAAA-MM` y el token opaco de
 *   la invitación); ninguna lleva consulta ni fragmento.
 * - Enlaces internos: con cada pantalla pintada con los datos de MSW, todo enlace del propio
 *   origen apunta a una ruta declarada con parámetros de esa forma, sin consulta (salvo Métricas,
 *   que lleva su zona, su periodo y su día con valores de una lista cerrada, A-139) y como mucho con
 *   el ancla de un elemento de la página (`#sessions`); o a una lectura `GET` de la API (el
 *   documento del acta) con identificadores UUID.
 * - Título: ningún archivo de `src/` escribe `document.title` ni pinta `<title>`; el de
 *   `index.html` es «AngeLIA» y montar cualquier pantalla no lo cambia.
 * - Almacenamiento: tras montar cada pantalla solo existe la clave de `UiPreferences` en
 *   `localStorage` y `sessionStorage` está vacío.
 *
 * La consola de la construcción de producción la cubren `tests/unit/build/no_console.test.ts` y
 * los recorridos de extremo a extremo (`tests/e2e/fixtures.ts`).
 */
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { describe, expect, it } from 'vitest';

import { SCREENS } from '@/app/screens';
import { PREFERENCES_KEY } from '@/state/scope';

import { API_OPERATIONS } from '../generators/openapi';
import { mountEntry, SCREEN_ENTRIES } from '../support/screenTour';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../..');

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
/** Forma de cada parámetro de ruta admitido; cualquier otro nombre es texto libre posible. */
const PARAM_FORMS: Readonly<Record<string, RegExp>> = {
  zone_id: UUID,
  plant_id: UUID,
  finding_state_id: UUID,
  node_id: UUID,
  record_id: UUID,
  // Episodio de la sombra en SCR-06 (TASK-574): UUID de la foto, nunca datos de la persona.
  photo_id: UUID,
  period: /^\d{4}-(?:0[1-9]|1[0-2])$/,
  // Token opaco del enlace de invitación (BR-APP-18): base64url, sin datos de la persona.
  token: /^[A-Za-z0-9_-]{16,512}$/,
};
/** Consulta admitida por ruta: cada parámetro con su forma cerrada, nunca texto libre. */
const SEARCH_FORMS: Readonly<Record<string, Readonly<Record<string, RegExp>>>> = {
  '/metrics': {
    z: UUID,
    // La Semana y el Mes de Métricas (A-139, entrega 3).
    v: /^(?:mes|semana)$/,
    d: /^\d{4}-\d{2}-\d{2}$/,
    f: /^(?:pending|confirmed|false_alarm|authorized|controlled)$/,
    o: /^largo$/,
    obs: UUID,
    ver: UUID,
    // Una dudosa: no está en el día medido (7E).
    dudosa: /^1$/,
  },
  // Los estados que cuenta cada tarea del coordinador y la zona elegida (A-141).
  '/findings': {
    state:
      /^(?:received|in_review|open|action_assigned|overdue|unclosable|suspended_by_reclassification)$/,
  },
  '/zones': { z: UUID },
  // Cómo está cada lista: la pestaña, la zona, la página, el día abierto y de la que se vuelve.
  '/pending': {
    t: /^(?:overdue|to_review|doubtful|without_action|in_progress)$/,
    z: UUID,
    obs: UUID,
  },
  '/reports/month': { m: /^\d{4}-(?:0[1-9]|1[0-2])$/ },
  '/history': {
    t: /^(?:closed|excluded|controlled)$/,
    z: UUID,
    m: /^\d{4}-(?:0[1-9]|1[0-2])$/,
    p: /^[1-9]\d?$/,
    d: /^\d{4}-\d{2}-\d{2}$/,
    dz: UUID,
    obs: UUID,
  },
};
const STATIC_SEGMENT = /^[a-z][a-z0-9-]*$/;

const TEMPLATES: readonly string[] = SCREENS.flatMap((screen) =>
  screen.route_groups.flatMap((group) => [...group.paths]),
);

/**
 * Lecturas de la API (comparte origen con la aplicación) que una pantalla puede enlazar, como el
 * documento del acta: sus parámetros (`{record_id}`) solo se admiten como UUID.
 */
const API_READS: readonly string[] = API_OPERATIONS.filter(
  (operation) => operation.method === 'get',
).map((operation) => operation.path.replace(/\{([a-z_]+)\}/g, ':$1'));

/** ¿`path` encaja en `template` con cada parámetro de la forma que da `form`? */
function matches(path: string, template: string, form: (name: string) => RegExp | undefined) {
  const segments = path.split('/').slice(1);
  const expected = template.split('/').slice(1);
  return (
    expected.length === segments.length &&
    expected.every((part, index) => {
      const segment = segments[index] ?? '';
      if (!part.startsWith(':')) return part === segment;
      return form(part.slice(1))?.test(decodeURIComponent(segment)) === true;
    })
  );
}

/** ¿`path` encaja en alguna ruta declarada con parámetros de la forma admitida? */
function declared(path: string): boolean {
  return TEMPLATES.some((template) => matches(path, template, (name) => PARAM_FORMS[name]));
}

/** ¿La consulta de `url` solo lleva parámetros de la lista cerrada de su ruta? */
function closedSearch(url: URL): boolean {
  const forms = SEARCH_FORMS[url.pathname] ?? {};
  return [...url.searchParams].every(([name, value]) => forms[name]?.test(value) === true);
}

/** ¿`path` es una lectura de la API con identificadores UUID? */
function apiRead(path: string): boolean {
  return API_READS.some((template) => matches(path, template, () => UUID));
}

function sources(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) =>
    entry.isDirectory()
      ? sources(join(directory, entry.name))
      : /\.(?:ts|tsx)$/.test(entry.name)
        ? [join(directory, entry.name)]
        : [],
  );
}

describe('NFR-APP-32: rutas declaradas', () => {
  it.each(TEMPLATES)('%s solo tiene segmentos fijos y parámetros de la lista cerrada', (path) => {
    expect(path).not.toMatch(/[?#]/);
    for (const segment of path.split('/').slice(1)) {
      if (segment.startsWith(':')) expect(Object.keys(PARAM_FORMS)).toContain(segment.slice(1));
      else expect(segment).toMatch(STATIC_SEGMENT);
    }
  });

  it('la comprobación rechaza texto libre, consultas y parámetros mal formados', () => {
    expect(declared('/findings/0190a1b2-2222-7000-8000-000000000001')).toBe(true);
    expect(declared('/findings/Juan%20P%C3%A9rez')).toBe(false);
    expect(declared('/zones/0190a1b2-1111-7000-8000-000000000001/monthly/septiembre')).toBe(false);
    expect(declared('/otra/ruta')).toBe(false);
    const zone = '0190a1b2-1111-7000-8000-000000000001';
    const search = (path: string) => closedSearch(new URL(path, location.origin));
    expect(search(`/metrics?z=${zone}&d=2026-01-01`)).toBe(true);
    expect(search('/metrics?z=Juan')).toBe(false);
    expect(search('/metrics?q=texto')).toBe(false);
    expect(search(`/findings?z=${zone}`)).toBe(false);
    expect(apiRead('/commissioning-records/0190a1b2-7777-7000-8000-000000000001/document')).toBe(
      true,
    );
    expect(apiRead('/commissioning-records/Juan%20P%C3%A9rez/document')).toBe(false);
    expect(apiRead('/commissioning-records/0190a1b2-7777-7000-8000-000000000001/otro')).toBe(false);
  });
});

describe('NFR-APP-32: título de la pestaña', () => {
  it('index.html titula «AngeLIA» y ningún archivo de src/ cambia el título', () => {
    const index = readFileSync(join(ROOT, 'index.html'), 'utf8');
    expect(/<title>([^<]*)<\/title>/.exec(index)?.[1]).toBe('AngeLIA');
    const writers = sources(join(ROOT, 'src')).filter((file) =>
      /document\s*\.\s*title|<title[\s>]/.test(readFileSync(file, 'utf8')),
    );
    expect(writers).toEqual([]);
  });
});

/** Enlaces internos con identificador comprobados: la prueba no puede pasar sin enlaces. */
let withParameters = 0;

describe(
  'NFR-APP-32: enlaces, título y almacenamiento con cada pantalla',
  { timeout: 60_000 },
  () => {
    it.each(SCREEN_ENTRIES)('$screen · $group ($template)', async (entry) => {
      document.title = 'AngeLIA';
      await mountEntry(entry);
      expect(document.title).toBe('AngeLIA');

      const links = [...document.querySelectorAll<HTMLAnchorElement>('a[href]')]
        .map((anchor) => new URL(anchor.getAttribute('href') ?? '', location.href))
        .filter((url) => url.origin === location.origin);
      for (const url of links) {
        expect(closedSearch(url), url.href).toBe(true);
        // Solo anclas a un elemento de la propia página (`#sessions`), nunca un dato.
        expect(url.hash, url.href).toMatch(/^(?:#[A-Za-z0-9_-]{1,80})?$/);
        if (url.pathname === '/') continue;
        expect(declared(url.pathname) || apiRead(url.pathname), url.pathname).toBe(true);
        if (/\/[0-9a-f]{8}-/.test(url.pathname)) withParameters += 1;
      }

      for (let index = 0; index < localStorage.length; index += 1) {
        expect(localStorage.key(index)).toBe(PREFERENCES_KEY);
      }
      expect(sessionStorage.length).toBe(0);
    });

    it('el recorrido comprobó enlaces internos con identificadores', () => {
      expect(withParameters).toBeGreaterThan(0);
    });
  },
);
