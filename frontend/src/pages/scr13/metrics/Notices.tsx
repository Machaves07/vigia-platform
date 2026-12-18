/**
 * Lo que la persona tiene que saber de lo que ha registrado o dejado a medias (A-139, A-141), esté en
 * el día de una zona o en «Pendientes»: lo último que quedó registrado, un envío del que no se sabe y
 * lo escrito sin registrar. Lo que va de camino no está «sin registrar».
 */
import { lazy, Suspense, type ReactNode } from 'react';
import { Link } from 'react-router';

import { guardChunkLoad } from '@/app/chunkLoadGuard';
import { text } from '@/texts';

import { fill } from './format';
import styles from './metrics.module.css';
import { isOpen, isWritten, type Landed, type Unsaved, type WorkInHand } from './work';

const Registered = lazy(() => guardChunkLoad(() => import('./review/Registered')));

export interface NoticesProps {
  readonly work: WorkInHand;
  /** La observación que se está viendo: lo suyo se ve en ella. */
  readonly current: string | null;
  /** La dirección de una observación, y lo que viaja con ella. */
  readonly pathBack: (unsaved: Unsaved) => string;
  readonly state?: unknown;
  readonly replace: boolean;
  /** La pantalla enseña otra zona u otro día: el aviso dice cuál es el suyo. */
  readonly elsewhere: (landed: Landed) => boolean;
  readonly timeZoneOf: (zoneId: string) => string;
  readonly scope: string;
  readonly concession: string | null;
  readonly others: (landed: Landed) => { readonly count: number; readonly to: string } | null;
  readonly onOpen: (landed: Landed) => void;
}

export function Notices(props: NoticesProps): ReactNode {
  const { work, current, pathBack, state, replace } = props;
  const { landed } = work;
  const others = [...work.unsaved.values()].filter(({ id }) => id !== current);
  const sendingOf = ({ id, entry }: Unsaved) => work.sendingOf(id, entry);
  const left = others.findLast((each) => isWritten(each) && !isOpen(sendingOf(each)));
  const doubtful = others.findLast((each) =>
    ['checking', 'unsure'].includes(sendingOf(each)?.step ?? ''),
  );
  if (landed === null && left === undefined && doubtful === undefined) return null;
  // Pegadas arriba: al volver, la lista baja sola hasta la observación. Con una observación abierta,
  // no: taparían un trozo de su formulario al desplazarse.
  return (
    <div className={styles.notices} data-pinned={props.current === null}>
      {landed !== null && (
        <Suspense fallback={null}>
          <Registered
            key={`${landed.id}:${landed.kind}:${String(landed.left)}`}
            landed={landed}
            timeZone={props.timeZoneOf(landed.zoneId)}
            elsewhere={props.elsewhere(landed)}
            scope={props.scope}
            concession={props.concession}
            others={props.others(landed)}
            onOpen={() => {
              props.onOpen(landed);
            }}
          />
        </Suspense>
      )}
      {doubtful !== undefined && (
        <p role="status" className={styles.unsaved} data-part="doubtful">
          {fill('scr13_review.doubtful', { time: doubtful.time })}{' '}
          {sendingOf(doubtful)?.step === 'checking' ? (
            text('scr13_review.doubtful.checking')
          ) : (
            <Link to={pathBack(doubtful)} state={state} replace={replace}>
              {text('scr13_review.doubtful.check')}
            </Link>
          )}
        </p>
      )}
      {left !== undefined && (
        <p role="status" className={styles.unsaved} data-part="unsaved">
          {fill('scr13_review.unsaved', { time: left.time })}{' '}
          <Link to={pathBack(left)} state={state} replace={replace}>
            {text('scr13_review.unsaved.open')}
          </Link>
        </p>
      )}
    </div>
  );
}
