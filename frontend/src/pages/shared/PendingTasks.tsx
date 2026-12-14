/** «Lo que te toca, de todos los días» (A-141): cada número es la puerta de su lista. */
import type { ReactNode } from 'react';
import { Link } from 'react-router';

import { text } from '@/texts';

import { tasksOf, type Start } from './pendingWork';
import { ScreenState } from './ScreenState';
import type { usePendingWork } from './usePendingWork';
import styles from './coordinator.module.css';

/** El botón principal: «Empezar a revisar» o «Poner acción». */
export function StartLink({ start }: { readonly start: Start }): ReactNode {
  return (
    <Link className={styles.primary} to={start.to} state={start.state} data-start={start.id}>
      {text(`coordinator.start.${start.id}`)} ›
    </Link>
  );
}

export function PendingTasks({
  pending,
}: {
  readonly pending: ReturnType<typeof usePendingWork>;
}): ReactNode {
  const { work } = pending;
  return (
    <section className={styles.group} aria-labelledby="coordinator-tasks" data-part="tasks">
      <h2 id="coordinator-tasks" className={styles.title}>
        {text('coordinator.tasks.title')}
      </h2>
      {work === undefined ? (
        pending.error === null ? (
          <ScreenState state="loading" />
        ) : (
          <ScreenState
            state="error"
            onRetry={() => {
              void pending.refresh();
            }}
          />
        )
      ) : (
        <>
          <ul className={styles.tasks}>
            {tasksOf(work).map((task) => (
              <li key={task.id}>
                <Link className={styles.task} to={task.to} data-task={task.id}>
                  <b className={styles.number} data-value={task.count}>
                    {task.count}
                  </b>{' '}
                  <span>
                    <b>{text(`coordinator.tasks.${task.id}`)}</b>
                    <small>{task.hint}</small>
                  </span>
                  <span className={styles.arrow} aria-hidden="true">
                    ›
                  </span>
                </Link>
              </li>
            ))}
          </ul>
          {work.partitions.length > 0 && (
            <p role="status" className={styles.note} data-part="tasks_partial">
              {text('coordinator.tasks.partial')}
            </p>
          )}
        </>
      )}
    </section>
  );
}
