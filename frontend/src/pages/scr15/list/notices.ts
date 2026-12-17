/**
 * Los avisos del coordinador SST, contados en una frase (entrega 7, 7A): dónde, cuándo y qué. Todo se
 * arma aquí, al leer, con los hechos que da el servidor: vale también para los avisos ya guardados, y su
 * título viejo no se enseña.
 *
 * Juntar es solo de la vista. Se juntan los de la misma clase, zona y día; nunca lo inmediato
 * (BR-LAZ-126) ni lo que no se sabe dónde o qué día fue. Para que ningún grupo salga a medias se agrupa
 * con **todos** los avisos leídos del servidor, y lo que se pagina son los grupos.
 *
 * En una zona unipersonal (BR-LAZ-06) solo se conoce la ventana. Por eso el orden sale de esa hora, no
 * del orden en que llegaron, que diría entre qué dos avisos ocurrió.
 */
import { formatInTimeZone, fromZonedTime } from 'date-fns-tz';

import { counted, fill, longDay } from '@/pages/scr13/metrics/format';
import { validTimeZone } from '@/pages/shared/timeZone';
import type { Notification } from '@/ports/scr15Notifications';
import { hasText, text } from '@/texts';

const MINUTE = 60_000;

/** Un aviso en su día y su hora. */
export interface Notice {
  readonly item: Notification;
  /** El día de la planta, `aaaa-mm-dd`; `null` si no se puede saber. */
  readonly day: string | null;
  /** «06:23» o, en zona unipersonal, «entre las 06:00 y las 07:00»; `null` si es de un día entero. */
  readonly time: string | null;
  readonly windowed: boolean;
  /** Para ordenar: la hora que se enseña, nunca una más exacta. */
  readonly order: number;
}

/** Lo que ocupa una fila: un aviso, o varios juntos. El primero es el más reciente. */
export interface Row {
  readonly key: string;
  readonly notices: readonly [Notice, ...Notice[]];
}

export interface Sections {
  readonly asks: readonly Row[];
  readonly know: readonly Row[];
  readonly own: readonly Row[];
}

const isUnread = ({ item }: Notice) => item.read_at === null;
export const unreadOf = (rows: readonly Row[]) =>
  rows.flatMap((row) => row.notices.filter(isUnread));

/** `fallback`: la hora de los avisos de la organización, que no son de ninguna planta. */
function placed(item: Notification, fallback: string): Notice {
  const { fact } = item;
  const timeZone = validTimeZone(fact.timezone ?? undefined) ? (fact.timezone ?? '') : fallback;
  const clock = (at: number) => formatInTimeZone(at, timeZone, 'HH:mm');
  if (fact.at !== null) {
    const at = Date.parse(fact.at);
    const window = fact.window_minutes;
    return {
      item,
      day: fact.day ?? formatInTimeZone(at, timeZone, 'yyyy-MM-dd'),
      time:
        window === null
          ? clock(at)
          : fill('scr15_notices.between', { from: clock(at), to: clock(at + window * MINUTE) }),
      windowed: window !== null,
      order: at,
    };
  }
  return {
    item,
    day: fact.day,
    time: null,
    windowed: false,
    order:
      fact.day === null
        ? Date.parse(item.created_at)
        : fromZonedTime(`${fact.day}T23:59:59`, timeZone).getTime(),
  };
}

/** A la misma hora manda el final del identificador, que es al azar: el principio lleva la hora. */
const tie = ({ item }: Notice) => item.notification_id.slice(-12);
const latestFirst = (a: Notice, b: Notice) => b.order - a.order || tie(a).localeCompare(tie(b));

function rowsOf(notices: readonly Notice[], kept: ReadonlySet<string>): readonly Row[] {
  const groups = new Map<string, [Notice, ...Notice[]]>();
  for (const notice of [...notices].sort(latestFirst)) {
    const { item, day } = notice;
    const zone = item.fact.zone_id;
    const key =
      item.urgency === 'immediate' || day === null || zone === null
        ? item.notification_id
        : `${item.event_name}:${zone}:${day}`;
    const group = groups.get(key);
    if (group === undefined) groups.set(key, [notice]);
    else group.push(notice);
  }
  // Lo que falta por leer, primero: nunca queda en otra página detrás de lo leído. Lo que se acaba de
  // leer no se mueve de su sitio hasta que se vuelve a entrar.
  const waits = ({ notices: own }: Row) =>
    own.some((notice) => isUnread(notice) || kept.has(notice.item.notification_id));
  const rows = [...groups].map(([key, own]): Row => ({ key, notices: own }));
  // Y de lo que falta, lo inmediato.
  const rank = (row: Row) =>
    !waits(row) ? 2 : row.notices[0].item.urgency === 'immediate' ? 0 : 1;
  return rows.sort((a, b) => rank(a) - rank(b));
}

export function sections(
  items: readonly Notification[],
  timeZone: string,
  kept: ReadonlySet<string>,
): Sections {
  const notices = items.map((item) => placed(item, timeZone));
  return {
    asks: rowsOf(
      notices.filter(({ item }) => item.asks),
      kept,
    ),
    know: rowsOf(
      notices.filter(({ item }) => !item.asks && !item.own),
      kept,
    ),
    own: rowsOf(
      notices.filter(({ item }) => item.own),
      kept,
    ),
  };
}

const upper = (phrase: string) => phrase.charAt(0).toLocaleUpperCase('es-CO') + phrase.slice(1);
const lower = (phrase: string) => phrase.charAt(0).toLocaleLowerCase('es-CO') + phrase.slice(1);

/** «hoy», «ayer» o «el 12 de diciembre». */
function dayName(day: string, today: string): string {
  const ago = Math.round((Date.parse(today) - Date.parse(day)) / 86_400_000);
  if (ago === 0) return text('scr15_notices.today');
  if (ago === 1) return text('scr15_notices.yesterday');
  return fill('scr15_notices.on_day', { day: longDay(day).split(' ').slice(1).join(' ') });
}

/** Los textos de la clase del aviso; uno que esta versión no conoce se dice con palabras comunes. */
function words(item: Notification, form: 'one' | 'many' | 'do'): string {
  // Retirar una aprobación y activar sin acuerdo llegan con la misma urgencia: lo dice el servidor.
  const { gate_change: change } = item.fact;
  const name = `scr15_notices.event.${item.event_name}`;
  const base = [
    change === null ? name : `${name}_${change}`,
    name,
    'scr15_notices.event.other',
  ].find((each) => hasText(`${each}.one`));
  return text(`${base ?? 'scr15_notices.event.other'}.${form}`);
}

function plural(item: Notification): string {
  if (item.own) return text('scr15_notices.yours');
  const key = `scr15_notices.event.${item.event_name}.do_many`;
  return hasText(key) ? text(key) : words(item, 'do');
}

const ANSWERABLE = new Set(['finding_received', 'detection_for_review_received', 'review_overdue']);
/** ¿Pide una respuesta que la observación ya tiene? */
const answered = ({ item }: Notice) =>
  ANSWERABLE.has(item.event_name) &&
  item.observation != null &&
  item.observation.lifecycle_state !== 'received' &&
  item.observation.lifecycle_state !== 'in_review';

function what(item: Notification): string {
  const { situation_es: situation, period } = item.fact;
  if (item.event_name === 'finding_received' && situation !== null) return lower(situation);
  if (item.event_name === 'monthly_package_available' && period !== null)
    return fill('scr15_notices.month', {
      month: longDay(`${period}-01`).split(' ').at(-1) ?? '',
    });
  return words(item, 'one');
}

/** «hoy 06:23», «ayer entre las 06:00 y las 07:00», «el 12 de diciembre a las 17:39», «ayer». */
function when({ day, time, windowed }: Notice, today: string): string {
  if (day === null) return '';
  const name = dayName(day, today);
  if (time === null) return name;
  const near = !name.includes(' ');
  return `${name} ${near || windowed ? time : fill('scr15_notices.at', { time })}`;
}

/** La frase del aviso; dentro de un grupo, sin la zona, que ya la dice el grupo. */
export function sentence(notice: Notice, today: string, inGroup = false): string {
  const { item } = notice;
  const zone = inGroup ? '' : (item.fact.zone_label ?? '');
  const where = [zone, when(notice, today)].filter((part) => part !== '').join(', ');
  return where === '' ? upper(what(item)) : upper(`${where}: ${what(item)}`);
}

/** Qué se le pide, o qué quiere decir. */
export function meaning(notice: Notice): string {
  if (notice.item.deep_link_ref.kind === 'unavailable') return text('scr15_notices.unavailable');
  if (notice.item.own) return text('scr15_notices.yours');
  return answered(notice) ? text('scr15_notices.answered_one') : words(notice.item, 'do');
}

/** Varios juntos: «Zona, ayer: 8 observaciones», y de ellas lo que falta y la más reciente. */
export function groupSentence({ notices }: Row, today: string): string {
  const [{ item, day }] = notices;
  const where = [item.fact.zone_label ?? '', day === null ? '' : dayName(day, today)];
  return `${upper(where.join(', '))}: ${String(notices.length)} ${words(item, 'many')}`;
}

export function groupMeaning({ notices }: Row): string {
  const [latest] = notices;
  const done = notices.filter(answered).length;
  const left = notices.length - done;
  const asked =
    done === 0
      ? plural(latest.item)
      : left === 0
        ? text('scr15_notices.answered_other')
        : counted('scr15_notices.waiting', left);
  if (latest.time === null) return asked;
  const time = latest.windowed ? latest.time : fill('scr15_notices.at', { time: latest.time });
  return `${asked}. ${fill('scr15_notices.latest', { time })}`;
}
