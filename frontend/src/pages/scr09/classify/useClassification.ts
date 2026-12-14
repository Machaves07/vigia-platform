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
  type Classification,
  type ClassificationBody,
} from '@/ports/scr09Classify';
import { isPortError } from '@/ports/shared';
import { useScreenMutation } from '@/state/query';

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

export interface ClassificationWrite {
  readonly pending: boolean;
  /** El rechazo del servidor, anclado a su campo o al formulario. */
  readonly notice: Notice | null;
  readonly local: ReturnType<typeof localFailure>;
  readonly reset: () => void;
  /**
   * Envía `draft` si está completo y dice si salió; mientras un envío sigue en vuelo, otro no hace
   * nada.
   */
  readonly submit: (draft: Draft, then: ClassificationEnd) => boolean;
}

interface ClassificationEnd {
  /** El servidor la registró (201), antes de volver a pedir lo que cambió. */
  readonly recorded?: (written: Classification) => void;
  /** Registrada y con las lecturas que cambió ya pedidas. */
  readonly settled?: (written: Classification) => void;
  /** Con el `detail_code` del rechazo, o `''` si no lo hay. */
  readonly rejected?: (code: string) => void;
}

export function useClassification(findingId: string): ClassificationWrite {
  const sending = useRef(false);
  const mutation = useScreenMutation({
    write: async ({ body, then }: { body: ClassificationBody; then: ClassificationEnd }) => {
      const written = await classifyPort.classify.write({
        path: { finding_state_id: findingId },
        body,
      });
      then.recorded?.(written);
      return written;
    },
    invalidates: { screen: 'scr09', resources: ['classifications', 'findings'] },
  });
  return {
    pending: mutation.status === 'pending',
    notice: writeNotice(mutation.error, REASON_FIELDS),
    local: localFailure(mutation.error),
    reset: mutation.reset,
    submit: (draft, then) => {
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
          then,
        })
        .then(
          (written) => {
            sending.current = false;
            then.settled?.(written);
          },
          (error: unknown) => {
            sending.current = false;
            then.rejected?.(
              isPortError(error) && error.failure.kind === 'http'
                ? (error.failure.error.detail_code ?? '')
                : '',
            );
          },
        );
      return true;
    },
  };
}
