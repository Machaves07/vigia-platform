/**
 * Un registro de la observación (la respuesta, la acción, la evidencia, el cierre o la reapertura)
 * desde que sale hasta que se sabe cómo acabó. Lo que pasa vive en la memoria de la sesión, así que
 * vale con la persona delante, en otra observación o en otra pantalla; aquí se decide qué se hace
 * en cada caso (A-141).
 */
import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';

import type { SafeWrite, Sent, WriteEnd } from '@/pages/shared/safeWrite';
import { isOpen, type Entry, type Sending, type WorkInHand } from '../work';

export interface EntryOptions<Body, Before, Done, Now> {
  readonly id: string;
  readonly entry: Entry;
  readonly write: SafeWrite<Body, Before, Done, Now>;
  readonly work: WorkInHand;
  readonly find: (now: Now, sent: Sent<Body, Before>) => Done | null;
  /** La persona sigue delante de esta observación. */
  readonly here: RefObject<boolean>;
  /** Al bloquearse el formulario, el foco no se queda sin sitio. */
  readonly refocus: () => void;
  readonly onDone: (done: Done, present: boolean) => void;
  /** Rechazado con la persona delante. */
  readonly onRefused?: (code: string) => void;
  /** Se comprobó que no quedó, con la persona delante. */
  readonly onAbsent?: (now: Now) => void;
  /** Lo registró un envío de una apertura anterior: lo que se ve ya es viejo. */
  readonly onElsewhere: () => void;
}

export function useEntry<Body, Before, Done, Now>({
  id,
  entry,
  write,
  work,
  find,
  here,
  refocus,
  onDone,
  onRefused,
  onAbsent,
  onElsewhere,
}: EntryOptions<Body, Before, Done, Now>) {
  type S = Sent<Body, Before>;
  const state = work.sendingOf(id, entry) as Sending<S> | null;
  const track = (next: Sending<S>) => {
    work.track(id, entry, next as never);
  };
  const doubt =
    state?.step === 'checking' || state?.step === 'unsure'
      ? { sent: state.sent, checking: state.step === 'checking' }
      : null;
  const locked = isOpen(state);
  const onItsWay = locked && doubt?.checking !== false;

  const end: WriteEnd<Body, Before, Done, Now> = {
    recorded: (done) => {
      work.settle(id, entry, 'registered');
      onDone(done, here.current);
    },
    rejected: (code) => {
      work.settle(id, entry, here.current ? 'rejected' : 'failed');
      refocus();
      if (here.current) onRefused?.(code);
    },
    doubted: (sent) => {
      track({ step: 'checking', sent });
      refocus();
    },
    unchecked: (sent) => {
      track({ step: 'unsure', sent });
      refocus();
    },
    absent: (now) => {
      work.settle(id, entry, 'failed');
      refocus();
      if (here.current) onAbsent?.(now);
    },
  };

  // El envío salió de esta apertura; si no, al registrarse hay que volver a pedir lo que se ve.
  const mine = useRef(false);
  const wasOnItsWay = useRef(onItsWay);
  const elsewhere = useRef(onElsewhere);
  useLayoutEffect(() => {
    elsewhere.current = onElsewhere;
  });
  useEffect(() => {
    if (wasOnItsWay.current && state === null && !mine.current) elsewhere.current();
    wasOnItsWay.current = onItsWay;
  }, [onItsWay, state]);

  // Abierta con el envío en duda: lo que lee esta apertura es posterior y ya lo resuelve.
  const [openedInDoubt] = useState(doubt?.checking === false);
  const solve = (now: Now | undefined) => {
    if (!openedInDoubt || now === undefined || doubt?.checking !== false) return;
    const done = find(now, doubt.sent);
    work.settle(id, entry, done === null ? 'failed' : 'registered');
    if (done !== null) onDone(done, false);
  };

  return {
    /** Sin saber cómo acabó, ni se toca ni se envía. */
    locked,
    sending: state?.step === 'sending',
    /** Se sabe que no quedó y la persona aún no lo ha visto. */
    failed: state?.step === 'failed',
    doubt,
    check: (sent: S) => {
      write.check(sent, end);
    },
    submit: (body: Body, before: Before): boolean => {
      if (locked || !write.submit(body, before, end)) return false;
      mine.current = true;
      track({ step: 'sending' });
      return true;
    },
    solve,
  };
}
