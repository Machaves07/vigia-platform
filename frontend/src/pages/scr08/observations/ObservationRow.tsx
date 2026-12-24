/**
 * Una observación en «Pendientes» o en «Historial» (A-141): cuándo, dónde, cuánto la vio la cámara
 * con la máquina en marcha (A-139; no es la exposición, que es el tiempo en zona, A-154), lo que hay
 * que saber de ella y un botón que dice lo que se hace. Es una lectura de la lista: la apertura, que
 * se audita, es al pulsar.
 */
import { useEffect, useId, useRef, type MouseEvent, type ReactNode } from 'react';
import { Link } from 'react-router';

import { duration } from '@/texts/duration';
import { TrialMark } from '@/pages/shared/Trial';
import { text } from '@/texts';

import { dayTitle } from './rows';
import styles from './observations.module.css';

export interface ObservationRowProps {
  readonly id: string;
  readonly day: string;
  readonly time: string;
  /** Con las filas sin agrupar por día, el día va junto a la hora. */
  readonly dated?: boolean;
  readonly zoneName: string;
  /** Con una zona elegida no se repite en cada fila. */
  readonly showZone: boolean;
  readonly exposureMs: number | null;
  readonly longest: number;
  readonly note: ReactNode;
  /** Lo que se hace al abrirla: «Revisar», «Firmar»… */
  readonly action: string;
  /** Espera una respuesta. */
  readonly strong?: boolean;
  /** Es del ensayo (A-152). */
  readonly trial?: boolean | undefined;
  readonly to: string;
  readonly state?: unknown;
  /** De la que se vuelve. */
  readonly returned: boolean;
  readonly onOpen: (event: MouseEvent<HTMLAnchorElement>, to: string, state: unknown) => void;
}

export function ObservationRow(props: ObservationRowProps): ReactNode {
  const { id, day, time, exposureMs, returned, to, state } = props;
  const row = useRef<HTMLLIElement>(null);
  // La aclaración de la cifra llega también al lector de pantalla y al teclado, no solo al ratón.
  const seen = useId();
  const link = useRef<HTMLAnchorElement>(null);
  // Al volver, la fila queda a la vista y con el foco: «atrás» y «Volver a…» dejan en el mismo sitio.
  useEffect(() => {
    if (!returned) return;
    row.current?.scrollIntoView({ block: 'center' });
    link.current?.focus({ preventScroll: true });
  }, [returned]);
  return (
    <li ref={row} className={styles.row} data-row={id} data-returned={returned}>
      <span className={styles.when}>
        <b>{time}</b>
        {props.dated === true && <small>{dayTitle(day)}</small>}
        {props.showZone && <small>{props.zoneName}</small>}
        {props.trial === true && <TrialMark />}
      </span>
      <span className={styles.exposure} data-part="exposure">
        {exposureMs !== null && (
          <span
            className={styles.bar}
            data-strong={props.strong === true}
            style={{ width: `${String(Math.max(1.5, (exposureMs / props.longest) * 62))}%` }}
            aria-hidden="true"
          />
        )}
        {exposureMs === null ? (
          <small>{text('scr08_lists.no_exposure')}</small>
        ) : (
          <>
            <b>{duration(exposureMs)}</b> <small>{text('scr08_lists.seen_running')}</small>
            <span id={seen} className={styles.visuallyHidden} data-part="seen_running_hint">
              {text('scr08_lists.seen_running_long')}
            </span>
          </>
        )}
      </span>
      <div className={styles.note} data-part="note">
        {props.note}
      </div>
      <Link
        ref={link}
        className={styles.open}
        to={to}
        state={state}
        // Empieza por lo que se ve: «Revisar, 08:20, sábado 12 de diciembre, Zona de corte».
        aria-label={`${props.action}, ${time}, ${dayTitle(day)}, ${props.zoneName}`}
        aria-describedby={exposureMs === null ? undefined : seen}
        onClick={(event) => {
          props.onOpen(event, to, state);
        }}
      >
        {props.action} <span aria-hidden="true">›</span>
      </Link>
    </li>
  );
}
