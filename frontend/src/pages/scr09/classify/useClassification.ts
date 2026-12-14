/**
 * Registrar una clasificación (SUP-U05-03), lo común a los dos sitios donde se responde: «Clasificar»
 * de SCR-09 y la observación del día de SCR-13 (A-139). Aquí están lo que se envía, lo que falta
 * antes de enviarlo, los rechazos del servidor y qué cambia en el lazo; cada pantalla pone sus
 * palabras. El servidor decide (BR-APP-43).
 */
import { useRef } from 'react';
import { reasonIssueKey, submittedText } from '@/components/ReasonField/ReasonField';
import type { Notice } from '@/components/NoticeStack/notice';
import { findingAccess, RESUMING_STATE } from '@/pages/shared/FindingActions';
import {
  CLASSIFICATION_REASON_LIMITS,
  classifyPort,
  localFailure,
  loopIsOpen,
  writeNotice,
  type ClassificationBody,
  type FindingDetail,
} from '@/ports/scr09Classify';
import { isPortError } from '@/ports/shared';
import { useScreenMutation } from '@/state/query';
import { useUiSession } from '@/state/session';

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

/** ¿Falta la salida, la categoría o un motivo que el servidor admita? */
function incomplete({ outcome, category, reason }: Draft): boolean {
  return (
    outcome === '' ||
    category === '' ||
    reasonIssueKey(reason, CLASSIFICATION_REASON_LIMITS, { loopText: true }) !== null
  );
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

/** Por qué no se sabe si un envío quedó registrado. */
type Doubt = 'timeout' | 'network' | 'server';

/**
 * Un fallo tras el que el servidor pudo haberla registrado: sin respuesta (tiempo agotado, corte), o
 * con un 5xx, que puede poner un intermediario o salir después de escribir. Lo que no llegó a salir
 * (sin conexión desde antes, un cuerpo que no cumple su esquema) y un rechazo 4xx no dejan duda.
 */
function doubtOf(error: unknown): Doubt | null {
  if (!isPortError(error)) return 'network';
  const { failure } = error;
  if (failure.kind === 'timeout') return 'timeout';
  if (failure.kind === 'network' || failure.kind === 'aborted') return 'network';
  if (failure.kind !== 'http') return null;
  if (failure.error.status === 408) return 'timeout';
  return failure.error.status >= 500 ? 'server' : null;
}

/** Un envío sin respuesta segura: lo que hace falta para reconocerlo después. */
export interface Sent {
  readonly body: ClassificationBody;
  /** Cuántas respuestas había al enviarlo. */
  readonly before: number;
  readonly why: Doubt;
}

/** Lo registrado, lo diga el 201 o una comprobación posterior. */
export interface Recorded {
  readonly classification_id: string;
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
  /**
   * Envía `draft` si está completo y dice si salió; mientras un envío sigue en vuelo, o en duda,
   * otro no hace nada. `before`: cuántas respuestas tiene el hallazgo.
   */
  readonly submit: (draft: Draft, before: number, then: ClassificationEnd) => boolean;
  /** Comprueba un envío en duda: una lectura del hallazgo, nunca otro envío. */
  readonly check: (sent: Sent, then: ClassificationEnd) => void;
}

export interface ClassificationEnd {
  /** Registrada: con el 201, sin esperar a volver a pedir lo que cambió, o al comprobarla. */
  readonly recorded?: (written: Recorded) => void;
  /** Registrada y con las lecturas que cambió ya pedidas. */
  readonly settled?: (written: Recorded) => void;
  /** El servidor la rechazó, con su `detail_code`, o no llegó a salir (`''`). */
  readonly rejected?: (code: string) => void;
  /** No se sabe si quedó: se está comprobando. */
  readonly doubted?: (sent: Sent) => void;
  /** Comprobado: no quedó. `detail` es lo que el servidor dice ahora. */
  readonly absent?: (detail: FindingDetail) => void;
  /** La comprobación tampoco llegó: sigue en duda. */
  readonly unchecked?: (sent: Sent) => void;
}

interface Sending {
  readonly body: ClassificationBody;
  readonly before: number;
  readonly then: ClassificationEnd;
}

export function useClassification(findingId: string): ClassificationWrite {
  const { principal } = useUiSession();
  const userId = principal?.user_id ?? '';
  const sending = useRef(false);

  const check = (sent: Sent, then: ClassificationEnd) => {
    sending.current = true;
    then.doubted?.(sent);
    classifyPort.detail.read({ path: { finding_state_id: findingId } }).then(
      (detail) => {
        sending.current = false;
        const found = recordedIn(detail, sent, userId);
        if (found === null) {
          then.absent?.(detail);
          return;
        }
        then.recorded?.(found);
        then.settled?.(found);
      },
      () => {
        then.unchecked?.(sent);
      },
    );
  };

  const mutation = useScreenMutation({
    write: async ({ body, before, then }: Sending): Promise<Recorded> => {
      try {
        const written = await classifyPort.classify.write({
          path: { finding_state_id: findingId },
          body,
        });
        const recorded: Recorded = {
          classification_id: written.classification_id,
          sequence_in_subject: written.sequence_in_subject,
          outcome: written.outcome,
          lifecycle_state: written.lifecycle_state,
          current_outcome: written.outcome,
          overtaken: written.sequence_in_subject !== before + 1,
        };
        then.recorded?.(recorded);
        return recorded;
      } catch (error) {
        // Aquí y no al final: las lecturas que se vuelven a pedir también pueden tardar o fallar.
        const why = doubtOf(error);
        if (why !== null) check({ body, before, why }, then);
        else {
          sending.current = false;
          then.rejected?.(
            isPortError(error) && error.failure.kind === 'http'
              ? (error.failure.error.detail_code ?? '')
              : '',
          );
        }
        throw error;
      }
    },
    invalidates: { screen: 'scr09', resources: ['classifications', 'findings'] },
  });
  // De un envío en duda habla la comprobación, no el error que la provocó.
  const error = mutation.error !== null && doubtOf(mutation.error) === null ? mutation.error : null;
  return {
    pending: mutation.status === 'pending',
    notice: writeNotice(error, REASON_FIELDS),
    local: localFailure(error),
    reset: mutation.reset,
    check,
    submit: (draft, before, then) => {
      // El botón tarda un ciclo en deshabilitarse: un doble clic llega antes.
      if (sending.current || incomplete(draft)) return false;
      sending.current = true;
      mutation
        .run({
          body: {
            outcome: draft.outcome,
            reason_category: draft.category,
            reason_text: submittedText(draft.reason),
            reinforced_reason: draft.reinforced,
          },
          before,
          then,
        })
        .then(
          (written) => {
            sending.current = false;
            then.settled?.(written);
          },
          // El fallo ya se contó al llegar.
          () => undefined,
        );
      return true;
    },
  };
}
