/**
 * Registrar una clasificación (SUP-U05-03), lo común a los dos sitios donde se responde: «Clasificar»
 * de SCR-09 y la observación del día de SCR-13 (A-139). Aquí están lo que se envía, lo que falta
 * antes de enviarlo, los rechazos del servidor y qué cambia en el lazo; cada pantalla pone sus
 * palabras. El servidor decide (BR-APP-43).
 */
import { reasonIssueKey, submittedText } from '@/components/ReasonField/ReasonField';
import type { Notice } from '@/components/NoticeStack/notice';
import { findingAccess, RESUMING_STATE } from '@/pages/shared/FindingActions';
import { resolveDoubtful } from '@/pages/shared/resolveDoubtful';
import {
  useSafeWrite,
  type SafeWrite,
  type Sent as SafeSent,
  type WriteEnd,
} from '@/pages/shared/safeWrite';
import {
  CLASSIFICATION_REASON_LIMITS,
  classifyPort,
  localFailure,
  loopIsOpen,
  writeNotice,
  type ClassificationBody,
  type FindingDetail,
} from '@/ports/scr09Classify';
import { useUiSession } from '@/state/session';

import { resolvedIn } from './doubtful';

const REASON_FIELDS: Readonly<Record<string, string>> = {
  loop_reason_required: 'reason_text',
  loop_reason_too_short: 'reason_text',
  loop_blocked_vocabulary_term: 'reason_text',
  loop_person_attribution_detected: 'reason_text',
};

/** Lo escrito y aún sin registrar. */
export interface Draft {
  readonly outcome: string;
  readonly category: string;
  readonly reason: string;
  /** Se declara que el motivo justifica cambiar una clasificación ya registrada. */
  readonly reinforced: boolean;
}

export const EMPTY_DRAFT: Draft = { outcome: '', category: '', reason: '', reinforced: false };

/** Lo que se envía, o `null` si falta la salida, la categoría o un motivo que el servidor admita. */
export function bodyOf({
  outcome,
  category,
  reason,
  reinforced,
}: Draft): ClassificationBody | null {
  return outcome === '' ||
    category === '' ||
    reasonIssueKey(reason, CLASSIFICATION_REASON_LIMITS, { loopText: true }) !== null
    ? null
    : {
        outcome,
        reason_category: category,
        reason_text: submittedText(reason),
        reinforced_reason: reinforced,
      };
}

export interface Standing {
  /** Se resuelve en la cola de revisión, no con una clasificación. */
  readonly inReview: boolean;
  /** Ya tiene una respuesta: la nueva exige el motivo reforzado. */
  readonly reclassification: boolean;
  /** Reclasificarla como no confirmada suspende el lazo (BR-LAZ-24). */
  readonly suspends: boolean;
  /** Reclasificarla como confirmada lo reanuda. */
  readonly resumes: boolean;
}

/**
 * Qué es clasificar en `state`, el estado del servidor (VIG-359): un hallazgo confirmado en la cola
 * está abierto sin ninguna clasificación y, aun así, reclasificarlo exige el motivo reforzado.
 */
export function standingOf(state: string | null, previous: number): Standing {
  const access = state === null ? null : findingAccess(state);
  const reclassification = access === null ? previous > 0 : access.includes('reclassify');
  return {
    inReview: access?.includes('review_queue') ?? false,
    reclassification,
    suspends: reclassification && state !== null && loopIsOpen(state),
    resumes: reclassification && state === RESUMING_STATE,
  };
}

/** Un envío en duda; `before`, cuántas respuestas había. */
export type Sent = SafeSent<ClassificationBody, number>;
export type ClassificationEnd = WriteEnd<ClassificationBody, number, Recorded, FindingDetail>;

/** Lo registrado, lo diga el 201 o una comprobación posterior. */
export interface Recorded {
  /** De una dudosa, el de su resolución. */
  readonly classification_id: string;
  /** 0 en la respuesta de una dudosa, que no es una clasificación (7E). */
  readonly sequence_in_subject: number;
  readonly outcome: string;
  /** Cómo está el hallazgo ahora. */
  readonly lifecycle_state: string;
  readonly current_outcome: string | null;
  /** Entre que se abrió y se registró entró otra respuesta. */
  readonly overtaken: boolean;
}

/** ¿Está `sent` entre las respuestas de `detail`? Misma persona, mismo contenido y posterior. */
export function recordedIn(
  detail: FindingDetail,
  { body, before }: Sent,
  userId: string,
): Recorded | null {
  const later = detail.classifications.filter((each) => each.sequence_in_subject > before);
  const mine = later.find(
    (each) =>
      each.classified_by.user_id === userId &&
      each.outcome === body.outcome &&
      each.reason_category === body.reason_category &&
      each.reason_text.normalize('NFC') === (body.reason_text ?? '').normalize('NFC'),
  );
  if (mine === undefined) return null;
  return {
    classification_id: mine.classification_id,
    sequence_in_subject: mine.sequence_in_subject,
    outcome: mine.outcome,
    lifecycle_state: detail.lifecycle_state,
    current_outcome: detail.classification_outcome,
    overtaken: later.some(
      (each) =>
        each.sequence_in_subject < mine.sequence_in_subject &&
        each.classified_by.user_id !== userId,
    ),
  };
}

export interface ClassificationWrite {
  readonly pending: boolean;
  /** El rechazo del servidor, anclado a su campo o al formulario. */
  readonly notice: Notice | null;
  readonly local: ReturnType<typeof localFailure>;
  readonly reset: () => void;
  /** Envía `draft` si está completo y dice si salió (`SafeWrite.submit`). */
  readonly submit: (draft: Draft, before: number, then: ClassificationEnd) => boolean;
  readonly check: (sent: Sent, then: ClassificationEnd) => void;
  /** La escritura, para quien la sigue más allá de su pantalla. */
  readonly write: SafeWrite<ClassificationBody, number, Recorded, FindingDetail>;
}

/** Con `doubtful`, su `detection_id`: se responde una dudosa que espera en la cola (7E). */
export function useClassification(
  findingId: string,
  doubtful: string | null = null,
): ClassificationWrite {
  const { principal } = useUiSession();
  const path = { finding_state_id: findingId };
  const write = useSafeWrite<ClassificationBody, number, Recorded, FindingDetail>({
    write: async (body, before) => {
      if (doubtful !== null) {
        const outcome = body.outcome ?? '';
        const resolved = await resolveDoubtful(doubtful, {
          outcome,
          reason_category: body.reason_category ?? '',
          reason_text: body.reason_text ?? '',
        });
        return {
          classification_id: resolved.resolution_id,
          sequence_in_subject: 0,
          outcome,
          lifecycle_state: resolved.lifecycle_state,
          current_outcome: outcome,
          overtaken: false,
        };
      }
      const written = await classifyPort.classify.write({ path, body });
      return {
        classification_id: written.classification_id,
        sequence_in_subject: written.sequence_in_subject,
        outcome: written.outcome,
        lifecycle_state: written.lifecycle_state,
        current_outcome: written.outcome,
        overtaken: written.sequence_in_subject !== before + 1,
      };
    },
    read: () => classifyPort.detail.read({ path }),
    find: (detail, sent) => {
      const userId = principal?.user_id ?? '';
      return recordedIn(detail, sent, userId) ?? resolvedIn(detail, sent, userId);
    },
    invalidates: {
      screen: 'scr09',
      resources:
        doubtful === null
          ? ['classifications', 'findings']
          : ['classifications', 'findings', 'review_queue'],
    },
  });
  return {
    pending: write.pending,
    notice: writeNotice(write.error, REASON_FIELDS),
    local: localFailure(write.error),
    reset: write.reset,
    check: write.check,
    write,
    submit: (draft, before, then) => {
      const body = bodyOf(draft);
      return body !== null && write.submit(body, before, then);
    },
  };
}
