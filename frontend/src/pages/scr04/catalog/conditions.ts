/**
 * Condiciones sobre señales concretas del predicado (v1.2.0 y v1.7.0; TASK-628, V3.2): hasta dos
 * filas «señal de resguardo y valor» en ``coexistence`` y ``startup_transition``, y la forma nueva de
 * ``guard_bypass`` («persona dentro con la puerta cerrada»: solo presencia y de 1 a 2 señales
 * afirmadas, sin energía). Puro: compone el predicado que viaja tal cual; el validador Ajv del
 * contrato sigue siendo el oráculo (``parsePredicate``).
 */
import { text } from '@/texts';
import { label } from '@/texts/labels';

export const MAX_CONDITIONS = 2;

export type ConditionValue = 'asserted' | 'deasserted';

export interface ConditionRow {
  readonly signal_id: string;
  readonly value: ConditionValue;
}

export interface ZoneSignal {
  readonly signal_id: string;
  readonly code: string;
  readonly description_es: string;
  readonly role: string;
}

/** ``<índice>`` → clave del texto del problema de esa fila. */
export type ConditionIssues = ReadonlyMap<number, string>;

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

/** Solo las señales de rol ``guard`` de la zona (regla 6): las demás nunca se ofrecen. */
export function guardSignals(signals: readonly ZoneSignal[]): ZoneSignal[] {
  return signals.filter((signal) => signal.role === 'guard');
}

/** El predicado como objeto si el texto es JSON (aunque el contrato aún no lo acepte). */
export function predicateObject(source: string): Record<string, unknown> | null {
  try {
    const value: unknown = JSON.parse(source);
    return typeof value === 'object' && value !== null && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

export function conditionRows(predicate: Record<string, unknown> | null): ConditionRow[] {
  const conditions = predicate?.guard_conditions;
  if (!Array.isArray(conditions)) return [];
  return conditions.map((value: unknown) => {
    const condition = record(value);
    return {
      signal_id: typeof condition.signal_id === 'string' ? condition.signal_id : '',
      value: condition.value === 'deasserted' ? 'deasserted' : 'asserted',
    };
  });
}

/** ¿Es la forma nueva de ``guard_bypass`` (``all_of`` es solo presencia)? */
export function isSignalBypass(predicate: Record<string, unknown> | null): boolean {
  const allOf = predicate?.all_of;
  return Array.isArray(allOf) && allOf.length === 1 && 'presence' in record(allOf[0]);
}

/** Familias que admiten condiciones sobre señales concretas sin cambiar de forma. */
export function acceptsConditions(family: string): boolean {
  return family === 'coexistence' || family === 'startup_transition';
}

/** El predicado con ``rows`` como ``guard_conditions`` (sin filas, sin el campo). */
export function withConditions(
  predicate: Record<string, unknown>,
  rows: readonly ConditionRow[],
): Record<string, unknown> {
  const rest = Object.fromEntries(
    Object.entries(predicate).filter(([key]) => key !== 'guard_conditions'),
  );
  return rows.length === 0
    ? rest
    : {
        ...rest,
        guard_conditions: rows.map((row) => ({ signal_id: row.signal_id, value: row.value })),
      };
}

/** La forma nueva de ``guard_bypass`` con esas señales afirmadas (v1.7.0). */
export function signalBypass(rows: readonly ConditionRow[]): Record<string, unknown> {
  return {
    all_of: [{ presence: true }],
    min_duration_ms: 0,
    guard_conditions: rows.map((row) => ({ signal_id: row.signal_id, value: 'asserted' })),
  };
}

/** Las reglas de las filas, en vivo: señal elegida, de resguardo y sin repetir (regla 8). */
export function conditionIssues(
  rows: readonly ConditionRow[],
  signals: readonly ZoneSignal[],
): ConditionIssues {
  const guards = new Set(guardSignals(signals).map((signal) => signal.signal_id));
  const seen = new Map<string, number>();
  for (const row of rows) seen.set(row.signal_id, (seen.get(row.signal_id) ?? 0) + 1);
  const issues = new Map<number, string>();
  rows.forEach((row, index) => {
    if (row.signal_id === '') issues.set(index, 'scr04.catalog.condition_choose_signal');
    else if (!guards.has(row.signal_id)) issues.set(index, 'scr04.catalog.condition_not_guard');
    else if ((seen.get(row.signal_id) ?? 0) > 1)
      issues.set(index, 'scr04.catalog.condition_repeated');
  });
  return issues;
}

/** «Presencia afirmada · Energía: afirmada · P1-CERRADA no afirmada (abierta)». */
export function predicateLine(source: object, signals: readonly ZoneSignal[]): string {
  const predicate = record(source);
  const parts: string[] = [];
  const allOf = predicate.all_of;
  if (Array.isArray(allOf))
    for (const value of allOf) {
      const condition = record(value);
      if ('presence' in condition) parts.push(text('scr04.catalog.presence'));
      else
        parts.push(
          `${label('signal_role', String(condition.signal_role))}: ${label('signal_value', String(condition.value))}`,
        );
    }
  // La conjunción es conmutativa: el orden de lectura no depende del orden guardado.
  const conditions = conditionRows(predicate).map((row) => {
    const signal = signals.find((item) => item.signal_id === row.signal_id);
    return `${signal === undefined ? text('scr04.catalog.condition_unknown_signal') : signal.code} ${text(`scr04.catalog.condition_${row.value}`)}`;
  });
  return [...parts.sort(), ...conditions.sort()].join(' · ');
}
