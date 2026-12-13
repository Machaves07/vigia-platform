/**
 * El saludo de AngeLIA en el inicio del coordinador: qué hay pendiente que esta sesión pueda
 * resolver y por dónde empezar, con un solo botón.
 *
 * - Cuenta hallazgos (`homeSummary`), nunca personas, y cubre todo estado con paso principal
 *   (`NEXT_STEP`) salvo tres que no urgen: el lazo cerrado, la acción con plazo posterior a esta
 *   semana y el incerrable, cuya fecha de revisión no llega en la bandeja.
 * - El orden es el de la urgencia: lo vencido, lo que está sin clasificar, lo suspendido, lo
 *   confirmado sin acción, la cola de revisión y lo que vence esta semana.
 * - `complete` dice si se leyó todo (bandeja, compuertas y proyección al día). Si no, los recuentos
 *   son un mínimo y nunca se afirma que no haya pendientes.
 * - Sin pendientes no dice nada de las zonas: remite a su estado de observación (P2 y P10).
 */
import type { ReactNode } from 'react';
import { Link } from 'react-router';

import { Angelia } from '@/components/Angelia/Angelia';
import { canTake } from '@/pages/shared/NextStepPanel';
import panel from '@/pages/shared/NextStepPanel.module.css';
import type { StepAccess } from '@/pages/shared/nextStep';
import type { Finding } from '@/ports/scr08Findings';
import { text } from '@/texts';

import styles from './home.module.css';
import type { HomeSummary } from './summary';

interface Group {
  readonly id: string;
  readonly step: StepAccess;
  readonly findings: readonly Finding[];
  /** Adónde lleva su caso más urgente. */
  readonly to: (first: Finding) => string;
}

interface Pending {
  readonly id: string;
  readonly count: number;
  readonly to: string;
}

const LIST = new Intl.ListFormat('es', { type: 'conjunction' });

const detail = (finding: Finding) => `/findings/${finding.finding_state_id}`;
const loop = (finding: Finding) => `${detail(finding)}/loop`;

/** El más antiguo primero o, con plazo, el que vence antes. */
function earliestFirst(findings: readonly Finding[]): readonly Finding[] {
  const instant = (finding: Finding) => Date.parse(finding.due_at ?? finding.occurred_at);
  return [...findings].sort((a, b) => instant(a) - instant(b));
}

function groups(summary: HomeSummary): readonly Group[] {
  return [
    {
      id: 'overdue',
      step: 'closure',
      findings: [...summary.overdue].sort((a, b) => b.overdue_days - a.overdue_days),
      to: loop,
    },
    { id: 'received', step: 'classify', findings: summary.received, to: detail },
    {
      id: 'suspended',
      step: 'reclassify',
      findings: earliestFirst(summary.suspended),
      to: detail,
    },
    { id: 'open', step: 'action', findings: earliestFirst(summary.open), to: loop },
    {
      id: 'in_review',
      step: 'review_queue',
      findings: summary.inReview,
      to: () => '/review-queue',
    },
    { id: 'due_week', step: 'closure', findings: earliestFirst(summary.dueThisWeek), to: loop },
  ];
}

/** Abrir la cola no basta: con solo consultarla no hay nada que hacer en ella. */
function canResolve(step: StepAccess, permissions: ReadonlySet<string>): boolean {
  return (
    canTake(step, permissions) &&
    (step !== 'review_queue' || permissions.has('review_queue.resolve'))
  );
}

/** Lo pendiente que la sesión puede resolver, lo más urgente primero. */
export function pendingWork(
  summary: HomeSummary,
  permissions: ReadonlySet<string>,
): readonly Pending[] {
  return groups(summary).flatMap(({ id, step, findings, to }) => {
    const first = findings[0];
    if (first === undefined || !canResolve(step, permissions)) return [];
    return [{ id, count: findings.length, to: to(first) }];
  });
}

const form = (count: number) => (count === 1 ? 'one' : 'other');

function counted({ id, count }: Pending): string {
  return `${String(count)} ${text(`scr08.home.greeting.${id}_${form(count)}`)}`;
}

/** «Hay…» y por dónde empezar. Con lectura parcial no se sabe cuál es el más antiguo de todos. */
function sentence(pending: readonly Pending[], first: Pending, complete: boolean): string {
  const have = text(complete ? 'scr08.home.greeting.there_is' : 'scr08.home.greeting.at_least');
  const start = text(
    complete
      ? `scr08.home.greeting.start_${first.id}_${form(first.count)}`
      : 'scr08.home.greeting.start_partial',
  );
  return `${have} ${LIST.format(pending.map(counted))}. ${start}`;
}

export function Greeting({
  summary,
  complete,
  permissions,
}: {
  readonly summary: HomeSummary;
  readonly complete: boolean;
  readonly permissions: ReadonlySet<string>;
}): ReactNode {
  // Quien solo consulta no tiene pendientes suyos: el saludo no aparece.
  if (!groups(summary).some(({ step }) => canResolve(step, permissions))) return null;
  const pending = pendingWork(summary, permissions);
  const first = pending[0];
  const empty = complete ? 'none' : 'unread';
  return (
    <section
      className={styles.greeting}
      aria-label={text('scr08.home.greeting.label')}
      data-part="greeting"
    >
      <Angelia gesture={first === undefined ? 'observes' : 'accompanies'} />
      <div className={styles.greetingWords}>
        <p className={styles.greetingTitle}>
          {text(
            first === undefined
              ? `scr08.home.greeting.title_${empty}`
              : 'scr08.home.greeting.title',
          )}
        </p>
        <p>
          {first === undefined
            ? text(`scr08.home.greeting.${empty}`)
            : sentence(pending, first, complete)}
        </p>
      </div>
      {first !== undefined && (
        <Link to={first.to} className={panel.primary} data-start={first.id}>
          {text('scr08.home.greeting.start')}
        </Link>
      )}
    </section>
  );
}
