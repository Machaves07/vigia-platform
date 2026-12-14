/**
 * Lo que se acaba de registrar, con su comprobante a mano y el camino para cambiarlo. El comprobante
 * lleva el rol con que escribió el servidor, que solo está en el historial: se pide al abrirlo.
 */
import { useState, type ReactNode } from 'react';
import { Link } from 'react-router';

import { WriteReceipt } from '@/components/WriteReceipt/WriteReceipt';
import { Result, useOpening } from '@/pages/scr09/classify/common';
import { useFindingHistory } from '@/pages/scr09/classify/findingReads';
import { text } from '@/texts';
import { counted, fill, longDay } from '../format';
import { stateName } from '../marks';
import { stateOfOutcome } from './queue';
import type { Answered } from './Review';
import styles from './review.module.css';

interface RegisteredProps {
  readonly answer: Answered;
  /** La pantalla enseña otra zona u otro día: el aviso dice cuál es el suyo. */
  readonly elsewhere: boolean;
  readonly scope: string;
  readonly concession: string | null;
  /** Las que quedan por revisar en otras zonas u otros días, o `null`. */
  readonly others: { readonly count: number; readonly to: string } | null;
  readonly onChange: () => void;
}

const nameOf = ({ outcome }: Answered) =>
  stateName(stateOfOutcome(outcome)).toLocaleLowerCase('es-CO');

export default function Registered(props: RegisteredProps): ReactNode {
  const { answer, elsewhere, others, onChange } = props;
  const [receipt, setReceipt] = useState(false);
  return (
    <div className={styles.registered} data-part="registered">
      <p role="status">
        {elsewhere
          ? fill('scr13_review.done.elsewhere', {
              time: answer.time,
              zone: answer.zoneName,
              day: longDay(answer.day),
              state: nameOf(answer),
            })
          : `${fill('scr13_review.done', { time: answer.time, state: nameOf(answer) })} ${
              answer.left === 0
                ? text('scr13_review.done.left_none')
                : counted('scr13_review.done.left', answer.left)
            }`}
        {answer.overtaken && (
          <span data-part="overtaken">
            {' '}
            {fill('scr13_review.done.overtaken', { sequence: answer.sequence })}
          </span>
        )}
      </p>
      {others !== null && (
        <Link className={styles.link} to={others.to} replace data-part="other_days">
          {counted('scr13_review.done.others', others.count)} ›
        </Link>
      )}
      <button type="button" className={styles.link} data-part="change_answer" onClick={onChange}>
        {text('scr13_review.done.change')}
      </button>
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
      {receipt && <Receipt {...props} />}
    </div>
  );
}

function Receipt({ answer, scope, concession }: RegisteredProps): ReactNode {
  const opening = useOpening();
  const history = useFindingHistory({ scope, concession, findingId: answer.id }, opening);
  const item = history.data?.classifications.find(
    (each) => each.classification_id === answer.classificationId,
  );
  return (
    <Result query={history}>
      <WriteReceipt
        record={fill('scr13_review.done.record', {
          sequence: answer.sequence,
          state: nameOf(answer),
        })}
        roleInUse={item?.classified_by.role_in_use ?? null}
      />
    </Result>
  );
}
