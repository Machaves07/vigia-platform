/**
 * Una observación en «Pendientes» o en «Historial» (A-141): cuándo, dónde, su tiempo en zona (la cifra
 * de la observación, la misma en todas las pantallas; A-154, R-EXP-8, D7) con la nota si no suma
 * entero, lo visto con la máquina en marcha como dato secundario y con su nombre (A-139), lo que hay
 * que saber de ella y un botón que dice lo que se hace. En una zona unipersonal no hay ninguna cifra
 * por observación (R-EXP-9). Es una lectura de la lista: la apertura, que se audita, es al pulsar.
 */
import { useEffect, useId, useRef, type MouseEvent, type ReactNode } from 'react';
import { Link } from 'react-router';

import { duration } from '@/texts/duration';
import type { Figure } from '@/pages/shared/inZone';
import { TrialMark } from '@/pages/shared/Trial';
import { text } from '@/texts';

import { fill } from '@/pages/scr13/metrics/format';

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
  /** Su tiempo en zona, con sus notas (`figureOf`). */
  readonly figure: Figure;
  /** Lo visto por la cámara con la máquina en marcha (A-139); `null` si no se sabe. */
  readonly seenMs: number | null;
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
  const { id, day, time, figure, seenMs, returned, to, state } = props;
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
        {figure.ms !== null && (
          <span
            className={styles.bar}
            data-strong={props.strong === true}
            style={{ width: `${String(Math.max(1.5, (figure.ms / props.longest) * 62))}%` }}
            aria-hidden="true"
          />
        )}
        {figure.value === null ? (
          <small data-part="single">{text('scr08_lists.single')}</small>
        ) : (
          <>
            <b data-part="in_zone">{figure.value}</b> <small>{text('common.in_zone.short')}</small>
            {figure.notes.map((note) => (
              <small key={note} data-part="in_zone_note">
                {' · '}
                {note}
              </small>
            ))}
          </>
        )}
        {figure.value !== null && seenMs !== null && (
          <span id={seen} className={styles.seen} data-part="seen_running">
            {fill('scr08_lists.seen_running_value', { duration: duration(seenMs) })}
            <span className={styles.visuallyHidden} data-part="seen_running_hint">
              {' '}
              {text('scr08_lists.seen_running_long')}
            </span>
          </span>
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
        aria-describedby={figure.value !== null && seenMs !== null ? seen : undefined}
        onClick={(event) => {
          props.onOpen(event, to, state);
        }}
      >
        {props.action} <span aria-hidden="true">›</span>
      </Link>
    </li>
  );
}
