// @vitest-environment node
/**
 * Piezas de `vite.config.ts` (LC-APP-29): regla D-3 del proxy de desarrollo, porciones por
 * pantalla y `VITE_API_MODE`; y los perfiles de fast-check de `vitest.config.ts`.
 */
import { describe, expect, it } from 'vitest';

import {
  isNavigationRequest,
  isViteOwnedPath,
  parseApiMode,
  screenChunkName,
  screenTextsChunkName,
  validatorsChunkName,
  vendorChunkName,
} from '../../../config/build';
import { NUM_RUNS, parseSeed, resolveProfile } from '../../../config/fastCheckProfile';

describe('D-3: solo la navegación recibe index.html; lo demás va a vigia-api', () => {
  it.each([
    [{ 'sec-fetch-mode': 'navigate' }, true],
    [{ 'sec-fetch-mode': ' Navigate ', accept: 'application/json' }, true],
    [{ accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8' }, true],
    [{ 'sec-fetch-mode': 'cors', accept: 'text/html' }, true],
    [{ 'sec-fetch-mode': 'cors', accept: 'application/json' }, false],
    [{ accept: 'application/json' }, false],
    [{ accept: 'text/html, application/json' }, false],
    [{ accept: 'text/html;q=0' }, false],
    [{ accept: 'text/html, application/json;q=0' }, true],
    [{ accept: 'text/html;q=2' }, false],
    [{ accept: '*/*' }, false],
    [{}, false],
    [{ accept: ['text/html'] }, true],
  ])('%j → navegación %s', (headers, expected) => {
    expect(isNavigationRequest(headers)).toBe(expected);
  });

  it('las rutas de API que coinciden con pantallas se reenvían si no son navegación', () => {
    for (const path of ['/concessions', '/zones/z', '/fleet/nodes', '/loop/x', '/notifications']) {
      expect(isViteOwnedPath(path)).toBe(false);
    }
    expect(isNavigationRequest({ 'sec-fetch-mode': 'cors', accept: 'application/json' })).toBe(
      false,
    );
  });

  it('lo que sirve Vite nunca se reenvía', () => {
    for (const path of ['/@vite/client', '/src/main.tsx?t=1', '/node_modules/.vite/deps/x.js']) {
      expect(isViteOwnedPath(path)).toBe(true);
    }
    expect(isViteOwnedPath('/api/src/x')).toBe(false);
  });

  it('solo considera las 64 primeras entradas de Accept, como la API', () => {
    const padding = Array.from({ length: 64 }, (_, i) => `x/y${String(i)}`).join(',');
    expect(isNavigationRequest({ accept: `${padding},text/html` })).toBe(false);
  });
});

describe('porciones y modo de API', () => {
  it.each([
    ['/repo/frontend/src/pages/scr01/Login.tsx', 'scr01'],
    ['C:\\repo\\frontend\\src\\pages\\scr16\\index.ts', 'scr16'],
    ['/repo/frontend/src/pages/scr08/home/index.tsx', 'scr08'],
    ['/repo/frontend/src/pages/scr08/descriptor.ts', null],
    ['C:\\repo\\frontend\\src\\pages\\scr09\\descriptor.ts', null],
    ['/repo/frontend/src/pages/scr09/loop/descriptor.ts.tsx', 'scr09'],
    ['/repo/frontend/src/pages/shared/ScreenState.tsx', null],
    ['/repo/frontend/src/components/Badge.tsx', null],
    ['/repo/frontend/src/pages/scr1/x.tsx', null],
    ['/repo/node_modules/react/index.js', null],
    // Lo que importa el armazón va con él (VIG-364); el resto de la pantalla, en su porción.
    ['/repo/frontend/src/pages/scr01/SessionGate.tsx', null],
    ['C:\\repo\\frontend\\src\\pages\\scr01\\login\\LoginForm.tsx', null],
    ['/repo/frontend/src/pages/scr01/scr01.module.css', null],
    ['/repo/frontend/src/pages/scr15/Bell.tsx', null],
    ['/repo/frontend/src/pages/scr01/login/index.tsx', 'sign-in'],
    ['C:\\repo\\frontend\\src\\pages\\scr01\\EnrollmentSecrets.tsx', 'sign-in'],
    ['/repo/frontend/src/pages/scr01/invitation/index.tsx', 'invitation'],
    ['/repo/frontend/src/pages/scr01/users/UsersView.tsx', 'scr01'],
    ['/repo/frontend/src/pages/scr15/list/index.tsx', 'scr15'],
    // Métricas abre sin la biblioteca de gráficos de las vistas mensuales (A-139).
    ['/repo/frontend/src/pages/scr13/metrics/Day.tsx', 'metrics-day'],
    ['/repo/frontend/src/pages/shared/PendingTasks.tsx', 'metrics-day'],
    ['/repo/frontend/src/pages/shared/ScreenState.tsx', null],
    ['/repo/frontend/src/pages/scr13/metrics/review/Review.tsx', null],
    ['/repo/frontend/src/pages/scr13/shared/ScrollBox.tsx', 'metrics-shared'],
    // Lo que también usan «Pendientes» e «Historial» (A-141): en la porción del Día, se importarían
    // una a otra y ninguna cargaría.
    ['/repo/frontend/src/pages/scr13/metrics/format.ts', 'metrics-words'],
    // Y lo que lee la reunión del mes (R-16), que no descarga el Día.
    ['/repo/frontend/src/ports/scr13Measured.ts', 'metrics-words'],
    ['/repo/frontend/src/pages/scr13/metrics/periods.ts', 'metrics-words'],
    ['/repo/frontend/src/pages/scr13/metrics/gaps.ts', 'metrics-words'],
    ['/repo/frontend/src/pages/scr13/metrics/Notices.tsx', 'metrics-words'],
    ['/repo/frontend/src/pages/scr13/metrics/JustRegistered.tsx', 'metrics-words'],
    ['/repo/frontend/src/pages/scr13/metrics/metrics.module.css', 'metrics-words'],
    ['/repo/frontend/src/pages/scr13/metrics/review/queue.ts', 'metrics-words'],
    ['/repo/frontend/src/pages/scr08/pending/index.tsx', 'observation-lists'],
    ['/repo/frontend/src/pages/scr08/observations/rows.ts', 'observation-lists'],
    ['/repo/frontend/src/pages/scr08/solutions/SolutionItem.tsx', 'observation-lists'],
    ['/repo/frontend/src/pages/scr08/shared.tsx', 'observation-lists-shared'],
    ['/repo/frontend/src/pages/scr08/inbox/FindingsView.tsx', 'scr08'],
    ['/repo/frontend/src/pages/scr13/ProgramPage.tsx', 'scr13'],
  ])('%s → %s', (id, chunk) => {
    expect(screenChunkName(id)).toBe(chunk);
  });

  it.each([
    ['/repo/frontend/src/texts/scr08.json', 'texts-scr08'],
    ['C:\\repo\\frontend\\src\\texts\\scr08_detail.json', 'texts-scr08_detail'],
    ['/repo/frontend/src/texts/scr09_classify.json', 'texts-scr09_classify'],
    // Los del armazón van en el paquete inicial; los que no son de pantalla, también.
    ['/repo/frontend/src/texts/scr01.json', null],
    ['/repo/frontend/src/texts/scr15.json', null],
    ['/repo/frontend/src/texts/common.json', null],
    // Los de las piezas comunes llegan con la primera ruta, juntos.
    ['/repo/frontend/src/texts/media.json', 'texts-shared'],
    ['/repo/frontend/src/texts/components_forms.json', 'texts-shared'],
    ['/repo/frontend/src/pages/scr08/home/index.tsx', null],
  ])('textos %s → porción %s', (id, chunk) => {
    expect(screenTextsChunkName(id)).toBe(chunk);
  });

  it.each([
    ['/repo/frontend/node_modules/react/cjs/react.production.js', 'vendor'],
    ['C:\\repo\\frontend\\node_modules\\react-dom\\cjs\\react-dom-client.production.js', 'vendor'],
    ['/repo/frontend/node_modules/scheduler/index.js', 'vendor'],
    ['/repo/frontend/node_modules/react-router/dist/production/index.mjs', 'vendor'],
    ['/repo/frontend/node_modules/@tanstack/query-core/build/modern/query.js', 'vendor'],
    ['/repo/frontend/node_modules/@tanstack/react-query/build/modern/index.js', 'vendor'],
    // Las de carga diferida (gráficas, validación) y las parecidas por nombre se quedan fuera.
    ['/repo/frontend/node_modules/recharts/es6/index.js', null],
    ['/repo/frontend/node_modules/ajv/dist/ajv.js', null],
    ['/repo/frontend/node_modules/react-is/index.js', null],
    ['/repo/frontend/node_modules/react-redux/dist/react-redux.mjs', null],
    ['/repo/frontend/node_modules/@tanstack/other/index.js', null],
    ['/repo/frontend/src/react/index.ts', null],
    ['/repo/frontend/src/pages/scr01/Login.tsx', null],
  ])('%s → porción %s', (id, chunk) => {
    expect(vendorChunkName(id)).toBe(chunk);
  });

  it.each([
    ['/repo/frontend/src/client/validators.js', 'body-validators'],
    ['C:\\repo\\frontend\\src\\ports\\validation\\bodies.ts', 'body-validators'],
    ['/repo/frontend/src/ports/validation/index.ts', null],
    ['/repo/frontend/src/client/index.ts', null],
  ])('%s → esquemas de los cuerpos %s', (id, chunk) => {
    expect(validatorsChunkName(id)).toBe(chunk);
  });

  it('VITE_API_MODE es mock o real; sin valor, real; otro valor detiene', () => {
    expect(parseApiMode(undefined)).toBe('real');
    expect(parseApiMode('')).toBe('real');
    expect(parseApiMode('mock')).toBe('mock');
    expect(parseApiMode('real')).toBe('real');
    expect(() => parseApiMode('MOCK')).toThrow('VITE_API_MODE');
  });
});

describe('perfiles de fast-check', () => {
  it('ci usa 200 ejemplos y nightly 2 000', () => {
    expect(NUM_RUNS).toEqual({ ci: 200, nightly: 2000 });
    expect(resolveProfile({ FC_SEED: '7' }).numRuns).toBe(200);
    expect(resolveProfile({ FC_SEED: '7' }, 'nightly').numRuns).toBe(2000);
    expect(resolveProfile({ FC_PROFILE: 'ci', FC_SEED: '7' }, 'nightly').numRuns).toBe(200);
    expect(resolveProfile({ FC_PROFILE: 'nightly', FC_SEED: '7' }).numRuns).toBe(2000);
  });

  it('FC_SEED fija la semilla; sin ella se elige una', () => {
    expect(resolveProfile({ FC_SEED: '-42' }).seed).toBe(-42);
    expect(Number.isSafeInteger(resolveProfile({}).seed)).toBe(true);
  });

  it.each(['1.5', 'abc', '99999999999', '2147483648', ' 1'])('rechaza FC_SEED=%s', (value) => {
    expect(() => parseSeed(value)).toThrow('FC_SEED');
  });

  it('rechaza un perfil desconocido', () => {
    expect(() => resolveProfile({ FC_PROFILE: 'weekly' })).toThrow('FC_PROFILE');
  });
});
