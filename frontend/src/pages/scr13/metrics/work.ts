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
  ControlSent,
  EvidenceAttachment,
  EvidenceSent,
  ReopeningSent,
} from '@/pages/scr09/loop/loopWrites';
import type { RootCauseDraft } from '@/pages/scr11/root_cause/whySteps';
import type { Measured, MinuteState } from '@/ports/scr13Measured';
import { useSessionMemory } from '@/state/session';
import { label } from '@/texts/labels';
import type { ZoneDay } from './phrases';

/** La respuesta: la ayuda elegida por su nombre, `other` o ninguna todavía. */
export interface AnswerDraft extends Draft {
  readonly help: string | null;
}

export interface ActionDraft extends ReusableAction {
  /** Qué se espera lograr, si se dijo. */
  readonly expected?: string;
}

export interface ReopeningDraft extends ActionDraft {
  readonly reason: string;
}

export interface PhotoDraft {
  readonly attachments: readonly EvidenceAttachment[];
  /**
   * La foto elegida que aún no es un adjunto. Es del borrador y no de la pantalla: si la persona se va
   * con la foto subiendo, al volver sigue sin poder registrar sin ella. `token` distingue una elección
   * de otra: lo que suba después de quitarla no cuenta.
   */
  readonly photo: {
    readonly token: string;
    readonly name: string;
    readonly state: 'chosen' | 'uploading' | 'failed';
  } | null;
}

export interface EvidenceDraft extends PhotoDraft {
  readonly description: string;
  /** `aaaa-mm-ddThh:mm` en la planta. */
  readonly performedAt: string;
  readonly role: string;
  /** La nota de verificación, si se dijo. */
  readonly note?: string;
}

/** El control temporal (A-143). Las listas, por su valor; sin elegir, vacío. */
export interface ControlDraft extends PhotoDraft {
  readonly protection: string;
  readonly protectionDetail: string;
  readonly works: 'yes' | 'no' | '';
  readonly missing: string;
  readonly missingDetail: string;
  /** El día elegido, `aaaa-mm-dd`; `null`, el de siempre en la planta. */
  readonly reviewDay: string | null;
}

export interface ClosureDraft {
  readonly description: string;
  /** La nota de verificación, si se dijo. */
  readonly note?: string;
}

export interface Drafts {
  readonly answer: AnswerDraft;
  readonly action: ActionDraft;
  readonly evidence: EvidenceDraft;
  readonly closure: ClosureDraft;
  readonly reopening: ReopeningDraft;
  readonly cause: RootCauseDraft;
  readonly control: ControlDraft;
}

interface SentBy {
  readonly answer: Sent;
  readonly action: ActionSent;
  readonly evidence: EvidenceSent;
  readonly closure: ClosureSent;
  readonly reopening: ReopeningSent;
  readonly control: ControlSent;
}

/** Lo que se escribe en una observación. */
export type Written = keyof Drafts;
/** De ello, lo que registra la propia pantalla; la causa tiene la suya. */
export type Entry = keyof SentBy;

/** Dónde está la observación, para volver a ella. */
export interface Where {
  readonly time: string;
  readonly zoneId: string;
  readonly day: string;
  /** Es una dudosa: no está en el día medido (7E). */
  readonly doubtful?: true;
}

/** Lo escrito sin registrar. */
export interface Unsaved extends Where {
  readonly id: string;
  readonly entry: Written;
  readonly draft: Drafts[Written];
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
  /** Quedó un envío anterior, y lo que se cambió después no salió. */
  readonly changed: boolean;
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
  readonly kind: 'action' | 'evidence' | 'closure' | 'reopening' | 'control';
  readonly state: MinuteState;
  readonly lifecycle: string;
  /** El plazo de la acción, como lo da el servidor. */
  readonly dueAt: string | null;
}

export type Landed = Answered | Followed;

interface Work {
  readonly unsaved: ReadonlyMap<string, Unsaved>;
  readonly sending: ReadonlyMap<string, Sending>;
  /** El último envío en duda de cada cosa: se busca antes de que salga otro. */
  readonly suspects: ReadonlyMap<string, SentBy[Entry]>;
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
  suspects: new Map(),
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

const keyOf = (id: string, entry: Written) => `${id}:${entry}`;

/** ¿Hay algo escrito que valga la pena recordar? */
export function isWritten({ entry, draft }: Pick<Unsaved, 'entry' | 'draft'>): boolean {
  // La causa solo se guarda con algo sin registrar (`Workspace`).
  if (entry === 'cause') return true;
  return textOf({ entry, draft }) !== '';
}

const labelOf = (enumeration: string, value: string) =>
  value === '' ? '' : label(enumeration, value);

/** Lo escrito, para enseñarlo cuando ya no hay formulario donde verlo. */
export function textOf({ entry, draft }: Pick<Unsaved, 'entry' | 'draft'>): string {
  const texts = (): readonly string[] => {
    switch (entry) {
      case 'answer':
        return [(draft as AnswerDraft).reason];
      case 'reopening':
        return [
          (draft as ReopeningDraft).reason,
          (draft as ReopeningDraft).description,
          (draft as ReopeningDraft).expected ?? '',
        ];
      case 'cause': {
        const { whys, root } = draft as RootCauseDraft;
        return [...whys.map(({ statement }) => statement), root.statement, root.conclusion];
      }
      case 'control': {
        // Lo elegido con un toque también es algo que se dejó.
        const control = draft as ControlDraft;
        return [
          control.protection === 'other'
            ? control.protectionDetail
            : labelOf('interim_protection', control.protection),
          control.missing === 'other'
            ? control.missingDetail
            : labelOf('definitive_solution_missing', control.missing),
          ...control.attachments.map(({ filename }) => filename),
          control.photo?.name ?? '',
        ];
      }
      case 'evidence': {
        // Una foto sin descripción también es algo que se dejó: se dice por su nombre.
        const { description, attachments, note = '', photo } = draft as EvidenceDraft;
        return [
          description,
          note,
          ...attachments.map(({ filename }) => filename),
          photo?.name ?? '',
        ];
      }
      case 'closure':
        return [(draft as ClosureDraft).description, (draft as ClosureDraft).note ?? ''];
      default:
        return [(draft as ActionDraft).description, (draft as ActionDraft).expected ?? ''];
    }
  };
  return texts()
    .map((each) => each.trim())
    .filter((each) => each !== '')
    .join(' · ');
}

/** Lo que se perdería al recargar, esté la persona en la pantalla que esté. */
const hasUnsaved = ({ unsaved }: Work): boolean => [...unsaved.values()].some(isWritten);

export function useWork() {
  const { value, update } = useSessionMemory('scr13.review', NOTHING, hasUnsaved);
  return {
    ...value,
    draftOf: <E extends Written>(id: string, entry: E): Drafts[E] | null =>
      (value.unsaved.get(keyOf(id, entry))?.draft as Drafts[E] | undefined) ?? null,
    sendingOf: (id: string, entry: Written): Sending | null =>
      value.sending.get(keyOf(id, entry)) ?? null,
    /** El envío en duda de antes, lo recuerde o no la pantalla que lo hizo. */
    suspectOf: <E extends Entry>(id: string, entry: E): SentBy[E] | null =>
      (value.suspects.get(keyOf(id, entry)) as SentBy[E] | undefined) ?? null,
    /**
     * Cambia lo escrito **a partir de lo que hay ahora**: una subida que termina, o una firma que
     * llega, no puede volver a poner el borrador de cuando empezó. Devolver `now` no cambia nada.
     */
    keep: <E extends Written>(
      id: string,
      entry: E,
      change: (now: Drafts[E] | null) => Drafts[E] | null,
      where: Where,
    ) => {
      const key = keyOf(id, entry);
      update((last) => {
        const now = (last.unsaved.get(key)?.draft as Drafts[E] | undefined) ?? null;
        const draft = change(now);
        if (draft === now) return last;
        return {
          ...last,
          unsaved: put(last.unsaved, key, draft === null ? null : { ...where, id, entry, draft }),
          // Al volver a tocarla, el fallo del envío anterior ya se leyó.
          sending:
            last.sending.get(key)?.step === 'failed' ? put(last.sending, key, null) : last.sending,
        };
      });
    },
    track: <E extends Entry>(id: string, entry: E, sending: Sending<SentBy[E]>) => {
      const key = keyOf(id, entry);
      update((last) => ({
        ...last,
        sending: put(last.sending, key, sending),
        suspects: 'sent' in sending ? put(last.suspects, key, sending.sent) : last.suspects,
      }));
    },
    /** El envío terminó: registrado, su borrador se va; si no, lo escrito se queda. */
    settle: (id: string, entry: Entry, outcome: 'registered' | 'rejected' | 'failed') => {
      const key = keyOf(id, entry);
      update((last) => ({
        ...last,
        unsaved: outcome === 'registered' ? put(last.unsaved, key, null) : last.unsaved,
        sending: put(last.sending, key, outcome === 'failed' ? { step: 'failed' } : null),
        suspects: outcome === 'registered' ? put(last.suspects, key, null) : last.suspects,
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
