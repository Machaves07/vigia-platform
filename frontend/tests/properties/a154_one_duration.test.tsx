/**
 * Un solo formateador de duraciones en toda la consola (A-154, R-EXP-12; entrega E1): la misma
 * cifra en milisegundos se lee igual en el detalle, la foto, Métricas, Mes, las listas, la hoja de
 * vida, SCR-11 y Proceso. Se comprueba de tres maneras: no hay otra lógica que pase milisegundos a
 * texto, las pantallas que pintan duraciones importan `@/texts/duration`, y para cualquier número
 * de milisegundos todas las entradas del módulo dan el mismo texto que la fila de una lista.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

import { render } from '@testing-library/react';
import fc from 'fast-check';
import { createElement } from 'react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import * as metricsFormat from '@/pages/scr13/metrics/format';
import * as processFormat from '@/pages/scr13/process/format';
import { ObservationRow } from '@/pages/scr08/observations/ObservationRow';
import { text } from '@/texts';
import * as single from '@/texts/duration';
import { duration, durationOfMinutes, formatDuration } from '@/texts/duration';

import { PROPERTY_TIMEOUT_MS } from '../support/timeouts';

const SRC = join(process.cwd(), 'src');
const path = (file: string) => relative(SRC, file).replaceAll('\\', '/');

function sources(directory = SRC): string[] {
  return readdirSync(directory).flatMap((name) => {
    const file = join(directory, name);
    if (statSync(file).isDirectory()) return name === 'client' ? [] : sources(file);
    return /\.tsx?$/.test(name) && !name.endsWith('.d.ts') ? [file] : [];
  });
}

/** El único módulo con la lógica. */
const SINGLE = 'texts/duration.ts';

/** Otras duraciones que no son cifras de la zona, con su motivo. */
const OTHERS: Readonly<Record<string, string>> = {
  'components/CoverageTimeline/format.ts':
    'la duración exacta de la cobertura (UI-11), hasta el ms',
  'components/CoverageTimeline/CoverageTimeline.tsx': 'el resumen de la cobertura (UI-11)',
  'pages/scr06/common/format.ts': 'la latencia de la puesta en marcha, en actas firmadas',
  'components/RefreshIndicator/RefreshIndicator.tsx': 'el tiempo relativo («hace 2 horas»)',
  'pages/shared/ProcessValues.tsx': 'el desfase con signo de un reloj, no una duración',
};

/** Nombres de función que formatean una duración. */
const NAMED =
  /(?:export\s+)?(?:function|const)\s+(\w*[Dd]uration\w*|minutes|seconds|longDuration)\s*(?:=\s*\(|\(|<)/g;
/** Lo que delega en el único formateador. */
const DELEGATES = /\b(formatDuration|duration|durationText|durationOfMinutes)\(/;
/** Pasar milisegundos a una unidad y darle formato de número, a mano. */
const BY_HAND =
  /(?:format|toLocaleString)\([^)]*[/*]\s*(?:1_?000|60_?000|3_?600(?:_?000)?)\b|[/*]\s*(?:1_?000|60_?000|3_?600)\)?\s*\)?\.toLocaleString/;
/** No formatea: devuelve milisegundos. */
const NOT_FORMATTERS = new Set(['durationMsOf']);

/** Las pantallas que pintan duraciones de la zona. */
const PAINTERS = [
  'components/EpisodePhotoPanel/EpisodePhotoPanel.tsx',
  'components/EpisodePhotoPanel/TimeInZone.tsx',
  'pages/scr08/detail/DetailView.tsx',
  'pages/scr08/observations/ObservationRow.tsx',
  'pages/scr08/record/ControlledDays.tsx',
  'pages/scr08/timeline/LifeSheet.tsx',
  'pages/scr11/root_cause/ZoneContextPanel.tsx',
  'pages/scr12/month/sections.tsx',
  'pages/scr13/ProgramPage.tsx',
  'pages/scr13/Views.tsx',
  'pages/scr13/metrics/Day.tsx',
  'pages/scr13/metrics/DayChart.tsx',
  'pages/scr13/metrics/Details.tsx',
  'pages/scr13/metrics/ObservationList.tsx',
  'pages/scr13/metrics/Period.tsx',
  'pages/scr13/metrics/Summary.tsx',
  'pages/scr13/metrics/ZonesChart.tsx',
  'pages/scr13/metrics/marks.tsx',
  'pages/scr13/metrics/periodPhrases.ts',
  'pages/scr13/metrics/phrases.ts',
  'pages/scr13/metrics/review/Facts.tsx',
  'pages/scr13/metrics/review/Review.tsx',
  'pages/scr13/process/IndicatorsView.tsx',
  'pages/scr13/process/MinuteView.tsx',
];

describe('un solo formateador de duraciones (A-154, R-EXP-12)', () => {
  const files = sources().map((file) => [path(file), readFileSync(file, 'utf8')] as const);

  it('m_segundo_formateador: ninguna función fuera de `texts/duration` formatea una duración por su cuenta', () => {
    const own = files.flatMap(([name, code]) => {
      if (name === SINGLE || name in OTHERS) return [];
      return [...code.matchAll(NAMED)].flatMap((match) => {
        const fn = match[1] ?? '';
        if (NOT_FORMATTERS.has(fn)) return [];
        const body = code.slice(match.index, match.index + 400).split('\n}')[0] ?? '';
        return DELEGATES.test(body.slice(match[0].length)) ? [] : [`${name}: ${fn}`];
      });
    });
    expect(own).toEqual([]);
  });

  it('m_segundo_formateador: nadie pasa milisegundos a minutos o segundos a mano para mostrarlos', () => {
    const byHand = files
      .filter(([name, code]) => name !== SINGLE && !(name in OTHERS) && BY_HAND.test(code))
      .map(([name]) => name);
    expect(byHand).toEqual([]);
  });

  it('los formatos de Métricas y de Proceso ya no exportan duraciones', () => {
    for (const module of [metricsFormat, processFormat])
      for (const name of ['duration', 'longDuration', 'minutes', 'seconds'])
        expect(Object.keys(module)).not.toContain(name);
    expect(Object.keys(single).sort()).toEqual(['duration', 'durationOfMinutes', 'formatDuration']);
  });

  it('las pantallas que pintan duraciones importan el único formateador', () => {
    const code = new Map(files);
    const missing = PAINTERS.filter(
      (name) =>
        !/from '@\/texts\/duration'|from '@\/components\/EpisodePhotoPanel\/EpisodePhotoPanel'/.test(
          code.get(name) ?? '',
        ),
    );
    expect(missing).toEqual([]);
  });

  it('la lista de motivos no se queda vieja', () => {
    const names = new Set(files.map(([name]) => name));
    for (const name of [...Object.keys(OTHERS), ...PAINTERS])
      expect(names.has(name), name).toBe(true);
  });

  it(
    'p_mismo_ms_mismo_texto: para cualquier duración, todas las entradas y la fila de la lista dicen lo mismo',
    () => {
      fc.assert(
        fc.property(fc.integer({ min: 0, max: 40 * 3_600_000 }), (ms) => {
          const said = formatDuration(ms);
          expect(said).not.toBeNull();
          expect(duration(ms)).toBe(said);
          // Una cifra positiva nunca se lee «0 s».
          if (ms > 0) expect(said).not.toBe('0 s');
          const view = render(
            createElement(
              MemoryRouter,
              null,
              createElement(ObservationRow, {
                id: 'fila',
                day: '2026-01-05',
                time: '10:00',
                zoneName: 'Zona sintética',
                showZone: false,
                exposureMs: ms,
                longest: Math.max(1, ms),
                note: null,
                action: 'Ver',
                to: '/',
                returned: false,
                onOpen: () => undefined,
              }),
            ),
          );
          const row = view.container.querySelector('[data-part="exposure"]');
          expect(row?.querySelector('b')?.textContent).toBe(said);
          expect(row?.querySelector('small')?.textContent).toBe(text('scr08_lists.seen_running'));
          view.unmount();
        }),
      );
    },
    PROPERTY_TIMEOUT_MS,
  );

  it('p_mismo_ms_mismo_texto: el indicador mensual en minutos se lee como los mismos milisegundos', () => {
    fc.assert(
      fc.property(
        fc.integer({ min: 0, max: 60 * 24 * 31 }),
        fc.integer({ min: 0, max: 9 }),
        (whole, tenth) => {
          const minutes = whole + tenth / 10;
          expect(durationOfMinutes(minutes)).toBe(duration(Math.round(minutes * 60_000)));
        },
      ),
    );
  });

  it('casos de borde del formato', () => {
    expect(formatDuration(0)).toBe('0 s');
    expect(formatDuration(40)).toBe(text('common.duration_below_tenth'));
    expect(formatDuration(38_200)).toBe('38,2 s');
    expect(formatDuration(59_960)).toBe('1 min');
    expect(formatDuration(65_000)).toBe('1 min 5 s');
    expect(formatDuration(3_720_000)).toBe('1 h 2 min');
    expect(formatDuration(-1)).toBeNull();
    expect(duration(Number.NaN)).toBe(text('common.duration_unavailable'));
  });
});
