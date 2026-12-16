/**
 * «Cuándo lo cuento» (A-141, R-11): la frase sale de la regla firmada, entera o nada. Con una forma
 * que no se reconoce la respuesta es `null`, y la pantalla enseña el texto declarado. Los nombres de
 * las señales son sintéticos y salen siempre del catálogo.
 */
import { describe, expect, it } from 'vitest';

import { situationOf, spell } from '@/pages/scr04/catalog/measure';
import { validateZoneCatalog } from '@/contracts';
import type { Catalog } from '@/ports/scr04Catalog';

import { payload } from '../components/scr04/catalogSupport';

type Signal = Catalog['signals'][number];
const id = (n: number) => `0190a1b2-0000-7000-8000-0000000000c${String(n)}`;
const signal = (n: number, role: Signal['role'], description_es: string, more = {}): Signal => ({
  signal_id: id(n),
  code: `S-${String(n)}`,
  role,
  asserted_level: 'high',
  source: { reader: 'lector', channel: n },
  description_es,
  ...more,
});
const SPEED = {
  analog_threshold: {
    scale: { at_4_ma: 0, at_20_ma: 1000 },
    unit: 'm_per_min',
    asserted_above: 100,
  },
} as const;
const FAST = signal(1, 'energy', 'Marcha de la máquina', SPEED);
const ENERGY = signal(1, 'energy', 'Energía');
const DOOR = signal(2, 'guard', 'Puerta de prueba (nivel alto)');
const ROLL = signal(3, 'guard', 'Rollo de prueba');
const START = signal(4, 'start_command', 'Mando');
const STATES = {
  before_ms: 0,
  variables: [
    {
      variable_id: id(7),
      code: 'V-PUERTA',
      kind: 'binary',
      description_es: 'Puerta de prueba',
      signal_id: DOOR.signal_id,
      states: 'closed_open',
    },
    {
      variable_id: id(8),
      code: 'V-ROLLO',
      kind: 'binary',
      description_es: 'Rollo de prueba',
      signal_id: ROLL.signal_id,
      states: 'in_position_out',
    },
  ],
} as Catalog['process_context'];

const IN = { presence: true };
const is = (signal_role: string, value = 'asserted') => ({ signal_role, value });
const row = (of: Signal, value = 'asserted') => ({ signal_id: of.signal_id, value });

function say(
  family: string,
  predicate: Record<string, unknown>,
  signals: readonly Signal[],
  process_context?: Catalog['process_context'],
) {
  const catalog: Catalog = {
    ...payload(),
    signals: [...signals],
    ...(process_context === undefined ? {} : { process_context }),
  };
  return situationOf({ family, predicate } as unknown as Catalog['standards'][number], catalog);
}

describe('cada forma del contrato, dicha en claro', () => {
  it('m_umbral_inventado: la marcha por encima del umbral de su señal', () => {
    const predicate = { all_of: [IN, is('energy')], min_duration_ms: 0 };
    expect(say('coexistence', predicate, [FAST])).toEqual({
      when: 'Hay alguien dentro de la zona mientras la máquina va a más de 100 metros por minuto.',
      blocked: null,
    });
    const other = { ...FAST, analog_threshold: { ...SPEED.analog_threshold, asserted_above: 60 } };
    expect(say('coexistence', predicate, [other])?.when).toContain('más de 60 metros por minuto');
  });

  it('m_nombre_adivinado: las señales, con una frase que vale para cualquier nombre', () => {
    const predicate = {
      all_of: [IN, is('energy')],
      min_duration_ms: 0,
      guard_conditions: [row(DOOR, 'deasserted'), row(ROLL)],
    };
    expect(say('coexistence', predicate, [FAST, DOOR, ROLL], STATES)?.when).toBe(
      'Hay alguien dentro de la zona mientras la máquina va a más de 100 metros por minuto, sin la señal «Puerta de prueba» y con la señal «Rollo de prueba» activa.',
    );
    // Igual sin variable: un nombre puede decir ya el estado, y decirlo otra vez confunde.
    expect(say('coexistence', predicate, [ENERGY, DOOR, ROLL])?.when).toBe(
      'Hay alguien dentro de la zona mientras la máquina tiene energía, sin la señal «Puerta de prueba» y con la señal «Rollo de prueba» activa.',
    );
  });

  it('puerta cerrada con alguien dentro, en sus dos formas', () => {
    const concrete = { all_of: [IN], min_duration_ms: 0, guard_conditions: [row(DOOR)] };
    expect(say('guard_bypass', concrete, [DOOR, ROLL], STATES)?.when).toBe(
      'Hay alguien dentro de la zona, con la señal «Puerta de prueba» activa.',
    );
    const whole = { all_of: [is('guard'), IN], min_duration_ms: 0 };
    expect(say('guard_bypass', whole, [DOOR, ROLL], STATES)?.when).toBe(
      'Hay alguien dentro de la zona mientras todos los resguardos de la zona están cerrados.',
    );
    expect(say('guard_bypass', whole, [DOOR], STATES)?.when).toBe(
      'Hay alguien dentro de la zona, con la señal «Puerta de prueba» activa.',
    );
  });

  it('permanencia y arranque, con su tiempo', () => {
    expect(
      say('dwell', { all_of: [IN, is('energy')], min_duration_ms: 90_000 }, [ENERGY])?.when,
    ).toBe(
      'Hay alguien dentro de la zona mientras la máquina tiene energía. Todo a la vez y sin interrupción durante 90 segundos o más.',
    );
    expect(
      say(
        'startup_transition',
        {
          all_of: [is('start_command'), IN, is('energy', 'deasserted')],
          min_duration_ms: 0,
        },
        [START, FAST],
      )?.when,
    ).toBe(
      'Hay alguien dentro de la zona mientras se da la orden de arrancar la máquina y la máquina no pasa de 100 metros por minuto.',
    );
  });

  it('m_calla_que_no_cuenta: una señal sin dato dice que hoy no se puede contar', () => {
    const predicate = { all_of: [IN], min_duration_ms: 0, guard_conditions: [row(DOOR)] };
    const unwired = { ...DOOR, no_data: true } as Signal;
    expect(say('guard_bypass', predicate, [unwired])?.blocked).toBe(
      'Hoy no la puedo contar: falta conectar «Puerta de prueba».',
    );
  });

  it('m_bloquea_de_mas: con varias de energía o de arranque, solo si ninguna tiene dato', () => {
    const second = { ...ENERGY, signal_id: id(9), description_es: 'Energía dos' };
    const off = (of: Signal) => ({ ...of, no_data: true }) as Signal;
    const running = { all_of: [IN, is('energy')], min_duration_ms: 0 };
    expect(say('coexistence', running, [off(ENERGY), second])?.blocked).toBeNull();
    expect(say('coexistence', running, [off(ENERGY), off(second)])?.blocked).toBe(
      'Hoy no la puedo contar: falta conectar «Energía» y «Energía dos».',
    );
    const starting = { all_of: [IN, is('start_command')], min_duration_ms: 0 };
    const other = { ...START, signal_id: id(8) };
    expect(say('startup_transition', starting, [off(START), other])?.blocked).toBeNull();
    expect(say('startup_transition', starting, [off(START)])?.blocked).not.toBeNull();
    // Que no haya energía pide que ninguna la tenga, y los resguardos, que estén todos.
    const rest = {
      all_of: [IN, is('start_command'), is('energy', 'deasserted')],
      min_duration_ms: 0,
    };
    expect(say('startup_transition', rest, [START, off(ENERGY), second])?.blocked).toBe(
      'Hoy no la puedo contar: falta conectar «Energía».',
    );
    const closed = { all_of: [IN, is('guard')], min_duration_ms: 0 };
    expect(say('guard_bypass', closed, [off(DOOR), ROLL])?.blocked).toBe(
      'Hoy no la puedo contar: falta conectar «Puerta de prueba».',
    );
  });

  it('el catálogo de la prueba es del contrato', () => {
    const catalog = {
      ...payload(),
      signals: [FAST, DOOR, ROLL, START],
      process_context: STATES,
    };
    expect(validateZoneCatalog(catalog)).toBe(true);
  });
});

describe('m_forma_desconocida: lo que no se reconoce entero no se dice', () => {
  const two = [FAST, DOOR];
  it.each<[string, string, Record<string, unknown>, readonly Signal[]]>([
    ['una familia nueva', 'crowding', { all_of: [IN, is('energy')], min_duration_ms: 0 }, two],
    ['una familia heredada', 'toString', { all_of: [IN], min_duration_ms: 0 }, two],
    [
      'un campo de más',
      'coexistence',
      { all_of: [IN, is('energy')], min_duration_ms: 0, not: 1 },
      two,
    ],
    ['sin presencia', 'coexistence', { all_of: [is('energy')], min_duration_ms: 0 }, two],
    [
      'una ausencia',
      'coexistence',
      { all_of: [{ presence: false }, is('energy')], min_duration_ms: 0 },
      two,
    ],
    [
      'un rol que no es de la familia',
      'coexistence',
      { all_of: [IN, is('energy'), is('guard')], min_duration_ms: 0 },
      two,
    ],
    [
      'un valor desconocido',
      'coexistence',
      { all_of: [IN, is('energy', 'unknown')], min_duration_ms: 0 },
      two,
    ],
    [
      'una condición repetida',
      'coexistence',
      { all_of: [IN, IN, is('energy')], min_duration_ms: 0 },
      two,
    ],
    ['sin la condición de la familia', 'coexistence', { all_of: [IN], min_duration_ms: 0 }, two],
    [
      'señales donde no van',
      'dwell',
      { all_of: [IN, is('energy')], min_duration_ms: 1000, guard_conditions: [row(DOOR)] },
      two,
    ],
    [
      'puerta abierta en el salto de resguardo',
      'guard_bypass',
      { all_of: [IN], min_duration_ms: 0, guard_conditions: [row(DOOR, 'deasserted')] },
      two,
    ],
    ['solo presencia', 'guard_bypass', { all_of: [IN], min_duration_ms: 0 }, two],
    [
      'una señal que no está',
      'coexistence',
      { all_of: [IN, is('energy')], min_duration_ms: 0, guard_conditions: [row(ROLL)] },
      two,
    ],
    [
      'una señal que no es de resguardo',
      'coexistence',
      { all_of: [IN, is('energy')], min_duration_ms: 0, guard_conditions: [row(FAST)] },
      two,
    ],
    [
      'un rol sin ninguna señal',
      'coexistence',
      { all_of: [IN, is('energy')], min_duration_ms: 0 },
      [DOOR],
    ],
    [
      'varias lecturas con umbral',
      'coexistence',
      { all_of: [IN, is('energy')], min_duration_ms: 0 },
      [FAST, { ...ENERGY, signal_id: id(9) }],
    ],
    ['sin duración', 'coexistence', { all_of: [IN, is('energy')] }, two],
  ])('%s', (_, family, predicate, signals) => {
    expect(say(family, predicate, signals)).toBeNull();
  });
});

describe('el tiempo, en la unidad que lo dice exacto', () => {
  it.each([
    [30_000, '30 segundos'],
    [1000, '1 segundo'],
    [1500, '1,5 segundos'],
    [90_000, '90 segundos'],
    [120_000, '2 minutos'],
    [3_600_000, '1 hora'],
  ])('%i', (ms, said) => {
    expect(spell(ms)).toBe(said);
  });
});
