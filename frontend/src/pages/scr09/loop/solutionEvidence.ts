/**
 * ¿Es evidencia de la solución? (A-143). La foto de un control temporal se guarda como una entrada de
 * evidencia de la acción, pero enseña qué protege hoy. Quien lea el expediente lo pregunta aquí:
 * `tests/unit/evidence_readers.test.ts` nombra a todos los lectores y falla si aparece otro.
 */
import { recordContent, type LedgerRecord } from '@/ports/scr09Closure';

const text = (value: unknown) => (typeof value === 'string' ? value : '');

export const controlsIn = (records: readonly LedgerRecord[]) =>
  records.filter((record) => record.record_type === 'interim_control_recorded').map(recordContent);

const isEntry = (record: LedgerRecord) => record.record_type === 'action_evidence_added';

/** Las entradas que son la foto de un control temporal. */
export function controlPhotos(records: readonly LedgerRecord[]): ReadonlySet<LedgerRecord> {
  const cited = new Set(controlsIn(records).map((content) => text(content.evidence_entry_id)));
  return new Set(
    records.filter(
      (record) => isEntry(record) && cited.has(text(recordContent(record).evidence_entry_id)),
    ),
  );
}

/** Una evidencia de la solución, como está en el expediente. */
export interface RecordedEvidence {
  readonly entryId: string;
  readonly actionId: string;
  readonly description: string;
  readonly role: string;
  readonly note: string | null;
  readonly performedAt: string;
  readonly addedAt: string;
  readonly attachments: number;
}

/** Las evidencias de la solución de `actionId`, en el orden del expediente. */
export function evidenceOf(
  records: readonly LedgerRecord[],
  actionId: string,
): readonly RecordedEvidence[] {
  const photos = controlPhotos(records);
  return records
    .filter(
      (record) =>
        isEntry(record) && recordContent(record).action_id === actionId && !photos.has(record),
    )
    .sort((a, b) => a.chain_sequence - b.chain_sequence)
    .map((record) => {
      const content = recordContent(record);
      return {
        entryId: text(content.evidence_entry_id),
        actionId,
        description: text(content.description),
        role: text(content.performed_by_role),
        note: typeof content.verification_note === 'string' ? content.verification_note : null,
        performedAt: text(content.performed_at),
        addedAt: text(content.added_at) || record.received_at,
        attachments: Array.isArray(content.attachments) ? content.attachments.length : 0,
      };
    });
}
