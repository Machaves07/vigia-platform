/**
 * Puertas de calidad de ESLint (NFR-APP-47, BR-APP-62, NFR-APP-42, PAT-APP-RES-06).
 *
 * - `typescript-eslint` estricto con tipos, `jsx-a11y` estricto y `react-hooks`.
 * - Sin `dangerouslySetInnerHTML`, `innerHTML`/`outerHTML`/`insertAdjacentHTML`, `eval`,
 *   `new Function` ni `setTimeout`/`setInterval` con cadena (política de contenido sin
 *   `unsafe-eval` y tipos confiables, PAT-APP-SEG-01 y 04).
 * - Solo `src/ports/**` importa `src/client/**` (BR-APP-62).
 * - `no-console` como error salvo en `src/ports/base/devLog.ts` (NFR-APP-42).
 * - La hora del sistema solo se lee en `src/state/clock.ts` (PAT-APP-RES-06).
 * - En `src/`, nadie pasa milisegundos a segundos, minutos u horas a mano: las duraciones se leen con
 *   `src/texts/duration.ts` (A-154, R-EXP-12). Cada excepción lleva su
 *   `eslint-disable-next-line no-restricted-syntax -- A-154: <motivo>`, y
 *   `tests/properties/a154_one_duration.test.tsx` tiene la lista cerrada de las que hay.
 *
 * `tests/unit/lint/rules.test.ts` comprueba que cada prohibición falla con su regla nombrada.
 */
import jsxA11y from 'eslint-plugin-jsx-a11y';
import reactHooks from 'eslint-plugin-react-hooks';
import tseslint from 'typescript-eslint';

/** Inyección de HTML (NFR-APP-47, PAT-APP-SEG-04). */
const HTML_INJECTION = [
  {
    selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
    message: 'NFR-APP-47: prohibido dangerouslySetInnerHTML; renderiza texto con React.',
  },
  {
    selector: "Property[key.name='dangerouslySetInnerHTML']",
    message: 'NFR-APP-47: prohibido dangerouslySetInnerHTML; renderiza texto con React.',
  },
  {
    selector: 'AssignmentExpression > MemberExpression.left[property.name=/^(inner|outer)HTML$/]',
    message: 'NFR-APP-47: prohibido asignar innerHTML u outerHTML; usa textContent o React.',
  },
  {
    selector: "CallExpression[callee.property.name='insertAdjacentHTML']",
    message: 'NFR-APP-47: prohibido insertAdjacentHTML; usa textContent o React.',
  },
];

/** Hora del sistema fuera del reloj inyectable (PAT-APP-RES-06). */
const SYSTEM_TIME = [
  {
    selector: "CallExpression[callee.object.name='Date'][callee.property.name='now']",
    message: 'PAT-APP-RES-06: Date.now() solo en src/state/clock.ts; recibe un Clock.',
  },
  {
    selector: "NewExpression[callee.name='Date'][arguments.length=0]",
    message:
      'PAT-APP-RES-06: new Date() sin argumento solo en src/state/clock.ts; recibe un Clock.',
  },
  {
    selector: "CallExpression[callee.type='Identifier'][callee.name='Date']",
    message: 'PAT-APP-RES-06: Date() lee la hora del sistema; recibe un Clock.',
  },
  {
    selector: "CallExpression[callee.object.name='performance'][callee.property.name='now']",
    message: 'PAT-APP-RES-06: performance.now() solo en src/state/clock.ts; recibe un Clock.',
  },
];

/**
 * Duraciones a mano fuera del formateador único (A-154, R-EXP-12): dividir entre 1000, 60 000,
 * 3600 o 3 600 000 (o entre SECOND, MINUTE u HOUR), o multiplicar un cociente por 3600 o
 * 3 600 000, para mostrar la cifra. Atrapa también `String(x / 1000)`, `number(x / 60_000)` y
 * `format(f(a, b) / 1000)`, porque mira la división, no la función que la rodea.
 */
const DURATION_MESSAGE =
  'A-154 (R-EXP-12): no pases milisegundos a otra unidad a mano; usa duration() de @/texts/duration. ' +
  'Si no es una duración que se muestre, explica el motivo con eslint-disable-next-line … -- A-154: <motivo>.';
const DURATION_BY_HAND = [
  ...[1000, 60000, 3600, 3600000].map((divisor) => ({
    selector: `BinaryExpression[operator='/'][right.value=${String(divisor)}]`,
    message: DURATION_MESSAGE,
  })),
  {
    selector: "BinaryExpression[operator='/'][right.name=/^(SECOND|MINUTE|HOUR)(_MS)?$/]",
    message: DURATION_MESSAGE,
  },
  ...[3600, 3600000].flatMap((factor) => [
    {
      selector: `BinaryExpression[operator='*'][right.value=${String(factor)}]`,
      message: DURATION_MESSAGE,
    },
    {
      selector: `BinaryExpression[operator='*'][left.value=${String(factor)}]`,
      message: DURATION_MESSAGE,
    },
  ]),
];

const CLIENT_IMPORT = {
  patterns: [
    {
      regex: '^(@/client|(\\.{1,2}/)+(.*/)?client)(/.*)?$',
      message: 'BR-APP-62: solo src/ports/** importa src/client/**; usa el puerto de la pantalla.',
    },
  ],
};

export default tseslint.config(
  {
    ignores: ['dist/', 'coverage/', 'node_modules/', 'test-results/', 'playwright-report/'],
  },
  ...tseslint.configs.strictTypeChecked,
  ...tseslint.configs.stylisticTypeChecked,
  {
    languageOptions: {
      parserOptions: {
        projectService: true,
        tsconfigRootDir: import.meta.dirname,
      },
    },
    linterOptions: { reportUnusedDisableDirectives: 'error' },
  },
  {
    files: ['**/*.{ts,tsx}'],
    ...jsxA11y.flatConfigs.strict,
  },
  {
    files: ['**/*.{ts,tsx}'],
    plugins: { 'react-hooks': reactHooks },
    rules: reactHooks.configs.recommended.rules,
  },
  {
    // Globales del navegador que `no-implied-eval` vigila (`setTimeout('código')`); ESLint solo
    // los reconoce si están declarados.
    languageOptions: {
      globals: {
        window: 'readonly',
        self: 'readonly',
        globalThis: 'readonly',
        setTimeout: 'readonly',
        setInterval: 'readonly',
        execScript: 'readonly',
      },
    },
    rules: {
      'no-eval': 'error',
      'no-new-func': 'error',
      'no-implied-eval': 'error',
      '@typescript-eslint/no-implied-eval': 'error',
      'no-script-url': 'error',
      'no-console': 'error',
      'no-restricted-syntax': ['error', ...HTML_INJECTION, ...SYSTEM_TIME],
      'no-restricted-imports': ['error', CLIENT_IMPORT],
    },
  },
  {
    files: ['src/**/*.{ts,tsx}'],
    rules: {
      'no-restricted-syntax': ['error', ...HTML_INJECTION, ...SYSTEM_TIME, ...DURATION_BY_HAND],
    },
  },
  {
    // El formateador único: aquí sí se pasa de milisegundos a segundos, minutos y horas.
    files: ['src/texts/duration.ts'],
    rules: { 'no-restricted-syntax': ['error', ...HTML_INJECTION, ...SYSTEM_TIME] },
  },
  {
    files: ['src/ports/**'],
    rules: { 'no-restricted-imports': 'off' },
  },
  {
    files: ['src/ports/base/devLog.ts'],
    rules: { 'no-console': 'off' },
  },
  {
    files: ['src/state/clock.ts'],
    rules: { 'no-restricted-syntax': ['error', ...HTML_INJECTION] },
  },
  {
    files: ['**/*.{js,mjs}'],
    ...tseslint.configs.disableTypeChecked,
  },
);
