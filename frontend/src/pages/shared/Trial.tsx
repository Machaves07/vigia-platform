/**
 * Lo del ensayo (A-152): lo que pasó antes del día desde el que cuenta su zona. Se consulta entero y
 * no espera nada: ni se le piden respuestas ni acciones. Quién es del ensayo lo dice el servidor
 * (`trial` en cada caso y `counts_from` en cada zona, solo cuando ese día ya llegó); aquí se marca,
 * siempre con la palabra, nunca solo con el color.
 */
import type { ReactNode } from 'react';

import { fill, longDay } from '@/pages/scr13/metrics/format';
import { text } from '@/texts';

import styles from './zone.module.css';

/** Las claves que piden algo sobre un caso. */
const ASKS: ReadonlySet<string> = new Set([
  'findings.classify',
  'review_queue.resolve',
  'actions.manage',
  'findings.close_and_sign',
  'root_cause.analyze',
]);

/** Lo que la sesión puede hacer con un caso: con uno del ensayo, solo mirarlo. */
export function allowedOn(
  permissions: readonly string[],
  trial: boolean | undefined,
): readonly string[] {
  return trial === true ? permissions.filter((key) => !ASKS.has(key)) : permissions;
}

interface Counted {
  readonly counts_from?: string | null;
}

/** ¿Es del ensayo ese día de la zona? */
export function isTrialDay({ counts_from: since }: Counted, day: string): boolean {
  return since != null && day < since;
}

/** El día desde el que cuentan esas zonas, si `last` es anterior: el último, si no es el mismo. */
export function trialUntil(zones: readonly Counted[], last: string): string | null {
  return zones.reduce<string | null>((found, { counts_from: since }) => {
    if (since == null || last >= since) return found;
    return found === null || since > found ? since : found;
  }, null);
}

/** Lo mismo, solo si en **todas** esas zonas `last` es del ensayo. */
export function trialOfAll(zones: readonly Counted[], last: string): string | null {
  return zones.every((zone) => isTrialDay(zone, last)) ? trialUntil(zones, last) : null;
}

export function TrialMark(): ReactNode {
  return (
    <span className={styles.tag} data-part="trial">
      {text('common.trial')}
    </span>
  );
}

/** La marca con su explicación: de un caso o, con `since`, de unos días o de un mes. */
export function TrialNote({ since = null }: { readonly since?: string | null }): ReactNode {
  return (
    <p role="note" data-part="trial_note">
      <TrialMark />{' '}
      {since === null
        ? text('common.trial_case')
        : fill('common.trial_before', { day: longDay(since) })}
    </p>
  );
}
