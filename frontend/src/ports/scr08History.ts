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

/**
 * Cuántas hay de cada estado por zona y las de riesgo controlado por día (A-141): `pages` veces los
 * días más recientes que da el servidor.
 */
export async function readClosedSummary(
  pages: number,
  signal: AbortSignal,
): Promise<ClosedSummary> {
  const read = (before: string | null) => historyPort.summary.read({ query: { before } }, signal);
  let summary = await read(null);
  for (let index = 1; index < pages && summary.next_before !== null; index++) {
    const earlier = await read(summary.next_before);
    summary = {
      ...earlier,
      controlled_days: [...summary.controlled_days, ...earlier.controlled_days],
    };
  }
  return summary;
}
