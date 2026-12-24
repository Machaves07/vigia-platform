/**
 * Lo que dice AngeLIA en Métricas (A-138, A-139): frases fijas elegidas por reglas, en primera
 * persona y de tú. Sale de las cifras del servidor, aconseja por dónde empezar y no decide nada.
 *
 * Ninguna frase habla del estado de una zona (P2): si no vio a nadie con la máquina en marcha, solo
 * dice que no lo vio en los minutos con dato; sin datos, que no sabe qué pasó. La cifra es lo visto en
 * marcha (A-139), no la exposición, que es el tiempo en zona (A-154).
 */
import { createElement, Fragment, type ReactNode } from 'react';

import type {
  MeasuredCounts,
  MeasuredDay,
  MeasuredNode,
  MeasuredZone,
} from '@/ports/scr13Measured';
import { isTrialDay } from '@/pages/shared/Trial';
import { text } from '@/texts';
import { clockAt, counted, decimal, fill, percent, rich, weekday } from './format';
import { duration } from '@/texts/duration';

export interface Speech {
  readonly said: ReactNode;
  readonly advice: string | null;
}

/** La zona con su nombre y su único día pedido. */
export interface ZoneDay {
  readonly zone: MeasuredZone;
  readonly day: MeasuredDay;
  readonly name: string;
}

/** «hoy» o «el sábado». */
function when(day: string, today: string): string {
  return day === today
    ? text('scr13_day.when.today')
    : fill('scr13_day.when.day', { weekday: weekday(day) });
}

const capital = (value: string) => value.charAt(0).toLocaleUpperCase('es-CO') + value.slice(1);

/** Lo que vale la pena decir de las observaciones: cuántas faltan y, a quien clasifica, el consejo. */
function aboutReview(counts: MeasuredCounts, canClassify: boolean): string {
  if (counts.pending > 0)
    return counted(canClassify ? 'scr13_day.say.review' : 'scr13_day.say.left', counts.pending);
  return text(
    counts.registered > 0 ? 'scr13_day.say.all_reviewed' : 'scr13_day.say.none_to_review',
  );
}

/** Si la zona no estuvo activa todo lo transcurrido del día, desde o hasta cuándo lo estuvo. */
function aboutActivation({ zone, day }: ZoneDay): string | null {
  const first = day.active[0];
  const last = day.active.at(-1);
  if (first === undefined || last === undefined) return text('scr13_day.say.never_active');
  if (first.from > 0)
    return fill('scr13_day.say.activated', { time: clockAt(day.start, first.from, zone.timezone) });
  if (last.to < day.elapsed_minutes)
    return fill('scr13_day.say.deactivated', { time: clockAt(day.start, last.to, zone.timezone) });
  return null;
}

/**
 * Ninguna zona mandó un solo minuto ese día. Si tampoco se esperaba ninguno (el día empieza, o la
 * zona aún no existía), no falta nada: no se habla de la conexión.
 */
export function silentSpeech(zones: readonly ZoneDay[], today: string): Speech {
  const [first] = zones;
  const day = first?.day.day ?? today;
  const expected = zones.some((zone) => zone.day.totals.minutes_expected > 0);
  const key = expected ? 'no_data' : day === today ? 'too_soon' : 'too_early';
  return {
    said: fill(`scr13_day.say.${key}`, {
      place:
        zones.length === 1 && first !== undefined
          ? first.name
          : fill('scr13_day.place.zones', { count: zones.length }),
      when: when(day, today),
    }),
    advice: text(`scr13_day.say.${key}_hint`),
  };
}

export function zoneSpeech(entry: ZoneDay, today: string, canClassify: boolean): Speech {
  const { day, name } = entry;
  const { totals, counts } = day;
  if (totals.minutes_received === 0) return silentSpeech([entry], today);
  if (totals.exposure_ms === 0)
    return {
      said: fill('scr13_day.say.no_exposure', { place: name }),
      advice: text('scr13_day.say.no_exposure_hint'),
    };
  const values = {
    place: name,
    duration: duration(totals.exposure_ms),
    percent: percent(totals.exposure_ratio),
    moments: counted('scr13_day.say.moments', day.exposure_moments),
    part: duration(totals.pending_ms),
  };
  let key = 'scr13_day.say.zone';
  if (totals.controlled_ms === totals.exposure_ms) key = 'scr13_day.say.zone_controlled';
  else if (totals.controlled_ms > 0)
    key =
      totals.controlled_ms + totals.pending_ms === totals.exposure_ms
        ? 'scr13_day.say.zone_pending'
        : 'scr13_day.say.zone_mixed';
  return {
    said: rich(key, values),
    advice: aboutActivation(entry) ?? aboutReview(counts, canClassify),
  };
}

/**
 * Por qué zona empezar: de las que tienen observaciones por revisar, primero aquellas en que nada fue
 * riesgo controlado y, entre iguales, la que más tiene por revisar.
 */
export function startingZone(zones: readonly ZoneDay[]): ZoneDay | null {
  // Lo del ensayo no espera respuesta (A-152).
  const pending = zones.filter(
    ({ zone, day }) => day.counts.pending > 0 && !isTrialDay(zone, day.day),
  );
  return (
    [...pending].sort(
      (a, b) =>
        Number(a.day.totals.controlled_ms > 0) - Number(b.day.totals.controlled_ms > 0) ||
        b.day.counts.pending - a.day.counts.pending,
    )[0] ?? null
  );
}

/** Lo que dice de un nodo: `zones`, las que mandaron datos; `place`, cómo se llaman juntas. */
export function nodeSpeech(
  node: MeasuredNode,
  zones: readonly ZoneDay[],
  place: string,
  today: string,
  canClassify: boolean,
): Speech {
  const day = zones[0]?.day.day ?? today;
  const moment = when(day, today);
  if (node.totals.exposure_ms === 0)
    return {
      said: fill('scr13_day.say.no_exposure', { place }),
      advice: text('scr13_day.say.no_exposure_hint'),
    };
  const values = {
    when: capital(moment),
    place,
    duration: duration(node.totals.exposure_ms),
    percent: percent(node.totals.exposure_ratio),
  };
  const top = zones.find(({ zone }) => zone.zone_id === node.top_zone_id);
  const several = zones.length > 1;
  const share =
    several && top !== undefined && node.top_zone_share !== null
      ? ` ${fill('scr13_day.say.share', {
          share: `${decimal(node.top_zone_share * 100, 0)}\u00a0%`,
          zone: top.name,
        })}`
      : null;
  // Las zonas sin nodo no son la misma máquina: no hay porcentaje conjunto.
  const joint = node.totals.exposure_ratio !== null;
  const key = !several ? 'node_single' : joint ? 'node' : 'node_apart';
  const said = createElement(Fragment, null, rich(`scr13_day.say.${key}`, values), share);
  if (zones.every(({ day: each }) => each.active.length === 0))
    return { said, advice: text('scr13_day.say.zones_inactive') };
  const start = startingZone(zones);
  if (start === null || !canClassify) return { said, advice: aboutReview(node.counts, false) };
  const uncontrolled =
    several && start.day.totals.controlled_ms === 0 && start.zone.zone_id !== node.top_zone_id;
  const advice = uncontrolled ? 'start_with_uncontrolled' : 'start_with';
  return {
    said,
    advice: `${fill(`scr13_day.say.${advice}`, { zone: start.name })} ${counted('scr13_day.say.left', start.day.counts.pending)}`,
  };
}
