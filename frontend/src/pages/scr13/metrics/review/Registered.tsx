/**
 * Lo que se acaba de registrar (una respuesta, una acción o un cierre) y lo que se puede hacer con
 * ello. El comprobante de una respuesta lleva el rol con que escribió el servidor, que solo está en
 * el historial: se pide al abrirlo.
 */
import { useState, type ReactNode } from 'react';
import { Link } from 'react-router';

import { DueDay } from '@/components/DueDay/DueDay';
import { WriteReceipt } from '@/components/WriteReceipt/WriteReceipt';
import { Result, useOpening } from '@/pages/scr09/classify/common';
import { useFindingHistory } from '@/pages/scr09/classify/findingReads';
import { text } from '@/texts';
import { counted, fill, longDay } from '../format';
import { stateName } from '../marks';
import type { Answered, Landed } from '../work';
import { stateOfOutcome } from './queue';
import styles from './review.module.css';

interface RegisteredProps {
  readonly landed: Landed;
  /** La pantalla enseña otra zona u otro día: el aviso dice cuál es el suyo. */
  readonly elsewhere: boolean;
  readonly timeZone: string;
  readonly scope: string;
  readonly concession: string | null;
  /** Las que quedan, por revisar o sin acción, en otras zonas u otros días, o `null`. */
  readonly others: { readonly count: number; readonly to: string } | null;
  /** Corregir una respuesta, o volver a ver lo demás. */
  readonly onOpen: () => void;
}

const nameOf = ({ outcome }: Answered) =>
  stateName(stateOfOutcome(outcome)).toLocaleLowerCase('es-CO');

/** «La observación de las 08:20», con su zona y su día si ya no son los que se ven. */
function subject(landed: Landed, elsewhere: boolean): string {
  return elsewhere
    ? fill('scr13_steps.done.where_else', {
        time: landed.time,
        zone: landed.zoneName,
        day: longDay(landed.day),
      })
    : fill('scr13_steps.done.where', { time: landed.time });
}

function Said({ landed, elsewhere, timeZone }: RegisteredProps): ReactNode {
  const where = subject(landed, elsewhere);
  if (landed.kind === 'answer')
    return (
      <>
        {fill('scr13_steps.done.answer', { where, state: nameOf(landed) })}
        {!elsewhere &&
          ` ${
            landed.left === 0
              ? text('scr13_review.done.left_none')
              : counted('scr13_review.done.left', landed.left)
          }`}
        {landed.overtaken && (
          <span data-part="overtaken">
            {' '}
            {fill('scr13_review.done.overtaken', { sequence: landed.sequence })}
          </span>
        )}
      </>
    );
  return (
    <>
      {fill(`scr13_steps.done.${landed.kind}`, { where })}
      {landed.dueAt !== null && (
        <span data-part="done_due">
          {' '}
          {text('scr13_steps.done.due')}{' '}
          <DueDay dueAt={landed.dueAt} timeZone={timeZone} zone="header" />.
        </span>
      )}
      {landed.kind === 'action' &&
        !elsewhere &&
        landed.left > 0 &&
        ` ${counted('scr13_steps.done.left', landed.left)}`}
    </>
  );
}

export default function Registered(props: RegisteredProps): ReactNode {
  const { landed, others, onOpen } = props;
  const [receipt, setReceipt] = useState(false);
  return (
    <div className={styles.registered} data-part="registered" data-kind={landed.kind}>
      <p role="status">
        <Said {...props} />
        {landed.changed && <span data-part="changed"> {text('scr13_steps.done.changed')}</span>}
      </p>
      {others !== null && (
        <Link className={styles.link} to={others.to} replace data-part="other_days">
          {counted(
            landed.kind === 'answer' ? 'scr13_review.done.others' : 'scr13_steps.done.others',
            others.count,
          )}{' '}
          ›
        </Link>
      )}
      <button type="button" className={styles.link} data-part="change_answer" onClick={onOpen}>
        {text(landed.kind === 'answer' ? 'scr13_steps.done.correct' : 'scr13_steps.done.open')}
      </button>
      {landed.kind === 'answer' && (
        <button
          type="button"
          className={styles.link}
          data-part="receipt_toggle"
          aria-expanded={receipt}
          onClick={() => {
            setReceipt((shown) => !shown);
          }}
        >
          {text('scr13_review.done.receipt')}
        </button>
      )}
      {receipt && landed.kind === 'answer' && <Receipt answer={landed} {...props} />}
    </div>
  );
}

function Receipt({
  answer,
  scope,
  concession,
}: Pick<RegisteredProps, 'scope' | 'concession'> & { readonly answer: Answered }): ReactNode {
  const opening = useOpening();
  const history = useFindingHistory({ scope, concession, findingId: answer.id }, opening);
  const { classifications = [], review_resolutions: resolutions = [] } = history.data ?? {};
  const author =
    classifications.find((each) => each.classification_id === answer.classificationId)
      ?.classified_by ??
    resolutions.find((each) => each.resolution_id === answer.classificationId)?.resolved_by;
  return (
    <Result query={history}>
      <WriteReceipt
        record={
          answer.sequence === 0
            ? fill('scr13_doubt.record', { state: nameOf(answer) })
            : fill('scr13_review.done.record', {
                sequence: answer.sequence,
                state: nameOf(answer),
              })
        }
        roleInUse={author?.role_in_use ?? null}
      />
    </Result>
  );
}
