/** El control temporal como está en el expediente, y sus fechas en días de la planta (A-143). */
import { recordContent, stringField, type LedgerRecord } from '@/pages/scr09/loop/loopReads';
import type { ControlDraft } from '../work';

export interface Control {
  readonly controlId: string;
  readonly actionId: string;
  readonly protection: string;
  readonly protectionDetail: string;
  readonly missing: string;
  readonly missingDetail: string;
  readonly verifiedAt: string;
  readonly reviewDueAt: string;
}

/** Los de `actionId`, en el orden del expediente: el último es el que vale. */
export function controlsOf(records: readonly LedgerRecord[], actionId: string): readonly Control[] {
  return records
    .filter(
      (record) =>
        record.record_type === 'interim_control_recorded' &&
        recordContent(record).action_id === actionId,
    )
    .sort((a, b) => a.chain_sequence - b.chain_sequence)
    .map((record) => {
      const content = recordContent(record);
      return {
        controlId: stringField(content.control_id),
        actionId,
        protection: stringField(content.protection),
        protectionDetail: stringField(content.protection_detail),
        missing: stringField(content.missing),
        missingDetail: stringField(content.missing_detail),
        verifiedAt: stringField(content.verified_at),
        reviewDueAt: stringField(content.review_due_at),
      };
    });
}

const DAY = 86_400_000;
const utc = (day: string) => Date.parse(`${day}T00:00:00Z`);

/** El día que cae `days` después de `day`. */
export const dayAfter = (day: string, days: number): string =>
  new Date(utc(day) + days * DAY).toISOString().slice(0, 10);

/** En cuántos días se revisa: `undefined`, los de la planta; `null`, el día elegido no vale. */
export function reviewDays(
  { reviewDay }: Pick<ControlDraft, 'reviewDay'>,
  today: string,
  most: number,
): number | null | undefined {
  if (reviewDay === null) return undefined;
  const days = Math.round((utc(reviewDay) - utc(today)) / DAY);
  return Number.isFinite(days) && days >= 1 && days <= most ? days : null;
}

/** Uno nuevo, o la revisión de `last`: lo que dijo, menos la comprobación, que hay que repetir. */
export const controlDraft = (last: Control | null): ControlDraft => ({
  protection: last?.protection ?? '',
  protectionDetail: last?.protectionDetail ?? '',
  works: '',
  missing: last?.missing ?? '',
  missingDetail: last?.missingDetail ?? '',
  reviewDay: null,
  attachments: [],
  photo: null,
});
