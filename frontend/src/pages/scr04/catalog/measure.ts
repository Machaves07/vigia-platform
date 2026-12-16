/**
 * Cada situación que se mide, dicha en claro (A-141, R-11): cuándo se cuenta, a partir de la regla
 * firmada del catálogo. La gramática es cerrada (§3.2.1 del contrato) y aquí se reconoce **entera o
 * nada**: una familia, una condición, una señal o un campo que no se sepan decir dan `null`, y la
 * pantalla enseña entonces el texto que declaró la planta, nunca uno inventado.
 *
 * Los nombres de las señales salen del catálogo; aquí no hay ninguno.
 */
import { signalName } from '@/pages/scr13/shared/signalName';
import { conjunction, counted, decimal, fill } from '@/pages/scr13/metrics/format';
import type { Catalog, Standard } from '@/ports/scr04Catalog';
import { capitalized, hasLabel, labelInline } from '@/texts/labels';

type Signal = Catalog['signals'][number];
type Value = 'asserted' | 'deasserted';
type Fields = Readonly<Record<string, unknown>>;

export interface Situation {
  readonly when: string;
  /** Sin dato en alguna de sus señales no se cumple nunca: cuáles faltan por conectar. */
  readonly blocked: string | null;
}

/** Lo que exige cada familia además de la presencia, lo que admite y si lleva señales concretas. */
const FAMILIES: Readonly<
  Record<string, { readonly needs: string; readonly allows?: string; readonly rows: boolean }>
> = {
  coexistence: { needs: 'energy:asserted', rows: true },
  dwell: { needs: 'energy:asserted', rows: false },
  guard_bypass: { needs: 'guard:asserted', allows: 'energy:asserted', rows: false },
  startup_transition: { needs: 'start_command:asserted', allows: 'energy:deasserted', rows: true },
};
const PREDICATE = new Set(['all_of', 'min_duration_ms', 'guard_conditions']);
const UNITS = [
  ['hour', 3_600_000],
  ['minute', 60_000],
  ['second', 1000],
] as const;

/** «30 segundos», «2 minutos»: en la unidad más grande que lo dice exacto. */
export function spell(ms: number): string {
  const [unit, size] = UNITS.find(([, each]) => ms >= each && ms % each === 0) ?? UNITS[2];
  return new Intl.NumberFormat('es-CO', {
    style: 'unit',
    unit,
    unitDisplay: 'long',
    maximumFractionDigits: 1,
  }).format(ms / size);
}

const fields = (value: unknown): Fields | null =>
  typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Fields) : null;

const exactly = (value: Fields, ...keys: readonly string[]) =>
  Object.keys(value).length === keys.length && keys.every((key) => key in value);

const isValue = (value: unknown): value is Value => value === 'asserted' || value === 'deasserted';

const nameOf = (signal: Signal) => signalName(signal.description_es, signal.code);

/** Las condiciones de `all_of`, como `presence` o `rol:valor`; `null` si alguna no se conoce. */
function conditionsOf(allOf: unknown): ReadonlySet<string> | null {
  if (!Array.isArray(allOf)) return null;
  const found = new Set<string>();
  for (const each of allOf) {
    const condition = fields(each);
    if (condition === null) return null;
    let key: string | null = null;
    if (exactly(condition, 'presence') && condition.presence === true) key = 'presence';
    else if (
      exactly(condition, 'signal_role', 'value') &&
      typeof condition.signal_role === 'string' &&
      isValue(condition.value)
    )
      key = `${condition.signal_role}:${condition.value}`;
    if (key === null || found.has(key)) return null;
    found.add(key);
  }
  return found;
}

/** La máquina: por encima del umbral de su lectura, si lo tiene, o con energía. */
function machine(energy: readonly Signal[], value: Value): string | null {
  const measured = energy.find((signal) => signal.analog_threshold !== undefined);
  const threshold = measured?.analog_threshold;
  if (energy.length === 0) return null;
  if (measured === undefined || threshold === undefined)
    return fill(`scr04_measure.energy_${value}`);
  // Con varias, el umbral de una no dice cuándo se cumplen todas.
  if (energy.length > 1) return null;
  const side = value === 'asserted' ? 'above' : 'not_above';
  const limit = decimal(threshold.asserted_above);
  if (threshold.unit === 'm_per_min') return fill(`scr04_measure.speed_${side}`, { value: limit });
  return hasLabel('process_unit', threshold.unit)
    ? fill(`scr04_measure.reading_${side}`, {
        signal: nameOf(measured),
        value: limit,
        unit: labelInline('process_unit', threshold.unit),
      })
    : null;
}

/** Un resguardo con las palabras que la planta le puso a sus dos estados, o «activa» si no tiene. */
function guard(signal: Signal, value: Value, catalog: Catalog): string {
  const variable = catalog.process_context?.variables.find(
    (each) => each.signal_id === signal.signal_id && each.states !== undefined,
  );
  const state = `${variable?.states ?? ''}.${value}`;
  if (variable === undefined || !hasLabel('process_state_pair', state))
    return fill(`scr04_measure.signal_${value}`, { signal: nameOf(signal) });
  return fill(variable.states === 'yes_no' ? 'scr04_measure.state_yes_no' : 'scr04_measure.state', {
    signal: signalName(variable.description_es, variable.code),
    state: labelInline('process_state_pair', state),
  });
}

interface GuardRow {
  readonly signal: Signal;
  readonly value: Value;
}

/** Las señales concretas de la regla; vacía si no lleva y `null` si alguna no se conoce. */
function rowsOf(value: unknown, catalog: Catalog): readonly GuardRow[] | null {
  if (value === undefined) return [];
  if (!Array.isArray(value) || value.length === 0) return null;
  const rows: GuardRow[] = [];
  for (const each of value) {
    const row = fields(each);
    const signal = catalog.signals.find(({ signal_id: id }) => id === row?.signal_id);
    if (row === null || !exactly(row, 'signal_id', 'value') || !isValue(row.value)) return null;
    if (signal?.role !== 'guard') return null;
    rows.push({ signal, value: row.value });
  }
  return rows;
}

/** ¿Tiene la regla la forma de su familia en el contrato? */
function fits(name: string, conditions: ReadonlySet<string>, rows: readonly GuardRow[]): boolean {
  const family = Object.hasOwn(FAMILIES, name) ? FAMILIES[name] : undefined;
  if (family === undefined || !conditions.has('presence')) return false;
  // `guard_bypass` sobre señales concretas: solo presencia, con sus señales puestas (v1.7.0).
  if (name === 'guard_bypass' && conditions.size === 1)
    return rows.length > 0 && rows.every(({ value }) => value === 'asserted');
  const known = new Set(['presence', family.needs, family.allows]);
  return (
    conditions.has(family.needs) &&
    [...conditions].every((each) => known.has(each)) &&
    (rows.length === 0 || family.rows)
  );
}

/** Cuándo se cuenta la situación de `standard`, o `null` si su regla no se sabe decir. */
export function situationOf(
  standard: Pick<Standard, 'family' | 'predicate'>,
  catalog: Catalog,
): Situation | null {
  const predicate = fields(standard.predicate);
  if (predicate === null || Object.keys(predicate).some((key) => !PREDICATE.has(key))) return null;
  const conditions = conditionsOf(predicate.all_of);
  const rows = rowsOf(predicate.guard_conditions, catalog);
  const held = predicate.min_duration_ms;
  if (conditions === null || rows === null || typeof held !== 'number' || held < 0) return null;
  if (!fits(standard.family, conditions, rows)) return null;
  const withRole = (role: Signal['role']) =>
    catalog.signals.filter((signal) => signal.role === role);
  const unwired = (signal: Signal) => signal.no_data === true;
  const blind = new Set(rows.map(({ signal }) => signal).filter(unwired));
  const parts: (string | null)[] = [];
  /**
   * Un rol basta con una de sus señales (`any`) o las necesita todas. Con `any`, las que tienen dato
   * siguen pudiendo cumplirla; si las necesita todas, una sin dato ya la deja sin saberse (BR-BOR-13
   * y 14).
   */
  const say = (signals: readonly Signal[], part: string | null, needs: 'any' | 'all') => {
    if (needs === 'all' || signals.every(unwired))
      signals.filter(unwired).forEach((signal) => blind.add(signal));
    // Una condición sobre un rol sin ninguna señal no se cumple nunca: no hay qué decir de ella.
    parts.push(signals.length === 0 ? null : part);
  };
  if (conditions.has('start_command:asserted'))
    say(withRole('start_command'), fill('scr04_measure.start'), 'any');
  const energy = withRole('energy');
  for (const value of ['asserted', 'deasserted'] as const)
    // Sin energía pide que ninguna la tenga: una sin dato no deja saberlo.
    if (conditions.has(`energy:${value}`))
      say(energy, machine(energy, value), value === 'asserted' ? 'any' : 'all');
  if (conditions.has('guard:asserted')) {
    const guards = withRole('guard');
    const only = guards.length === 1 ? guards[0] : undefined;
    say(
      guards,
      only === undefined ? fill('scr04_measure.guards') : guard(only, 'asserted', catalog),
      'all',
    );
  }
  parts.push(...rows.map(({ signal, value }) => guard(signal, value, catalog)));
  const said = parts.filter((part) => part !== null);
  if (said.length === 0 || said.length < parts.length) return null;
  const all = capitalized(said.join(', '));
  return {
    when:
      held === 0
        ? fill('scr04_measure.sentence', { conditions: all })
        : fill('scr04_measure.sentence_held', { conditions: all, duration: spell(held) }),
    blocked:
      blind.size === 0
        ? null
        : counted('scr04_measure.no_data', blind.size, {
            signals: conjunction([...blind].map((signal) => `«${nameOf(signal)}»`)),
          }),
  };
}
