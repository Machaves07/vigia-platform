/**
 * El trabajo en curso de la persona, por encima de la observación abierta y de la pantalla (A-139,
 * A-141): lo escrito en cada paso, los envíos en vuelo o en duda y lo último que registró. Vive en la
 * memoria de la sesión, nunca en el navegador: irse y volver no pierde nada ni registra dos veces.
 */
import type { Draft, Sent } from '@/pages/scr09/classify/useClassification';
import type { ReusableAction } from '@/pages/scr09/loop/loopReads';
import type {
  ActionSent,
  ClosureSent,
  EvidenceAttachment,
  EvidenceSent,
  ReopeningSent,
} from '@/pages/scr09/loop/loopWrites';
import type { Measured, MinuteState } from '@/ports/scr13Measured';
import { useSessionMemory } from '@/state/session';
import type { ZoneDay } from './phrases';

/** La respuesta: la ayuda elegida por su nombre, `other` o ninguna todavía. */
export interface AnswerDraft extends Draft {
  readonly help: string | null;
}

export type ActionDraft = ReusableAction;

export interface ReopeningDraft extends ActionDraft {
  readonly reason: string;
}

export interface EvidenceDraft {
  readonly description: string;
  /** `aaaa-mm-ddThh:mm` en la planta. */
  readonly performedAt: string;
  readonly role: string;
  readonly attachments: readonly EvidenceAttachment[];
}

export interface ClosureDraft {
  readonly description: string;
}

interface Drafts {
  readonly answer: AnswerDraft;
  readonly action: ActionDraft;
  readonly evidence: EvidenceDraft;
  readonly closure: ClosureDraft;
  readonly reopening: ReopeningDraft;
}

interface SentBy {
  readonly answer: Sent;
  readonly action: ActionSent;
  readonly evidence: EvidenceSent;
  readonly closure: ClosureSent;
  readonly reopening: ReopeningSent;
}

/** Lo que se registra en una observación. */
export type Entry = keyof Drafts;

/** Dónde está la observación, para volver a ella. */
export interface Where {
  readonly time: string;
  readonly zoneId: string;
  readonly day: string;
}

/** Lo escrito sin registrar. */
export interface Unsaved extends Where {
  readonly id: string;
  readonly entry: Entry;
  readonly draft: Drafts[Entry];
}

/**
 * Un envío: en camino, en duda (`checking` mientras se comprueba, `unsure` si tampoco se pudo) o
 * `failed`, que se sabe que no quedó registrado y la persona aún no lo ha visto.
 */
export type Sending<S = SentBy[Entry]> =
  | { readonly step: 'sending' | 'failed' }
  | { readonly step: 'checking' | 'unsure'; readonly sent: S };

/** Mientras no se sepa cómo acabó el envío, ni se toca ni se envía otra vez. */
export const isOpen = (sending: Sending<unknown> | null | undefined): boolean =>
  sending != null && sending.step !== 'failed';

/** El sitio de algo recién registrado: la persona puede estar ya en otra zona o en otro día. */
interface Landing extends Where {
  readonly id: string;
  readonly zoneName: string;
  /** Las que quedan en la cola que se recorría. */
  readonly left: number;
}

/** Una respuesta que se acaba de registrar. */
export interface Answered extends Landing {
  readonly kind: 'answer';
  readonly classificationId: string;
  readonly sequence: number;
  readonly outcome: string;
  readonly state: MinuteState;
  readonly lifecycle: string;
  /** Entre que se abrió y se registró entró otra respuesta. */
  readonly overtaken: boolean;
}

/** Lo demás que se registra en sus pasos. */
export interface Followed extends Landing {
  readonly kind: 'action' | 'evidence' | 'closure' | 'reopening';
  readonly state: MinuteState;
  readonly lifecycle: string;
  /** El plazo de la acción, como lo da el servidor. */
  readonly dueAt: string | null;
}

export type Landed = Answered | Followed;

interface Work {
  readonly unsaved: ReadonlyMap<string, Unsaved>;
  readonly sending: ReadonlyMap<string, Sending>;
  /** Lo último registrado, también si se supo con la persona en otra pantalla. */
  readonly landed: Landed | null;
  /** Las respuestas dadas en esta sesión, por observación: «Es lo mismo» no tiene que pedirlas. */
  readonly said: ReadonlyMap<string, AnswerDraft>;
  /** La última acción comprometida en esta sesión. */
  readonly lastAction: ActionDraft | null;
  /** El último cargo que registró una evidencia. */
  readonly lastRole: string;
}

const NOTHING: Work = {
  unsaved: new Map(),
  sending: new Map(),
  landed: null,
  said: new Map(),
  lastAction: null,
  lastRole: '',
};

function put<T>(map: ReadonlyMap<string, T>, key: string, value: T | null): ReadonlyMap<string, T> {
  const next = new Map(map);
  // Al final: la última que se tocó es la que se recuerda.
  next.delete(key);
  if (value !== null) next.set(key, value);
  return next;
}

const keyOf = (id: string, entry: Entry) => `${id}:${entry}`;

/** ¿Hay algo escrito que valga la pena recordar? */
export function isWritten({ entry, draft }: Unsaved): boolean {
  const own =
    entry === 'answer' ? (draft as AnswerDraft).reason : (draft as ActionDraft).description;
  return (
    own.trim() !== '' || (entry === 'reopening' && (draft as ReopeningDraft).reason.trim() !== '')
  );
}

export function useWork() {
  const { value, update } = useSessionMemory('scr13.review', NOTHING);
  return {
    ...value,
    draftOf: <E extends Entry>(id: string, entry: E): Drafts[E] | null =>
      (value.unsaved.get(keyOf(id, entry))?.draft as Drafts[E] | undefined) ?? null,
    sendingOf: <E extends Entry>(id: string, entry: E): Sending<SentBy[E]> | null =>
      (value.sending.get(keyOf(id, entry)) as Sending<SentBy[E]> | undefined) ?? null,
    keep: <E extends Entry>(id: string, entry: E, draft: Drafts[E] | null, where: Where) => {
      const key = keyOf(id, entry);
      update((last) => ({
        ...last,
        unsaved: put(last.unsaved, key, draft === null ? null : { ...where, id, entry, draft }),
        // Al volver a tocarla, el fallo del envío anterior ya se leyó.
        sending:
          last.sending.get(key)?.step === 'failed' ? put(last.sending, key, null) : last.sending,
      }));
    },
    track: <E extends Entry>(id: string, entry: E, sending: Sending<SentBy[E]>) => {
      update((last) => ({ ...last, sending: put(last.sending, keyOf(id, entry), sending) }));
    },
    /** El envío terminó: registrado, su borrador se va; si no, lo escrito se queda. */
    settle: (id: string, entry: Entry, outcome: 'registered' | 'rejected' | 'failed') => {
      const key = keyOf(id, entry);
      update((last) => ({
        ...last,
        unsaved: outcome === 'registered' ? put(last.unsaved, key, null) : last.unsaved,
        sending: put(last.sending, key, outcome === 'failed' ? { step: 'failed' } : null),
      }));
    },
    tell: (landed: Landed | null) => {
      update((last) => (last.landed === landed ? last : { ...last, landed }));
    },
    remember: (known: {
      readonly answer?: { readonly id: string; readonly draft: AnswerDraft };
      readonly action?: ActionDraft;
      readonly role?: string;
    }) => {
      update((last) => ({
        ...last,
        said:
          known.answer === undefined
            ? last.said
            : put(last.said, known.answer.id, known.answer.draft),
        lastAction: known.action ?? last.lastAction,
        lastRole: known.role ?? last.lastRole,
      }));
    },
  };
}

export type WorkInHand = ReturnType<typeof useWork>;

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
    return {
      ...each,
      state: now.state,
      lifecycle_state: now.lifecycle,
      closed: now.lifecycle === 'closed',
    };
  });
  return { ...entry, day: { ...entry.day, observations, counts } };
}
