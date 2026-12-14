/**
 * Lo que le toca al coordinador, de todos los días (A-141): los recuentos del servidor, adónde lleva
 * cada uno y por dónde se empieza. Ningún número sin salida: cada tarea abre la lista que enseña
 * exactamente lo que cuenta.
 */
import { formatInTimeZone } from 'date-fns-tz';

import type { PendingWork } from '@/ports/scr08Pending';
import { text } from '@/texts';

import { canTake } from './NextStepPanel';
import { observationPath, type Origin } from './observationOrigin';
import { validTimeZone } from './timeZone';

type Group = 'overdue' | 'to_review' | 'doubtful' | 'without_action' | 'in_progress';

interface Task {
  readonly id: Group;
  readonly count: number;
  readonly to: string;
  /** La frase de debajo, ya escrita. */
  readonly hint: string;
}

/** La bandeja con solo los estados que cuenta la tarea. */
const listOf = (...states: readonly string[]) =>
  `/findings?${states.map((state) => `state=${state}`).join('&')}`;

const TASKS: readonly { readonly id: Group; readonly to: string; readonly rare?: true }[] = [
  { id: 'overdue', to: listOf('overdue'), rare: true },
  { id: 'to_review', to: listOf('received') },
  // La cola enseña también las de zonas que hoy no son productivas, que aquí no se cuentan.
  { id: 'doubtful', to: listOf('in_review'), rare: true },
  { id: 'without_action', to: listOf('open') },
  {
    id: 'in_progress',
    to: listOf('action_assigned', 'unclosable', 'suspended_by_reclassification'),
  },
];

function counted(key: string, count: number): string {
  return `${String(count)} ${text(`${key}_${count === 1 ? 'one' : 'other'}`)}`;
}

/** Las tareas en el orden en que se ven. Las vencidas y las dudosas, solo si hay. */
export function tasksOf(work: PendingWork): readonly Task[] {
  return TASKS.flatMap(({ id, to, rare }) => {
    const count = work[id];
    if (rare === true && count === 0) return [];
    const hint =
      id === 'in_progress' && work.due_soon > 0
        ? counted('coordinator.tasks.due_soon', work.due_soon)
        : text(`coordinator.tasks.${id}_hint`);
    return [{ id, count, to, hint }];
  });
}

const LIST = new Intl.ListFormat('es', { type: 'conjunction' });

/** Lo que dice AngeLIA de lo que hay por hacer. Si no se pudo contar todo, es un mínimo y lo dice. */
export function guideOf(work: PendingWork): string {
  const partial = work.partitions.length > 0;
  const parts = (['to_review', 'doubtful', 'without_action', 'overdue'] as const)
    .filter((id) => work[id] > 0)
    .map((id) => counted(`coordinator.guide.${id}`, work[id]));
  if (parts.length > 0)
    return `${text(partial ? 'coordinator.guide.at_least' : 'coordinator.guide.have')} ${LIST.format(parts)}, ${text('coordinator.guide.all_days')}`;
  if (partial) return text('coordinator.guide.unknown');
  if (work.in_progress > 0)
    return `${text('coordinator.guide.none_to_do')} ${counted('coordinator.guide.in_progress', work.in_progress)}`;
  return text('coordinator.guide.none');
}

/** El día de la planta en que ocurrió; `null` si la fecha o la zona horaria no se entienden. */
function localDay(instant: string, timeZone: string): string | null {
  return Number.isFinite(Date.parse(instant)) && validTimeZone(timeZone)
    ? formatInTimeZone(instant, timeZone, 'yyyy-MM-dd')
    : null;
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
    const day =
      finding === null ? null : localDay(finding.occurred_at, timeZoneOf(finding.plant_id));
    return finding === null || day === null || !permissions.has('metrics.read')
      ? null
      : observationPath({ id: finding.finding_state_id, zoneId: finding.zone_id, day });
  };
  const review = pathOf(work.first_to_review);
  if (review !== null && canTake('classify', permissions)) return { id: 'review', to: review };
  if (work.doubtful > 0 && permissions.has('review_queue.resolve'))
    return { id: 'review', to: '/review-queue' };
  const open = work.first_without_action;
  if (open !== null && canTake('action', permissions)) {
    const steps = pathOf(open);
    return steps === null
      ? { id: 'action', to: `/findings/${open.finding_state_id}/loop`, state: { action: true } }
      : { id: 'action', to: steps };
  }
  return null;
}
