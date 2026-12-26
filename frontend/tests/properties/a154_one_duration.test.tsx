/**
 * Un solo formateador de duraciones en toda la consola (A-154, R-EXP-12; entrega E1): la misma
 * cifra en milisegundos se lee igual en el detalle, la foto, Métricas, Mes, las listas, la hoja de
 * vida, SCR-11 y Proceso. Se comprueba de cuatro maneras: no hay otra lógica que pase milisegundos
 * a texto (ni con nombre ni a mano, con la lista cerrada de excepciones y su motivo), las pantallas
 * que pintan duraciones importan `@/texts/duration`, para cualquier número de milisegundos todas las
 * entradas del módulo dan el mismo texto que la fila de una lista, y el redondeo es el documentado.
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
import { figureOf } from '@/pages/shared/inZone';
import { text } from '@/texts';
import * as single from '@/texts/duration';
import { duration, durationOfMinutes, durationPerHour, formatDuration } from '@/texts/duration';

import { PROPERTY_TIMEOUT_MS } from '../support/timeouts';

const SRC = join(process.cwd(), 'src');
const NB = '\u00a0';

/** Lee de vuelta el texto, en milisegundos: «1 h 30 min», «2 min 5 s», «38,2 s». */
function readBack(said: string): number {
  const units: Readonly<Record<string, number>> = { h: 3_600_000, min: 60_000, s: 1000 };
  return [...said.matchAll(/([0-9]+(?:,[0-9])?)\u00a0(h|min|s)\b/g)].reduce(
    (sum, [, amount = '0', unit = 's']) =>
      sum + Number(amount.replace(',', '.')) * (units[unit] ?? Number.NaN),
    0,
  );
}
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

/** Formateadores con nombre que no son de la zona, con su motivo. */
const OTHERS: Readonly<Record<string, string>> = {
  'components/CoverageTimeline/format.ts':
    'la duración exacta de la cobertura (UI-11), hasta el ms',
  'pages/scr06/common/format.ts': 'la latencia de la puesta en marcha, en actas firmadas',
};

/** La marca de cada excepción a `no-restricted-syntax` de A-154, con su motivo en la línea. */
const TAG = 'eslint-disable-next-line no-restricted-syntax -- A-154: ';
/**
 * La lista cerrada de excepciones: cuántas hay en cada archivo. Una nueva, o una que sobra, rompe
 * la prueba; el motivo de cada una va escrito junto a ella.
 */
const EXCEPTIONS: Readonly<Record<string, number>> = {
  'components/CoverageTimeline/CoverageTimeline.tsx': 1,
  'components/RefreshIndicator/RefreshIndicator.tsx': 1,
  'components/TimestampWithOffset/format.ts': 4,
  'pages/scr04/parameters/ProcessContextFields.tsx': 1,
  'pages/scr04/parameters/SignalFields.tsx': 1,
  'pages/scr06/common/format.ts': 3,
  'pages/scr06/session/stopwatch.ts': 2,
  'pages/scr08/observations/rows.ts': 1,
  'pages/scr13/process/IndicatorsView.tsx': 1,
  'pages/scr13/process/MinuteView.tsx': 1,
  'pages/shared/ProcessValues.tsx': 1,
  'state/reducers/countdown.ts': 1,
};

/** Nombres de función que formatean una duración. */
const NAMED =
  /(?:export\s+)?(?:function|const)\s+(\w*[Dd]uration\w*|minutes|seconds|longDuration)\s*(?:=\s*\(|\(|<)/g;
/** Lo que delega en el único formateador. */
const DELEGATES = /\b(formatDuration|duration|durationText|durationOfMinutes)\(/;
/**
 * Pasar milisegundos a otra unidad a mano: dividir entre 1000, 60 000, 3600 o 3 600 000 (o entre
 * SECOND, MINUTE u HOUR), o multiplicar por 3600 o 3 600 000. Mira la operación, no la función que la
 * envuelve: atrapa `String(x / 1000)`, `number(x / 60_000)` y `format(f(a, b) / 1000)`. Es lo mismo
 * que vigila `no-restricted-syntax` en `eslint.config.js`.
 */
const BY_HAND =
  /\/\s*(?:1_?000|60_?000|3_?600(?:_?000)?|(?:SECOND|MINUTE|HOUR)(?:_MS)?)\b|\*\s*3_?600(?:_?000)?\b|\b3_?600(?:_?000)?\s*\*/;
const COMMENT = /^\s*(?:\/\/|\*|\/\*|\{\/\*)/;
/** No formatea: devuelve milisegundos. */
const NOT_FORMATTERS = new Set(['durationMsOf']);

/** Las pantallas que pintan duraciones de la zona. */
const PAINTERS = [
  'pages/shared/inZone.tsx',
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
  'pages/scr13/metrics/InZoneCards.tsx',
  'pages/scr13/metrics/InZoneHours.tsx',
  'pages/scr13/metrics/DayChart.tsx',
  'pages/scr13/metrics/Details.tsx',
  'pages/scr13/metrics/ObservationList.tsx',
  'pages/scr13/metrics/Period.tsx',
  'pages/scr13/metrics/Summary.tsx',
  'pages/scr13/metrics/ZonesChart.tsx',
  'pages/scr13/metrics/chart.tsx',
  'pages/scr13/metrics/review/SameAs.tsx',
  'pages/scr13/metrics/marks.tsx',
  'pages/scr13/metrics/periodPhrases.ts',
  'pages/scr13/metrics/phrases.ts',
  'pages/scr13/metrics/review/Facts.tsx',
  'pages/scr13/metrics/review/Review.tsx',
  'pages/scr13/process/IndicatorsView.tsx',
  'pages/scr13/process/InZoneCell.tsx',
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

  it('m_a_mano: nadie pasa milisegundos a segundos, minutos u horas a mano sin su excepción', () => {
    const byHand = files.flatMap(([name, code]) => {
      if (name === SINGLE) return [];
      const lines = code.split('\n');
      return lines.flatMap((line, index) =>
        !COMMENT.test(line) && BY_HAND.test(line) && !(lines[index - 1] ?? '').includes(TAG)
          ? [`${name}:${String(index + 1)}: ${line.trim()}`]
          : [],
      );
    });
    expect(byHand).toEqual([]);
  });

  it('las excepciones son las de la lista, cada una con su motivo', () => {
    const counted = Object.fromEntries(
      files.flatMap(([name, code]) => {
        const tags = code.split('\n').filter((line) => line.includes(TAG));
        for (const line of tags)
          expect(line.split(TAG)[1]?.trim().length ?? 0, name).toBeGreaterThan(10);
        return tags.length === 0 ? [] : [[name, tags.length] as const];
      }),
    );
    expect(counted).toEqual(EXCEPTIONS);
  });

  it('los formatos de Métricas y de Proceso ya no exportan duraciones', () => {
    for (const module of [metricsFormat, processFormat])
      for (const name of ['duration', 'longDuration', 'minutes', 'seconds'])
        expect(Object.keys(module)).not.toContain(name);
    expect(Object.keys(single).sort()).toEqual([
      'duration',
      'durationOfMinutes',
      'durationPerHour',
      'formatDuration',
    ]);
  });

  it('las pantallas que pintan duraciones importan el único formateador', () => {
    const code = new Map(files);
    const missing = PAINTERS.filter(
      (name) =>
        !/from '@\/texts\/duration'|from '@\/components\/EpisodePhotoPanel\/EpisodePhotoPanel'|from '@\/pages\/shared\/inZone'/.test(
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
          // Una cifra positiva nunca se lee «0 s», y la cifra no se parte al final de la línea.
          if (ms > 0) expect(said).not.toBe(formatDuration(0));
          if (ms >= 50) expect(said).not.toContain(' ');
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
                // La fila de la lista pinta el tiempo en zona con el mismo formateador (E6).
                figure: figureOf({ time_in_zone_ms: ms, counted_status: 'counts' }, false),
                seenMs: null,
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
          expect(row?.querySelector('small')?.textContent).toBe(text('common.in_zone.short'));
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

  it('p_redondeo: al más cercano, a la décima, al segundo o al minuto según el escalón, y sin retroceder', () => {
    const step = (ms: number) => (ms < 59_950 ? 100 : ms < 3_599_500 ? 1000 : 60_000);
    fc.assert(
      fc.property(fc.integer({ min: 50, max: 48 * 3_600_000 }), fc.nat(3_600_000), (ms, more) => {
        const read = readBack(formatDuration(ms) ?? '');
        expect(Math.abs(read - ms)).toBeLessThanOrEqual(step(ms) / 2);
        expect(readBack(formatDuration(ms + more) ?? '')).toBeGreaterThanOrEqual(read);
      }),
    );
  });

  it('el cociente por hora es la misma cifra que sus milisegundos', () => {
    fc.assert(
      fc.property(fc.integer({ min: 0, max: 10_000 }), (perMille) => {
        expect(durationPerHour(perMille / 10_000)).toBe(duration((perMille / 10_000) * 3_600_000));
      }),
    );
  });

  it('casos de borde del formato (la especificación de R-EXP-12)', () => {
    expect(formatDuration(0)).toBe(`0${NB}s`);
    expect(formatDuration(40)).toBe(text('common.duration_below_tenth'));
    expect(formatDuration(38_200)).toBe(`38,2${NB}s`);
    expect(formatDuration(59_960)).toBe(`1${NB}min`);
    expect(formatDuration(65_000)).toBe(`1${NB}min${NB}5${NB}s`);
    expect(formatDuration(3_599_600)).toBe(`1${NB}h`);
    expect(formatDuration(3_720_000)).toBe(`1${NB}h${NB}2${NB}min`);
    // Desde una hora se redondea al minuto, no se trunca: 1 h 29 min 40 s es 1 h 30 min.
    expect(formatDuration(5_380_000)).toBe(`1${NB}h${NB}30${NB}min`);
    expect(formatDuration(5_369_000)).toBe(`1${NB}h${NB}29${NB}min`);
    expect(formatDuration(-1)).toBeNull();
    expect(duration(Number.NaN)).toBe(text('common.duration_unavailable'));
  });
});
