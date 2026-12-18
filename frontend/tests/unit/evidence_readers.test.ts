/**
 * Quién lee en la consola las evidencias de una acción (A-143). La foto de un control temporal es una
 * entrada de evidencia que no prueba la solución: quien las lea pregunta a `solutionEvidence.ts`, o usa
 * el hito que el servidor ya separa. Un lector nuevo pone la prueba en rojo hasta que se diga qué hace.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { expect, it } from 'vitest';

const SRC = resolve(dirname(fileURLToPath(import.meta.url)), '../../src');
/** Por su nombre, o por abrir el contenido de cualquier registro del expediente. */
const MENTIONS = ['action_evidence_added', 'recordContent('];

const READERS: Readonly<Record<string, string>> = {
  'pages/scr09/loop/solutionEvidence.ts': 'la pregunta',
  'pages/scr08/timeline/LifeSheet.tsx': 'el hito del servidor, que separa la foto de un control',
  'pages/scr08/timeline/TimelineView.tsx': 'el símbolo de cada hito',
  'pages/scr15/NotificationView.tsx': 'adónde lleva el aviso, que no sale por esa foto',
  'ports/scr09Closure.ts': 'qué registros se leen, y el contenido de uno',
  'pages/scr09/loop/closure/History.tsx': 'pregunta: la foto sale como «Foto del control temporal»',
  'pages/scr09/loop/closure/Ended.tsx': 'solo el cierre o la declaración que terminó el lazo',
  'pages/scr09/loop/closure/Overdue.tsx': 'solo los avisos de vencimiento',
  'pages/scr09/loop/loopReads.ts': 'la última acción de la zona',
  'pages/scr09/loop/loopWrites.ts': 'reconoce lo enviado; para las evidencias, pregunta',
  'pages/scr09/loop/unclosable/Review.tsx': 'solo las declaraciones de antes',
  'pages/scr13/metrics/review/control.ts': 'solo los controles temporales',
};

it('m_lector_por_su_cuenta: cada lector de evidencias es conocido', () => {
  const found = readdirSync(SRC, { recursive: true, encoding: 'utf8' })
    .map((path) => path.replaceAll('\\', '/'))
    .filter((path) => /\.tsx?$/u.test(path) && !path.startsWith('client/'))
    .filter((path) => {
      const source = readFileSync(join(SRC, path), 'utf8');
      return MENTIONS.some((mention) => source.includes(mention));
    });
  expect(found.sort()).toEqual(Object.keys(READERS).sort());
});
