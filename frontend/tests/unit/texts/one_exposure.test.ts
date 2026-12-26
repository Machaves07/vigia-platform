// @vitest-environment node
/**
 * Un solo nombre por magnitud (A-154, entregas E1, E1b, E7 y E6; R-EXP-11). «Exposición» es el tiempo
 * en zona (A-153): la dicen el indicador mensual, su umbral, los indicadores de Proceso (E7) y, desde
 * E6, Métricas, Mes y la revisión, que pliegan la misma serie. Lo que la cámara vio con la máquina
 * en marcha (A-139), la presencia en marcha de Proceso con todo lo visto, la duración del episodio
 * con la espera de cierre y las demás cifras conservan su nombre. Ninguna pantalla muestra dos
 * cifras distintas con el mismo nombre, ni la misma cifra con dos nombres.
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';

import { describe, expect, it } from 'vitest';

import { text } from '@/texts';

const SRC = join(process.cwd(), 'src');
const TEXTS = join(SRC, 'texts');

function files(directory: string, ending: RegExp): string[] {
  return readdirSync(directory).flatMap((name) => {
    const file = join(directory, name);
    if (statSync(file).isDirectory()) return name === 'client' ? [] : files(file, ending);
    return ending.test(name) ? [file] : [];
  });
}

interface Entry {
  readonly file: string;
  readonly key: string;
  readonly value: string;
}

/** Todo el catálogo, leído de los archivos, también de las subcarpetas (`vocabulary/`…). */
function catalog(): readonly Entry[] {
  return files(TEXTS, /\.json$/).flatMap((file) =>
    Object.entries(JSON.parse(readFileSync(file, 'utf8')) as Record<string, string>).map(
      ([key, value]) => ({ file: relative(TEXTS, file).replaceAll('\\', '/'), key, value }),
    ),
  );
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
  'scr13_process.names_note': 'Proceso: la exposición es el tiempo en zona de la serie (A-154, E7)',
  'scr13_process.indicators.in_zone': 'Proceso: el tiempo en zona de la serie (A-154, E7)',
  'scr13_process.indicators.chart': 'Proceso: el gráfico es la exposición de la serie (A-154, E7)',
  'scr13_process.indicators.chart_value':
    'Proceso: el eje del gráfico de la exposición (A-154, E7)',
  ...Object.fromEntries(
    [
      'common.in_zone.title',
      'common.in_zone.note.not_counted',
      'scr08_lists.seen_running_long',
      'scr12_month.table.exposure',
      'scr12_month.exposure_unknown',
      'scr12_month.bands.caption',
      'scr13_day.say.in_zone',
      'scr13_day.say.in_zone_ratio',
      'scr13_day.say.in_zone_zones',
      'scr13_day.say.in_zone_zones_ratio',
      'scr13_day.say.in_zone_all_controlled',
      'scr13_day.say.in_zone_not_computable',
      'scr13_day.say.in_zone_unavailable',
      'scr13_day.in_zone.hours_title',
      'scr13_day.in_zone.hours_table',
      'scr13_day.in_zone.windows_title',
      'scr13_period.say.measured',
      'scr13_period.say.measured_ratio',
      'scr13_period.say.measured_zones',
      'scr13_period.say.measured_zones_ratio',
      'scr13_period.say.in_zone_not_computable',
      'scr13_period.say.in_zone_unavailable',
      'scr13_period.days.hint',
      'scr13_period.days.hint_zones',
      'scr13_period.hours.hint',
      'scr13_period.bands.single',
      'scr13_review.fact.exposure',
    ].map((key) => [
      key,
      'Métricas, Mes, listas y revisión: el tiempo en zona de la serie (A-154, E6)',
    ]),
  ),
};
const SAYS = /xposici/i;

/**
 * Las vistas que solo dicen lo visto en marcha (A-139). Proceso salió de la lista en E7, y Métricas,
 * Mes, las listas y la revisión en E6: pliegan la serie del tiempo en zona, y lo visto en marcha sale
 * con su nombre como dato secundario.
 */
const A139_FILES = ['scr03_zones', 'scr08_life', 'scr11', 'scr13_doubt'];

/** Lo visto en marcha de Métricas, Mes, listas y revisión: sin falsas alarmas ni trabajo autorizado. */
const LONG = 'Visto por la cámara con la máquina en marcha';
const SHORT = 'Visto en marcha';
/** La de Proceso: todo lo visto, también falsas alarmas y trabajos autorizados. */
const ALL = 'Presencia en marcha con todo lo visto';

/** Cada magnitud con su nombre visible: ninguna clave de una puede decir el nombre de otra. */
const NAMES = {
  seen: /visto (por la cámara )?(con la máquina )?en marcha/i,
  all: /todo lo visto/i,
} as const;
/** Las que nombran la otra para decir que no son ella, con su motivo. */
const CONTRASTS: Readonly<Record<string, string>> = {
  'scr13_process.names_note': 'explica que no es «Visto en marcha» de Métricas',
};

describe('un solo nombre por magnitud (A-154, E1 y E1b)', () => {
  it('m_lista_sigue_exposicion · m_revision_sigue_exposicion: ningún texto fuera de la lista dice «exposición»', () => {
    const saying = catalog()
      .filter(({ value }) => SAYS.test(value))
      .map(({ key }) => key);
    expect([...new Set(saying.filter((key) => !(key in ALLOWED)))].sort()).toEqual([]);
  });

  it('el catálogo incluye las subcarpetas', () => {
    expect(catalog().some(({ file }) => file.startsWith('vocabulary/'))).toBe(true);
  });

  it('ningún aria-label ni title escrito a mano en TSX dice «exposición»', () => {
    const literal = /\b(aria-label|title)=(?:"([^"]*)"|'([^']*)'|\{`([^`]*)`\}|\{'([^']*)'\})/g;
    const found = files(SRC, /\.tsx$/).flatMap((file) =>
      [...readFileSync(file, 'utf8').matchAll(literal)]
        .filter((match) => SAYS.test(match.slice(2).join('')))
        .map((match) => `${relative(SRC, file)}: ${match[0]}`),
    );
    expect(found).toEqual([]);
  });

  it('cada clave permitida existe y dice de verdad «exposición»: la lista no se queda vieja', () => {
    const all = new Map(catalog().map(({ key, value }) => [key, value]));
    for (const key of Object.keys(ALLOWED)) expect(SAYS.test(all.get(key) ?? ''), key).toBe(true);
    for (const key of Object.keys(CONTRASTS)) expect(all.has(key), key).toBe(true);
  });

  it('las vistas de A-139 no tienen ninguna clave permitida', () => {
    const own = new Set(A139_FILES);
    expect(Object.keys(ALLOWED).filter((key) => own.has(key.split('.')[0] ?? ''))).toEqual([]);
  });

  it('m_proceso_mismo_nombre: lo visto en marcha y la presencia con todo lo visto no comparten nombre', () => {
    const clashes = catalog().flatMap(({ key, value }) => {
      if (key in CONTRASTS) return [];
      const process = key.startsWith('scr13_process.');
      if (process && NAMES.seen.test(value)) return [`${key}: dice «${SHORT}» en Proceso`];
      if (!process && NAMES.all.test(value))
        return [`${key}: dice «todo lo visto» fuera de Proceso`];
      return [];
    });
    expect(clashes).toEqual([]);
  });

  it('lo visto en marcha se llama igual en todas las pantallas', () => {
    for (const key of ['scr13_day.card.exposure', 'scr08_life.exposure'])
      expect(text(key), key).toBe(LONG);
    expect(text('common.in_zone.seen_running')).toBe(`${LONG}: {duration}`);
    for (const key of [
      'scr13_day.tables.exposure',
      'scr13_period.table.exposure',
      'scr13_review.fact.seen',
    ])
      expect(text(key), key).toBe(SHORT);
    expect(text('scr08_lists.seen_running')).toBe(SHORT.toLowerCase());
    expect(text('scr08_lists.seen_running_value')).toBe(`{duration} ${SHORT.toLowerCase()}`);
  });

  it('la presencia de Proceso se llama igual en la tabla y en el minuto a minuto', () => {
    for (const key of [
      'scr13_process.indicators.seen_running',
      'scr13_process.minute.presence_running',
      'scr13_process.minute.presence_running_column',
    ])
      expect(text(key).startsWith(ALL), key).toBe(true);
  });

  it('m_proceso_exposicion_es_tiempo_en_zona: en Proceso la exposición es el tiempo en zona, en la tabla y en el gráfico (E7)', () => {
    for (const key of [
      'scr13_process.indicators.in_zone',
      'scr13_process.indicators.chart',
      'scr13_process.indicators.chart_value',
    ])
      expect(text(key), key).toMatch(/^Exposición \(tiempo en zona\)/);
    expect(text('scr13.exposure')).toBe(text('scr13_process.indicators.in_zone'));
    expect(text('scr13_process.indicators.controlled')).toMatch(/no suma/);
    // Hasta que se fusione la E5, Proceso no dice que es «la misma de Métricas».
    expect(text('scr13_process.names_note')).not.toMatch(/Métricas/);
    expect(text('scr13_process.indicators.not_computable_zones')).not.toMatch(/la zona no/);
  });

  it('m_porcentaje_dos_nombres: el mismo porcentaje, sobre lo observable (D8), se llama igual en el día, el periodo y Mes', () => {
    for (const key of [
      'scr13_day.card.ratio',
      'scr13_period.card.ratio',
      'scr13_day.card.zone_ratio',
      'scr13_period.table.ratio',
      'scr12_month.table.ratio',
    ])
      expect(text(key), key).toBe('Del tiempo observable');
    // Nunca sobre el tiempo en marcha, que puede pasar del 100 %.
    expect(
      catalog().filter(({ value }) => /del tiempo en marcha con personas/i.test(value)),
    ).toEqual([]);
  });

  it('m_metricas_exposicion_no_es_tiempo_en_zona: en Métricas, Mes y la revisión la exposición es el tiempo en zona, con el nombre del indicador mensual (E6)', () => {
    for (const key of [
      'common.in_zone.title',
      'scr13_review.fact.exposure',
      'scr12_month.table.exposure',
    ])
      expect(text(key), key).toBe(text('scr13.exposure'));
    expect(text('common.in_zone.zones_sum')).toBe('suma de las zonas');
    expect(text('common.in_zone.in_progress')).toBe('en curso, hasta ahora');
    expect(text('common.in_zone.trial')).toMatch(/^Ensayo, no cuenta/);
  });

  it('los momentos se llaman igual en la lista y en su tabla', () => {
    expect(text('scr13_day.tables.moments')).toBe(text('scr13_day.list.moments_title'));
  });

  it('la presencia de Proceso no quita las falsas alarmas ni el trabajo autorizado, y lo dice', () => {
    expect(text('scr13_process.indicators.seen_running')).toContain(
      'incluye falsas alarmas y trabajos autorizados',
    );
  });

  it('m_scr11_episodio_sin_espera: la duración del episodio dice que incluye la espera de cierre', () => {
    expect(text('scr11.context_episode')).toContain('incluye la espera de cierre');
    // Aproximado (E7): no se pudo descontar la espera con certeza: «puede incluir».
    expect(text('scr11.context_episode_approximate')).toContain(
      'puede incluir la espera de cierre',
    );
    expect(text('scr08.detail.episode_ended_at_approximate')).toContain(
      'puede incluir la espera de cierre',
    );
    expect(text('scr11.context_time_in_zone')).toBe(text('scr08.detail.time_in_zone'));
    expect(text('scr11.context_condition')).toBe('Duración de la condición');
  });

  it('el indicador mensual sí es la exposición, y aclara que es el tiempo en zona', () => {
    expect(text('scr13.exposure')).toBe('Exposición (tiempo en zona)');
    expect(text('scr13.confirmed_time')).toMatch(/^Tiempo en zona/);
    expect(text('scr13.pending_time')).toMatch(/^Tiempo en zona/);
    // La clave vieja («Minutos confirmados») ya no existe: nada la hereda por defecto.
    expect(catalog().some(({ key }) => key === 'scr13.confirmed')).toBe(false);
  });
});
