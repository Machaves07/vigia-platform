/**
 * Puerto de SCR-08 para el histórico de lo cerrado (TASK-586; O-11): `GET /loop/closed-findings`
 * (`findings.read`), los hallazgos cerrados y descartados del alcance, desde la proyección y sin
 * auditoría de consulta (BR-LAZ-09). Paginación por clave con el cursor opaco del servidor y 50
 * filas por página (BR-APP-53). Ninguna fila provoca lecturas auditadas: la ficha de vida se pide
 * solo al abrirla.
 */
import type { components, operations } from '@/client/schema';
import { defineScreenPort } from './base';
import { currentTransport } from './base/http';

export type ClosedFinding = components['schemas']['ClosedFindingOut'];
export type ClosedFindingsPage = components['schemas']['ClosedFindingsPageOut'];
export type ClosedSummary = components['schemas']['ClosedSummaryOut'];
export type HistoryFilters = Omit<
  NonNullable<operations['list_closed_findings_loop_closed_findings_get']['parameters']['query']>,
  'cursor' | 'limit'
>;

/**
 * Los tres estados del histórico (los únicos que admite el servidor en `lifecycle_state`,
 * `CLOSED_STATES` del lazo): desde laz_0050 también «Riesgo controlado» (TASK-619), que no es
 * pendiente pero sí se ve en la lista.
 */
export const HISTORY_STATES = ['closed', 'discarded', 'controlled_risk'] as const;

export const historyPort = defineScreenPort('SCR-08', {
  closed: {
    kind: 'read',
    status: 'fixed',
    operationId: 'list_closed_findings_loop_closed_findings_get',
    permission: 'findings.read',
  },
  summary: {
    kind: 'read',
    status: 'fixed',
    operationId: 'summarize_closed_findings_loop_closed_findings_summary_get',
    permission: 'findings.read',
  },
});

export function historyClock() {
  return currentTransport().clock;
}

/** Una página del histórico: el cursor viaja tal cual lo dio el servidor. */
export function readClosedPage(
  filters: HistoryFilters,
  cursor: string | null,
  limit: number,
  signal: AbortSignal,
): Promise<ClosedFindingsPage> {
  return historyPort.closed.read({ query: { ...filters, cursor, limit } }, signal);
}

/** Las primeras `pages` páginas, seguidas, de la más reciente a la más antigua (A-141). */
export async function readClosed(
  filters: HistoryFilters,
  pages: number,
  signal: AbortSignal,
  limit = 50,
): Promise<Pick<ClosedFindingsPage, 'items' | 'next_cursor'>> {
  const items: ClosedFinding[] = [];
  let cursor: string | null = null;
  for (let index = 0; index < pages; index++) {
    const page = await readClosedPage(filters, cursor, limit, signal);
    items.push(...page.items);
    if (page.next_cursor === null || page.next_cursor === cursor)
      return { items, next_cursor: null };
    cursor = page.next_cursor;
  }
  return { items, next_cursor: cursor };
}

/** Las que se cerraron en un mes (`aaaa-mm`, en la hora de su planta): cuántas por zona y cuáles. */
export async function readClosedIn(
  period: string,
  zoneIds: readonly string[],
  signal: AbortSignal,
) {
  const [summary, list] = await Promise.all([
    historyPort.summary.read({ query: { closed_in: period } }, signal),
    historyPort.closed.read(
      { query: { closed_in: period, zone_id: [...zoneIds], limit: 200 } },
      signal,
    ),
  ]);
  return {
    /** Cuántas, contadas por el servidor: la lista puede ir cortada. */
    total: summary.closed_in_month
      .filter((zone) => zoneIds.includes(zone.zone_id))
      .reduce((total, zone) => total + zone.closed, 0),
    /** Alguna planta no se pudo contar: el número es un mínimo. */
    partial: summary.partitions.length > 0 || list.partitions.length > 0,
    items: list.items,
  };
}

/**
 * Cuántas hay de cada estado por zona y las de riesgo controlado de los días más recientes (A-141).
 * Con `before`, solo los días anteriores a ese: los totales vienen una vez, en la primera.
 */
export function readClosedSummary(
  before: string | null,
  signal: AbortSignal,
): Promise<ClosedSummary> {
  return historyPort.summary.read({ query: { before } }, signal);
}
