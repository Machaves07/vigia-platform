/**
 * Las cinco entradas del coordinador SST (A-141): a la izquierda, con su frase; en el teléfono y la
 * tableta, la barra de abajo con las cinco. «Pendientes» lleva el número que da el servidor.
 */
import { useState, type ReactNode } from 'react';
import { Link, useLocation } from 'react-router';

import { readOrigin, type Origin } from '@/pages/shared/observationOrigin';
import { usePendingWork } from '@/pages/shared/usePendingWork';
import { text } from '@/texts';

import styles from './AppShell.module.css';
import { entryAt, type CoordinatorEntry, type CoordinatorEntryId } from './coordinatorMenu';
import type { ScreenDescriptor } from './descriptor';

/** La entrada de cada sitio desde el que se abre una observación. Lo que pide un aviso está en «Pendientes». */
const ENTRIES: Readonly<Record<Origin['from'], CoordinatorEntryId>> = {
  pending: 'pending',
  notices: 'pending',
  search: 'pending',
  loops: 'pending',
  history: 'history',
  closed: 'history',
  solutions: 'zones',
};

function entryOfOrigin(state: unknown): CoordinatorEntryId | null {
  const from = readOrigin(state)?.from;
  return from === undefined ? null : ENTRIES[from];
}

/** La entrada de ahora; recuerda la última para saber por dónde se entró a una observación. */
export function useCurrentEntry(screens: readonly ScreenDescriptor[]): CoordinatorEntryId | null {
  const location = useLocation();
  const [last, setLast] = useState<CoordinatorEntryId | null>(null);
  // La observación vive en el día de su zona, pero quien la abrió desde otro sitio sigue en él.
  const current = entryOfOrigin(location.state) ?? entryAt(location.pathname, screens, last);
  if (current !== null && current !== last) setLast(current);
  return current;
}

/** Cuántas observaciones esperan algo. Sin cuenta, nada: nunca un cero que no se sabe. */
function PendingCount(): ReactNode {
  const { work } = usePendingWork();
  if (work === undefined || work.total === 0) return null;
  return (
    <span className={styles.entryCount} data-part="pending_count" data-value={work.total}>
      <span aria-hidden="true">{work.total}</span>
      <span className={styles.hidden}>
        {work.partitions.length > 0 && `${text('coordinator.tasks.at_least')} `}
        {work.total} {text('coordinator.menu.pending_count')}
      </span>
    </span>
  );
}

export function CoordinatorEntries({
  entries,
  current,
  compact,
}: {
  readonly entries: readonly CoordinatorEntry[];
  readonly current: CoordinatorEntryId | null;
  /** La barra de abajo: solo los nombres. */
  readonly compact: boolean;
}): ReactNode {
  return entries.map((entry) => (
    <li key={entry.id} className={compact ? styles.entryItem : undefined}>
      <Link
        className={compact ? styles.entryTab : styles.entry}
        to={entry.path}
        aria-current={entry.id === current ? 'page' : undefined}
        data-entry={entry.id}
      >
        <span>
          {text(entry.title_text)}
          {!compact && <small>{text(`${entry.title_text}_hint`)}</small>}
        </span>
        {entry.id === 'pending' && <PendingCount />}
      </Link>
    </li>
  ));
}
