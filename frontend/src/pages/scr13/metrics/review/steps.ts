/**
 * Los cuatro pasos de una observación (A-141): en qué está cada uno según lo que dice el servidor, y
 * cuál toca. No es una regla propia: es el estado del lazo leído como lo lee una persona. Solo se
 * abre el que toca o uno ya hecho.
 */
import type { FindingDetail } from '@/pages/scr09/classify/findingReads';

export type Step = 'answer' | 'action' | 'evidence' | 'closure';

/** Lo que se lee debajo del nombre del paso; es también su clave de texto. */
type StepStatus =
  | 'todo'
  | 'queue'
  | 'answered'
  | 'after_confirming'
  | 'not_needed'
  | 'later'
  | 'committed'
  | 'paused'
  | 'recorded'
  | 'unclosable'
  | 'signed'
  | 'unknown';

export interface StepView {
  readonly step: Step;
  readonly status: StepStatus;
  /** Ya hecho: lleva su marca y se puede volver a mirar. */
  readonly done: boolean;
  readonly open: boolean;
}

export interface Walk {
  readonly steps: readonly StepView[];
  /** El que toca, o el que se enseña al abrir. */
  readonly current: Step;
}

const view = (step: Step, status: StepStatus, done: boolean, open = done): StepView => ({
  step,
  status,
  done,
  open,
});

const todo = (step: Step) => view(step, 'todo', false, true);

/** Estados con una acción comprometida que espera su evidencia o su firma. */
export const WITH_ACTION: ReadonlySet<string> = new Set(['action_assigned', 'overdue']);

/** Estados en los que el expediente tiene algo que enseñar. */
export const WITH_RECORDS: ReadonlySet<string> = new Set([
  ...WITH_ACTION,
  'closed',
  'unclosable',
  'suspended_by_reclassification',
]);

const EXCLUDED = (first: StepView): Walk => ({
  steps: [
    first,
    view('action', 'not_needed', false),
    view('evidence', 'not_needed', false),
    view('closure', 'not_needed', false),
  ],
  current: 'answer',
});

/**
 * `evidences`: cuántas tiene la acción vigente, o `null` si aún no se sabe; entonces la evidencia y
 * la firma no se dan por hechas.
 */
export function walkOf(
  detail: Pick<FindingDetail, 'actions'> & { readonly lifecycle_state: string },
  evidences: number | null,
): Walk {
  const answered = view('answer', 'answered', true);
  const acted = detail.actions.length > 0;
  switch (detail.lifecycle_state) {
    case 'received':
    case 'in_review':
      return {
        steps: [
          detail.lifecycle_state === 'received'
            ? todo('answer')
            : view('answer', 'queue', false, true),
          view('action', 'after_confirming', false),
          view('evidence', 'later', false),
          view('closure', 'later', false),
        ],
        current: 'answer',
      };
    case 'open':
      return {
        steps: [
          answered,
          todo('action'),
          view('evidence', 'later', false),
          view('closure', 'later', false),
        ],
        current: 'action',
      };
    case 'action_assigned':
    case 'overdue': {
      const done = evidences !== null && evidences > 0;
      return {
        steps: [
          answered,
          view('action', 'committed', true),
          evidences === null
            ? view('evidence', 'unknown', false, true)
            : done
              ? view('evidence', 'recorded', true)
              : todo('evidence'),
          done ? todo('closure') : view('closure', 'later', false),
        ],
        current: done ? 'closure' : 'evidence',
      };
    }
    case 'unclosable':
      return {
        steps: [
          answered,
          acted ? view('action', 'committed', true) : view('action', 'not_needed', false),
          view('evidence', 'unclosable', false, true),
          view('closure', 'later', false),
        ],
        current: 'evidence',
      };
    case 'closed':
      return {
        steps: [
          answered,
          view('action', 'committed', true),
          view('evidence', 'recorded', true),
          view('closure', 'signed', true),
        ],
        current: 'closure',
      };
    case 'suspended_by_reclassification':
      return {
        steps: [
          answered,
          acted ? view('action', 'paused', false, true) : view('action', 'not_needed', false),
          view('evidence', 'later', false),
          view('closure', 'later', false),
        ],
        current: 'answer',
      };
    default:
      // Descartada, riesgo controlado o un estado que esta versión no conoce: solo se mira.
      return EXCLUDED(answered);
  }
}
