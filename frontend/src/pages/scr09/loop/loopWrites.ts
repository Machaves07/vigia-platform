/**
 * Las escrituras del lazo que no se deshacen (acción, evidencia, cierre y reapertura), cada una con
 * su forma de reconocer lo suyo si la respuesta se pierde (`useSafeWrite`). Las usa la observación en
 * cuatro pasos (A-141); el servidor decide si cada paso existe (BR-APP-43).
 *
 * El detalle no dice quién comprometió una acción: la propia se reconoce por ser nueva, con el mismo
 * tipo, la misma descripción y el mismo responsable. La evidencia y el cierre sí llevan a su autor en
 * el expediente.
 */
import { classifyPort, type ActionBody, type FindingDetail } from '@/ports/scr09Classify';
import {
  closurePort,
  readHistory,
  recordContent,
  type ClosureBody,
  type EvidenceBody,
  type InterimControlBody,
  type LedgerRecord,
  type ReopeningBody,
} from '@/ports/scr09Closure';
import { useSafeWrite, type Sent } from '@/pages/shared/safeWrite';
import { controlsIn, evidenceOf, type RecordedEvidence } from './solutionEvidence';

/** La acción que quedó comprometida. */
export interface Committed {
  readonly actionId: string;
  readonly dueAt: string;
  readonly lifecycle: string;
}

/** Lo que distingue a la acción que se envía de las que ya había. */
export interface BeforeAction {
  readonly actionIds: readonly string[];
  /** El nombre del responsable elegido, como lo da la lista. */
  readonly assigneeName: string;
}

const same = (a: string | null | undefined, b: string | null | undefined) =>
  (a ?? '').normalize('NFC') === (b ?? '').normalize('NFC');

/** La acción enviada, si ya está en `detail`. */
export function committedIn(
  detail: FindingDetail,
  {
    body,
    before,
  }: Pick<
    Sent<Pick<ActionBody, 'action_type' | 'action_description'>, BeforeAction>,
    'body' | 'before'
  >,
): Committed | null {
  const mine = detail.actions.find(
    (each) =>
      !before.actionIds.includes(each.action_id) &&
      each.action_type === body.action_type &&
      same(each.action_description, body.action_description) &&
      same(each.assignee_display_name, before.assigneeName),
  );
  return mine === undefined
    ? null
    : { actionId: mine.action_id, dueAt: mine.due_at, lifecycle: detail.lifecycle_state };
}

const readDetail = (findingId: string) =>
  classifyPort.detail.read({ path: { finding_state_id: findingId } });

const committed = (done: {
  readonly action_id: string;
  readonly due_at: string;
  readonly lifecycle_state: string;
}): Committed => ({
  actionId: done.action_id,
  dueAt: done.due_at,
  lifecycle: done.lifecycle_state,
});

export function useActionWrite(findingId: string) {
  return useSafeWrite<ActionBody, BeforeAction, Committed, FindingDetail>({
    write: async (body) =>
      committed(await classifyPort.assign.write({ path: { finding_state_id: findingId }, body })),
    read: () => readDetail(findingId),
    find: committedIn,
    invalidates: { screen: 'scr09', resources: ['actions', 'findings'] },
  });
}

export function useReopeningWrite(findingId: string) {
  return useSafeWrite<ReopeningBody, BeforeAction, Committed, FindingDetail>({
    write: async (body) =>
      committed(await closurePort.reopen.write({ path: { finding_state_id: findingId }, body })),
    read: () => readDetail(findingId),
    find: committedIn,
    invalidates: {
      screen: 'scr09',
      resources: ['findings', 'actions', 'unclosable', 'ledger_records'],
    },
  });
}

const text = (value: unknown) => (typeof value === 'string' ? value : '');
const userOf = (value: unknown) =>
  typeof value === 'object' && value !== null && 'user_id' in value ? text(value.user_id) : '';

/** La evidencia enviada, si ya está en el expediente: nueva, de la misma persona e igual. */
export function evidenceIn(
  records: readonly LedgerRecord[],
  { body, before }: Pick<Sent<EvidenceBody, readonly string[]>, 'body' | 'before'>,
  actionId: string,
  userId: string,
): RecordedEvidence | null {
  // Los controles se quedan: sin ellos no se sabe qué entradas son su foto.
  const mine = records.filter(
    (record) =>
      record.record_type === 'interim_control_recorded' ||
      userOf(recordContent(record).added_by) === userId,
  );
  return (
    evidenceOf(mine, actionId).find(
      (each) =>
        !before.includes(each.entryId) &&
        same(each.description, body.description) &&
        same(each.role, body.performed_by_role),
    ) ?? null
  );
}

export interface LoopPerson {
  readonly organizationId: string;
  readonly userId: string;
}

/** `before`: las evidencias que la acción ya tenía. */
export function useEvidenceWrite(
  detail: FindingDetail | undefined,
  actionId: string,
  person: LoopPerson,
) {
  return useSafeWrite<EvidenceBody, readonly string[], RecordedEvidence, readonly LedgerRecord[]>({
    write: async (body) => {
      const done = await closurePort.evidence.write({ path: { action_id: actionId }, body });
      return {
        entryId: done.evidence_entry_id,
        actionId,
        description: body.description,
        role: body.performed_by_role,
        note: body.verification_note ?? null,
        performedAt: body.performed_at,
        addedAt: done.added_at,
        attachments: done.attachment_ids.length,
      };
    },
    read: () => recordsOf(detail, person),
    find: (records, sent) => evidenceIn(records, sent, actionId, person.userId),
    invalidates: { screen: 'scr09', resources: ['actions', 'findings', 'ledger_records'] },
  });
}

/** El control enviado, si ya está en el expediente: nuevo, de la misma persona e igual. */
export function controlIn(
  records: readonly LedgerRecord[],
  { body, before }: Pick<Sent<InterimControlBody, readonly string[]>, 'body' | 'before'>,
  actionId: string,
  userId: string,
): string | null {
  const mine = controlsIn(records).find(
    (content) =>
      content.action_id === actionId &&
      !before.includes(text(content.control_id)) &&
      userOf(content.verified_by) === userId &&
      content.protection === body.protection &&
      content.missing === body.missing &&
      same(text(content.protection_detail), body.protection_detail) &&
      same(text(content.missing_detail), body.missing_detail),
  );
  return mine === undefined ? null : text(mine.control_id);
}

/** `before`: los controles que ya había en el expediente de la observación. */
export function useControlWrite(
  detail: FindingDetail | undefined,
  actionId: string,
  person: LoopPerson,
) {
  return useSafeWrite<InterimControlBody, readonly string[], string, readonly LedgerRecord[]>({
    // La foto va en la misma petición: queda con su control o no queda (A-143).
    write: async (body) => {
      const done = await closurePort.interimControl.write({ path: { action_id: actionId }, body });
      return done.control_id;
    },
    read: () => recordsOf(detail, person),
    find: (records, sent) => controlIn(records, sent, actionId, person.userId),
    invalidates: { screen: 'scr09', resources: ['actions', 'findings', 'ledger_records'] },
  });
}

export const controlIds = (records: readonly LedgerRecord[]): readonly string[] =>
  controlsIn(records).map((content) => text(content.control_id));

/** El cierre que quedó firmado. */
export interface Closed {
  readonly closureId: string;
  readonly signedAt: string;
}

const closuresOf = (records: readonly LedgerRecord[]) =>
  records.filter((record) => record.record_type === 'closure').map(recordContent);

export const closureIds = (records: readonly LedgerRecord[]): readonly string[] =>
  closuresOf(records).map((content) => text(content.closure_id));

/** El cierre enviado, si ya está en el expediente: nuevo, firmado por la misma persona e igual. */
export function closureIn(
  records: readonly LedgerRecord[],
  { body, before }: Pick<Sent<ClosureBody, readonly string[]>, 'body' | 'before'>,
  userId: string,
): Closed | null {
  const mine = closuresOf(records).find(
    (content) =>
      !before.includes(text(content.closure_id)) &&
      userOf(content.signer) === userId &&
      same(text(content.closure_description), body.closure_description),
  );
  return mine === undefined
    ? null
    : { closureId: text(mine.closure_id), signedAt: text(mine.signed_at) };
}

/** `before`: los cierres que ya tenía (una reabierta conserva el anterior). */
export function useClosureWrite(detail: FindingDetail | undefined, person: LoopPerson) {
  return useSafeWrite<ClosureBody, readonly string[], Closed, readonly LedgerRecord[]>({
    write: async (body) => {
      const done = await closurePort.close.write({
        path: { finding_state_id: detail?.finding_state_id ?? '' },
        body,
      });
      return { closureId: done.closure_id, signedAt: done.signed_at };
    },
    read: () => recordsOf(detail, person),
    find: (records, sent) => closureIn(records, sent, person.userId),
    invalidates: { screen: 'scr09', resources: ['findings', 'actions', 'ledger_records'] },
  });
}

function recordsOf(
  detail: FindingDetail | undefined,
  { organizationId }: LoopPerson,
): Promise<readonly LedgerRecord[]> {
  if (detail === undefined) return Promise.reject(new TypeError('Sin la observación.'));
  return readHistory(detail, organizationId, new AbortController().signal);
}

export type ActionSent = Sent<ActionBody, BeforeAction>;
export type ReopeningSent = Sent<ReopeningBody, BeforeAction>;
export type EvidenceSent = Sent<EvidenceBody, readonly string[]>;
export type ControlSent = Sent<InterimControlBody, readonly string[]>;
export type ClosureSent = Sent<ClosureBody, readonly string[]>;
export type EvidenceAttachment = NonNullable<EvidenceBody['attachments']>[number];
