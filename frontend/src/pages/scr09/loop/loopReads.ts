/**
 * Lo que los pasos del lazo leen además del hallazgo, y las reglas que comparten con las pantallas de
 * SCR-09: la configuración de la planta, su política, el expediente y la última acción de la zona. El
 * puerto es de SCR-09 y solo lo toca este lado (BR-APP-62).
 */
import type { LoopContext } from '../classify/common';
import { classifyPort, type FindingDetail, type LoopConfiguration } from '@/ports/scr09Classify';
import { closurePort, readHistory, recordContent, type LedgerRecord } from '@/ports/scr09Closure';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';

export { ACTION_TYPES, closureClock, closureNotice, type LedgerRecord } from '@/ports/scr09Closure';
export type { LoopConfiguration } from '@/ports/scr09Classify';

type Reading = Pick<LoopContext, 'scope' | 'concession' | 'permissions'>;

const CONFIGURATION = 'GET /loop/plants/{plant_id}/configuration';
const POLICY = 'GET /plants/{plant_id}/policy';
const RECORDS = 'GET /ledger/records';

/** El plazo por defecto, sus límites y el calendario laboral de la planta. */
export function useLoopConfiguration(context: Reading, plantId: string) {
  return useScreenQuery<LoopConfiguration>({
    key: screenKey({
      screen: 'scr09',
      operation: CONFIGURATION,
      scope: context.scope,
      concession: context.concession,
      params: { plant_id: plantId },
    }),
    policy: policyFor(CONFIGURATION),
    enabled: context.permissions.includes('hierarchy.read') && plantId !== '',
    read: ({ signal }) => classifyPort.configuration.read({ path: { plant_id: plantId } }, signal),
  });
}

/** La política de la planta para lo que no se puede cerrar; `loaded` dice si la hay. */
export function usePlantPolicy(context: Reading, plantId: string) {
  return useScreenQuery({
    key: screenKey({
      screen: 'scr09',
      operation: POLICY,
      scope: context.scope,
      concession: context.concession,
      params: { plant_id: plantId },
    }),
    policy: policyFor(POLICY),
    enabled: context.permissions.includes('hierarchy.read'),
    read: ({ signal }) => closurePort.policy.read({ path: { plant_id: plantId } }, signal),
  });
}

/**
 * El expediente del hallazgo (evidencias, cierres, declaraciones), una lectura auditada por apertura.
 * Solo si su estado tiene algo en él.
 */
export function useLoopRecords(
  context: Pick<LoopContext, 'scope' | 'concession' | 'organizationId'>,
  detail: FindingDetail | undefined,
  opening: number,
  enabled: boolean,
) {
  return useScreenQuery<readonly LedgerRecord[]>({
    key: screenKey({
      screen: 'scr09',
      operation: RECORDS,
      scope: context.scope,
      concession: context.concession,
      params: {
        finding_state_id: detail?.finding_state_id ?? '',
        plant_id: detail?.plant_id ?? '',
        zone_id: detail?.zone_id ?? '',
        opening,
      },
    }),
    policy: policyFor(RECORDS),
    enabled: enabled && detail !== undefined,
    read: ({ signal }) =>
      detail === undefined
        ? Promise.resolve([])
        : readHistory(detail, context.organizationId, signal),
  });
}

/** Una acción que se puede copiar: se revisa y se registra como cualquier otra. */
export interface ReusableAction {
  readonly type: string;
  readonly description: string;
  readonly days: number | null;
  readonly assigneeId: string;
  readonly assigneeName: string;
}

async function readLastAction(
  plantId: string,
  zoneId: string,
  signal: AbortSignal,
): Promise<ReusableAction | null> {
  let last: LedgerRecord | null = null;
  let cursor: { readonly received_at: string; readonly record_id: string } | null = null;
  do {
    const page = await closurePort.records.read(
      {
        query: {
          plant_id: plantId,
          zone_id: zoneId,
          record_type: ['action_assigned'],
          page_size: 200,
          ...(cursor === null
            ? {}
            : { after_received_at: cursor.received_at, after_record_id: cursor.record_id }),
        },
      },
      signal,
    );
    last = page.items.findLast((record) => record.scope.zone_id === zoneId) ?? last;
    cursor = page.next_cursor;
  } while (cursor !== null);
  if (last === null) return null;
  const content = recordContent(last);
  const field = (name: string) => {
    const value = content[name];
    return typeof value === 'string' ? value : '';
  };
  return field('action_description') === ''
    ? null
    : {
        type: field('action_type'),
        description: field('action_description'),
        days: typeof content.deadline_days === 'number' ? content.deadline_days : null,
        assigneeId: field('assignee_user_id'),
        assigneeName: field('assignee_display_name'),
      };
}

/** La última acción de la zona: una lectura auditada por zona y sesión, no por observación. */
export function useLastAction(
  context: Pick<LoopContext, 'scope' | 'concession'>,
  place: { readonly plantId: string; readonly zoneId: string },
  enabled: boolean,
) {
  return useScreenQuery<ReusableAction | null>({
    key: screenKey({
      screen: 'scr09',
      operation: RECORDS,
      scope: context.scope,
      concession: context.concession,
      params: { plant_id: place.plantId, zone_id: place.zoneId, record_type: 'action_assigned' },
    }),
    policy: policyFor(RECORDS),
    enabled,
    read: ({ signal }) => readLastAction(place.plantId, place.zoneId, signal),
  });
}
