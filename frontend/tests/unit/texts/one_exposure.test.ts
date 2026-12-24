// @vitest-environment node
/**
 * Un solo nombre por magnitud (A-154, entrega E1; R-EXP-11). «Exposición» es el tiempo en zona
 * (A-153): solo la dicen el indicador mensual y su umbral. Lo que la cámara vio con la máquina en
 * marcha (A-139), la duración del episodio con la espera de cierre y las demás cifras conservan su
 * nombre y nunca se llaman «exposición». Ninguna pantalla muestra dos cifras distintas con el mismo
 * nombre.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

import { describe, expect, it } from 'vitest';

import { text } from '@/texts';

const TEXTS = join(process.cwd(), 'src', 'texts');

/** Todo el catálogo, leído de los archivos: también las pantallas que aún no se han abierto. */
function catalog(): ReadonlyMap<string, string> {
  const all = new Map<string, string>();
  for (const name of readdirSync(TEXTS).filter((file) => file.endsWith('.json'))) {
    const content = JSON.parse(readFileSync(join(TEXTS, name), 'utf8')) as Record<string, string>;
    for (const [key, value] of Object.entries(content)) all.set(key, value);
  }
  return all;
}

/** Siguen diciendo «exposición», con su motivo. Cualquier otra clave que lo diga es un error. */
const ALLOWED: Readonly<Record<string, string>> = {
  'scr13.exposure': 'el indicador mensual: es el tiempo en zona (A-153)',
  'scr01_hierarchy.exposure_coverage_threshold_percent':
    'el umbral de cobertura del indicador de exposición (A-153)',
  'scr06.matrix.exposure.pending': 'la muestra de latencia de SCR-06, en actas firmadas',
  'scr06.matrix.exposure.sent': 'la muestra de latencia de SCR-06, en actas firmadas',
  'scr06.matrix.exposure.failed': 'la muestra de latencia de SCR-06, en actas firmadas',
  'scr06.record.latency.exposure_tranche': 'el tramo de latencia de SCR-06, en actas firmadas',
  'scr12.exposure': 'el paquete sellado, que no cambia (BR-LAZ-102)',
  'scr12.exposure_unavailable': 'el paquete sellado, que no cambia (BR-LAZ-102)',
};
const SAYS = /xposici/i;

/** Las vistas de A-139: lo visto en marcha, en Métricas, Mes, las listas, la ficha y Proceso. */
const A139_FILES = [
  'scr03_zones',
  'scr08_life',
  'scr08_lists',
  'scr11',
  'scr12_month',
  'scr13_day',
  'scr13_doubt',
  'scr13_period',
  'scr13_process',
  'scr13_review',
];

const LONG = 'Visto por la cámara con la máquina en marcha';
const SHORT = 'Visto en marcha';

describe('un solo nombre por magnitud (A-154, E1)', () => {
  it('m_lista_sigue_exposicion · m_revision_sigue_exposicion: ningún texto fuera de la lista dice «exposición»', () => {
    const saying = [...catalog()].filter(([, value]) => SAYS.test(value)).map(([key]) => key);
    expect(saying.filter((key) => !(key in ALLOWED)).sort()).toEqual([]);
  });

  it('cada clave permitida existe y dice de verdad «exposición»: la lista no se queda vieja', () => {
    const all = catalog();
    for (const key of Object.keys(ALLOWED)) expect(SAYS.test(all.get(key) ?? ''), key).toBe(true);
  });

  it('las vistas de A-139 no tienen ninguna clave permitida', () => {
    const files = new Set(A139_FILES);
    expect(Object.keys(ALLOWED).filter((key) => files.has(key.split('.')[0] ?? ''))).toEqual([]);
  });

  it('lo visto en marcha se llama igual en todas las pantallas', () => {
    for (const key of [
      'scr13_day.card.exposure',
      'scr13_period.card.exposure',
      'scr12_month.table.exposure',
      'scr08_life.exposure',
      'scr13_process.minute.presence_running_column',
    ])
      expect(text(key), key).toBe(LONG);
    for (const key of [
      'scr13_day.tables.exposure',
      'scr13_period.table.exposure',
      'scr13_period.bands.exposure',
      'scr13_review.fact.exposure',
    ])
      expect(text(key), key).toBe(SHORT);
    expect(text('scr08_lists.seen_running')).toBe(SHORT.toLowerCase());
    expect(text('scr08_lists.seen_running_value')).toBe(`{duration} ${SHORT.toLowerCase()}`);
    expect(text('scr13_review.happened_seen')).toBe(`{duration} ${SHORT.toLowerCase()}`);
  });

  it('los porcentajes de lo visto dicen de qué son', () => {
    for (const key of [
      'scr13_day.card.zone_ratio',
      'scr13_period.bands.ratio',
      'scr13_period.table.ratio',
      'scr12_month.table.ratio',
    ])
      expect(text(key), key).toMatch(/del tiempo en marcha con personas vistas$/);
  });

  it('Proceso no quita las falsas alarmas ni el trabajo autorizado, y lo dice', () => {
    for (const key of ['scr13_process.indicators.exposure', 'scr13_process.indicators.chart'])
      expect(text(key), key).toContain('incluye falsas alarmas y trabajos autorizados');
    expect(text('scr13_process.indicators.exposure').startsWith(SHORT)).toBe(true);
  });

  it('m_scr11_episodio_sin_espera: la duración del episodio dice que incluye la espera de cierre', () => {
    expect(text('scr11.context_episode')).toContain('incluye la espera de cierre');
    expect(text('scr11.context_condition')).toBe('Duración de la condición');
  });

  it('el indicador mensual sí es la exposición, y aclara que es el tiempo en zona', () => {
    expect(text('scr13.exposure')).toBe('Exposición (tiempo en zona)');
    expect(text('scr13.confirmed_time')).toMatch(/^Tiempo en zona/);
    expect(text('scr13.pending_time')).toMatch(/^Tiempo en zona/);
  });
});
