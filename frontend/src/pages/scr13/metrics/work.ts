/**
 * Las respuestas en curso de la persona, por encima de la observación abierta y de la pantalla
 * (A-139): lo escrito sin registrar y los envíos en vuelo. Con el envío en la pantalla de una
 * observación, irse y volver permitía registrar el mismo cambio dos veces.
 */
import type { Draft } from '@/pages/scr09/classify/useClassification';
import type { Measured, MinuteState } from '@/ports/scr13Measured';
import { useSessionMemory } from '@/state/session';
import type { ZoneDay } from './phrases';

/** Lo escrito sin registrar en una observación, y cómo volver a ella. */
export interface Unsaved {
  readonly draft: Draft;
  readonly time: string;
  readonly zoneId: string;
  readonly day: string;
}

/** `failed`: se envió, la persona ya no estaba delante y no quedó registrada. */
type Sending = 'sending' | 'failed';

interface Work {
  readonly unsaved: ReadonlyMap<string, Unsaved>;
  readonly sending: ReadonlyMap<string, Sending>;
}

const NOTHING: Work = { unsaved: new Map(), sending: new Map() };

function put<T>(map: ReadonlyMap<string, T>, id: string, value: T | null): ReadonlyMap<string, T> {
  const next = new Map(map);
  // Al final: la última que se tocó es la que se recuerda.
  next.delete(id);
  if (value !== null) next.set(id, value);
  return next;
}

export function useWork() {
  const { value, update } = useSessionMemory('scr13.review', NOTHING);
  return {
    ...value,
    keep: (id: string, unsaved: Unsaved | null) => {
      update((last) => ({
        unsaved: put(last.unsaved, id, unsaved),
        // Al volver a tocarla, el fallo del envío anterior ya se leyó.
        sending: last.sending.get(id) === 'failed' ? put(last.sending, id, null) : last.sending,
      }));
    },
    send: (id: string) => {
      update((last) => ({ ...last, sending: put(last.sending, id, 'sending') }));
    },
    /** El envío terminó: registrada, su borrador se va; si no, lo escrito se queda. */
    settle: (id: string, outcome: 'registered' | 'rejected' | 'failed') => {
      update((last) => ({
        unsaved: outcome === 'registered' ? put(last.unsaved, id, null) : last.unsaved,
        sending: put(last.sending, id, outcome === 'failed' ? 'failed' : null),
      }));
    },
  };
}

/** Cómo quedó una observación que se acaba de registrar, hasta que llega el día de nuevo. */
export interface Settled {
  /** El día que se tenía al registrarla: con otro, manda el servidor. */
  readonly data: Measured | undefined;
  readonly states: ReadonlyMap<string, { readonly state: MinuteState; readonly lifecycle: string }>;
}

/** El día con lo que se acaba de registrar, sin esperar a pedirlo otra vez. */
export function withSettled(entry: ZoneDay, { states }: Settled): ZoneDay {
  const counts = { ...entry.day.counts };
  const observations = entry.day.observations.map((each) => {
    const now = each.finding_state_id === null ? undefined : states.get(each.finding_state_id);
    if (now === undefined) return each;
    if (each.state !== 'unobserved') counts[each.state] -= 1;
    if (now.state !== 'unobserved') counts[now.state] += 1;
    if (each.state === 'pending') counts.reviewed += 1;
    return { ...each, state: now.state, lifecycle_state: now.lifecycle };
  });
  return { ...entry, day: { ...entry.day, observations, counts } };
}
