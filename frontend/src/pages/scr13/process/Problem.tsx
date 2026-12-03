/**
 * Estado de una consulta de la vista: cargando, respuesta 400 de privacidad o de límites explicada
 * en lenguaje llano (TASK-630), o el estado común de la pantalla.
 */
import type { ReactNode } from 'react';
import { ScreenState } from '@/pages/shared/ScreenState';
import { processFailure, processProblem, type ProcessProblem } from '@/ports/scr13Process';
import { text } from '@/texts';
import styles from './process.module.css';

export interface QueryState {
  readonly status: string;
  readonly error: Error | null;
  readonly isFetching: boolean;
}

function problemText(problem: ProcessProblem, route: 'minutes' | 'indicators'): string {
  if (problem === 'period_too_long')
    return text(
      route === 'minutes'
        ? 'scr13_process.problem.period_too_long_minutes'
        : 'scr13_process.problem.period_too_long_indicators',
    );
  return text(`scr13_process.problem.${problem}`);
}

export function ProblemOr({
  query,
  route,
  children,
}: {
  readonly query: QueryState;
  readonly route: 'minutes' | 'indicators';
  readonly children: ReactNode;
}) {
  if (query.isFetching || query.status === 'pending') return <ScreenState state="loading" />;
  if (query.error !== null) {
    const problem = processProblem(query.error);
    if (problem !== null)
      return (
        <p className={styles.notice} role="alert" data-part="problem" data-problem={problem}>
          {problemText(problem, route)}
        </p>
      );
    return <ScreenState state={processFailure(query.error)} />;
  }
  return children;
}
