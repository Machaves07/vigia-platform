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
  type DeclarationBody,
  type EvidenceBody,
  type LedgerRecord,
  type ReopeningBody,
} from '@/ports/scr09Closure';
import { useSafeWrite, type Sent } from '@/pages/shared/safeWrite';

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

/** Una evidencia de la acción, como está en el expediente. */
export interface RecordedEvidence {
  readonly entryId: string;
  readonly actionId: string;
  readonly description: string;
  readonly role: string;
  readonly performedAt: string;
  readonly addedAt: string;
  readonly attachments: number;
}

/** Las evidencias de `actionId`, en el orden del expediente. */
export function evidenceOf(
  records: readonly LedgerRecord[],
  actionId: string,
): readonly RecordedEvidence[] {
  return records
    .filter(
      (record) =>
        record.record_type === 'action_evidence_added' &&
        recordContent(record).action_id === actionId,
    )
    .sort((a, b) => a.chain_sequence - b.chain_sequence)
    .map((record) => {
      const content = recordContent(record);
      return {
        entryId: text(content.evidence_entry_id),
        actionId,
        description: text(content.description),
        role: text(content.performed_by_role),
        performedAt: text(content.performed_at),
        addedAt: text(content.added_at) || record.received_at,
        attachments: Array.isArray(content.attachments) ? content.attachments.length : 0,
      };
    });
}

/** La evidencia enviada, si ya está en el expediente: nueva, de la misma persona e igual. */
export function evidenceIn(
  records: readonly LedgerRecord[],
  { body, before }: Pick<Sent<EvidenceBody, readonly string[]>, 'body' | 'before'>,
  actionId: string,
  userId: string,
): RecordedEvidence | null {
  const mine = records.filter((record) => userOf(recordContent(record).added_by) === userId);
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

const declarationsOf = (records: readonly LedgerRecord[]) =>
  records.filter((record) => record.record_type === 'unclosable_state_declared').map(recordContent);

export const declarationIds = (records: readonly LedgerRecord[]): readonly string[] =>
  declarationsOf(records).map((content) => text(content.declaration_id));

/** La declaración enviada, si ya está en el expediente: nueva, de la misma persona e igual. */
export function declarationIn(
  records: readonly LedgerRecord[],
  { body, before }: Pick<Sent<DeclarationBody, readonly string[]>, 'body' | 'before'>,
  userId: string,
): string | null {
  const mine = declarationsOf(records).find(
    (content) =>
      !before.includes(text(content.declaration_id)) &&
      userOf(content.signer) === userId &&
      same(text(content.evaluated_alternative), body.evaluated_alternative) &&
      same(text(content.compensatory_measure), body.compensatory_measure),
  );
  return mine === undefined ? null : text(mine.declaration_id);
}

/** `before`: las declaraciones que ya tenía. */
export function useDeclarationWrite(detail: FindingDetail, person: LoopPerson) {
  return useSafeWrite<DeclarationBody, readonly string[], string, readonly LedgerRecord[]>({
    write: async (body) => {
      const done = await closurePort.declare.write({
        path: { finding_state_id: detail.finding_state_id },
        body,
      });
      return done.declaration_id;
    },
    read: () => recordsOf(detail, person),
    find: (records, sent) => declarationIn(records, sent, person.userId),
    invalidates: { screen: 'scr09', resources: ['findings', 'unclosable', 'ledger_records'] },
  });
}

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
export type DeclarationSent = Sent<DeclarationBody, readonly string[]>;
export type ClosureSent = Sent<ClosureBody, readonly string[]>;
export type EvidenceAttachment = NonNullable<EvidenceBody['attachments']>[number];
