/**
 * Las lecturas de la reunión del mes (R-16). La exposición (el tiempo en zona de la serie, `in_zone`,
 * la misma del indicador mensual; A-154, E6) y los confirmados salen de la **misma** lectura que
 * «Mes», con los mismos días y la misma clave de caché; lo pendiente, de la de «Pendientes».
 */
import { periodOf } from '@/pages/scr13/metrics/periods';
import { readInbox } from '@/ports/scr08Findings';
import { readClosedIn } from '@/ports/scr08History';
import { readSummary, SUMMARY_ZONES, type MeasuredSummary } from '@/ports/scr13Measured';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';

import { scopeOf } from './sessionScope';

export type { PendingWork } from '@/ports/scr08Pending';
export { SUMMARY_ZONES };
export type { MeasuredSummary, MeasuredSummaryZone } from '@/ports/scr13Measured';

const SUMMARY = 'GET /accreditation/measured-exposure/summary';
const CLOSED = 'GET /loop/closed-findings';
const INBOX = 'GET /loop/findings';

/** Cuántas acciones se traen para enseñarlas; el número es siempre el del servidor. */
const LISTED = 200;

/** El mes de las zonas de la reunión, y las que no se pudieron leer. */
export type MonthExposure = MeasuredSummary & { readonly unread?: readonly string[] };

/**
 * En grupos de los que caben en una lectura (O-101). Si uno falla, los demás valen y se dice cuáles
 * faltan; si fallan todos, falla la lectura. Uno tras otro: ninguno compite con el resto.
 */
async function readMonth(
  from: string,
  to: string,
  zoneIds: readonly string[],
  signal: AbortSignal,
): Promise<MonthExposure> {
  const read: MeasuredSummary[] = [];
  const unread: string[] = [];
  let failure: Error | null = null;
  for (let at = 0; at < zoneIds.length; at += SUMMARY_ZONES) {
    const group = zoneIds.slice(at, at + SUMMARY_ZONES);
    try {
      read.push(await readSummary(from, to, group, signal));
    } catch (error) {
      if (signal.aborted) throw error;
      failure = error instanceof Error ? error : new Error('Resumen sin leer.', { cause: error });
      unread.push(...group);
    }
  }
  const [first] = read;
  if (first === undefined) throw failure ?? new Error('Resumen sin zonas.');
  return { ...first, zones: read.flatMap(({ zones }) => zones), unread };
}

/** `zoneIds`: las que se piden, o `null` si caben todas: entonces es la lectura de «Mes». */
export function useMonthExposure(
  period: string,
  zoneIds: readonly string[] | null,
  enabled: boolean,
) {
  const { principal } = useUiSession();
  const { from, to } = periodOf('month', `${period}-01`);
  const zones = zoneIds === null ? {} : { zones: [...zoneIds].sort().join(',') };
  return useScreenQuery<MonthExposure>({
    key: screenKey({
      screen: 'scr13',
      operation: SUMMARY,
      scope: principal?.organization.organization_id ?? '',
      concession: principal?.concession_id ?? null,
      params: { from, to, zone_id: null, ...zones },
    }),
    policy: policyFor(SUMMARY),
    enabled: enabled && (principal?.effective_permissions.includes('metrics.read') ?? false),
    read: ({ signal }) =>
      zoneIds === null ? readSummary(from, to, null, signal) : readMonth(from, to, zoneIds, signal),
  });
}

/** Las que se cerraron en el mes: cuántas por zona y cuáles. */
export function useClosedInMonth(period: string, zoneIds: readonly string[], enabled: boolean) {
  const { principal } = useUiSession();
  return useScreenQuery({
    key: screenKey({
      screen: 'scr08',
      operation: CLOSED,
      scope: scopeOf(principal),
      concession: principal?.concession_id ?? null,
      params: { closed_in: period, zones: [...zoneIds].sort().join(',') },
    }),
    policy: policyFor(CLOSED),
    enabled: enabled && (principal?.effective_permissions.includes('findings.read') ?? false),
    read: ({ signal }) => readClosedIn(period, zoneIds, signal),
  });
}

/** Las acciones abiertas, de la que vence antes a la que vence después. */
export function useOpenActions(zoneIds: readonly string[]) {
  const { principal } = useUiSession();
  return useScreenQuery({
    key: screenKey({
      screen: 'scr08',
      operation: INBOX,
      scope: scopeOf(principal),
      concession: principal?.concession_id ?? null,
      params: { open_actions: [...zoneIds].sort().join(',') },
    }),
    policy: policyFor(INBOX),
    enabled:
      zoneIds.length > 0 && (principal?.effective_permissions.includes('findings.read') ?? false),
    read: async ({ signal }) => {
      const page = await readInbox(
        {
          zone_id: [...zoneIds],
          lifecycle_state: ['overdue', 'action_assigned'],
          pending: true,
        },
        1,
        signal,
        LISTED,
      );
      const due = ({ due_at: at }: (typeof page.items)[number]) =>
        at === null ? Number.MAX_SAFE_INTEGER : Date.parse(at);
      return {
        items: [...page.items].sort((a, b) => due(a) - due(b)),
        /** Hay más de las que se trajeron. */
        more: page.next_cursor !== null,
        /** Alguna planta no se pudo leer. */
        partial: page.partitions.length > 0,
      };
    },
  });
}
