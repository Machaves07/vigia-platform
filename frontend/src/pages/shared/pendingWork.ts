/**
 * Lo que le toca al coordinador, de todos los días (A-141): los recuentos del servidor, adónde lleva
 * cada uno y por dónde se empieza. Ningún número sin salida: cada tarea abre la lista que enseña
 * exactamente lo que cuenta.
 */
import type { PendingWork } from '@/ports/scr08Pending';
import { text } from '@/texts';

import { canTake } from './NextStepPanel';
import { stopOf } from './observationDoor';
import { observationPath, type Origin } from './observationOrigin';

/** Los grupos de lo pendiente: los del servidor y las pestañas de «Pendientes». */
export type PendingGroup = 'overdue' | 'to_review' | 'doubtful' | 'without_action' | 'in_progress';

interface Task {
  readonly id: PendingGroup;
  readonly count: number;
  readonly to: string;
  /** La frase de debajo, ya escrita. */
  readonly hint: string;
}

const TASKS: readonly { readonly id: PendingGroup; readonly rare?: true }[] = [
  { id: 'overdue', rare: true },
  { id: 'to_review' },
  { id: 'doubtful', rare: true },
  { id: 'without_action' },
  { id: 'in_progress' },
];

function counted(key: string, count: number): string {
  return `${String(count)} ${text(`${key}_${count === 1 ? 'one' : 'other'}`)}`;
}

/** Las tareas en el orden en que se ven. Las vencidas y las dudosas, solo si hay. */
export function tasksOf(work: PendingWork): readonly Task[] {
  return TASKS.flatMap(({ id, rare }) => {
    const count = work[id];
    if (rare === true && count === 0) return [];
    const hint =
      id === 'in_progress' && work.due_soon > 0
        ? counted('coordinator.tasks.due_soon', work.due_soon)
        : text(`coordinator.tasks.${id}_hint`);
    // La pestaña de «Pendientes» que enseña exactamente las que cuenta.
    return [{ id, count, to: `/pending?t=${id}`, hint }];
  });
}

const LIST = new Intl.ListFormat('es', { type: 'conjunction' });

/** Lo que dice AngeLIA de lo que hay por hacer. Si no se pudo contar todo, es un mínimo y lo dice. */
export function guideOf(work: PendingWork, time: string): string {
  const partial = work.partitions.length > 0;
  const parts = (['to_review', 'doubtful', 'without_action', 'overdue'] as const)
    .filter((id) => work[id] > 0)
    .map((id) => counted(`coordinator.guide.${id}`, work[id]));
  if (parts.length > 0)
    return `${text(partial ? 'coordinator.guide.at_least' : 'coordinator.guide.have')} ${LIST.format(parts)}, ${text('coordinator.guide.all_days')}`;
  if (partial) return text('coordinator.guide.unknown');
  if (work.in_progress > 0)
    return `${text('coordinator.guide.none_to_do')} ${counted('coordinator.guide.in_progress', work.in_progress)}`;
  // Con su hora: la página puede llevar abierta un rato.
  return text('coordinator.guide.none').replace('{time}', time);
}

export interface Start {
  readonly id: 'review' | 'action';
  readonly to: string;
  /** Lo que viaja con la navegación: de dónde se abre, o el formulario de la acción, abierto. */
  readonly state?: { readonly origin: Origin } | { readonly action: true };
}

/**
 * Por dónde se empieza: la más antigua por revisar; sin ninguna, las dudosas; y si no queda nada por
 * revisar, la más antigua sin acción. `null` si la sesión no puede hacer nada de eso.
 */
export function startOf(
  work: PendingWork,
  permissions: ReadonlySet<string>,
  timeZoneOf: (plantId: string) => string,
): Start | null {
  /** La observación en sus cuatro pasos, que necesita el día medido de su zona. */
  const pathOf = (finding: PendingWork['first_to_review']): string | null => {
    const stop = finding === null ? null : stopOf(finding, timeZoneOf(finding.plant_id));
    return stop === null || !permissions.has('metrics.read') ? null : observationPath(stop);
  };
  const review = pathOf(work.first_to_review);
  if (review !== null && canTake('classify', permissions)) return { id: 'review', to: review };
  if (work.doubtful > 0 && permissions.has('review_queue.resolve'))
    return { id: 'review', to: pathOf(work.first_doubtful ?? null) ?? '/pending?t=doubtful' };
  const open = work.first_without_action;
  if (open !== null && canTake('action', permissions)) {
    const steps = pathOf(open);
    return steps === null
      ? { id: 'action', to: `/findings/${open.finding_state_id}/loop`, state: { action: true } }
      : { id: 'action', to: steps };
  }
  return null;
}
