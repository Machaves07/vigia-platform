/**
 * Lo que dice AngeLIA en Métricas (A-138, A-139): frases fijas elegidas por reglas, en primera
 * persona y de tú. Sale de las cifras del servidor, aconseja por dónde empezar y no decide nada.
 *
 * Ninguna frase habla del estado de una zona (P2): si no contó tiempo en zona, solo dice que no lo
 * contó en lo observable; sin datos, que no sabe qué pasó. La cifra es la exposición, el tiempo en zona
 * de la serie (A-154, E6); lo visto con la máquina en marcha (A-139) no sale en la frase.
 */
import { createElement, Fragment, type ReactNode } from 'react';

import type {
  MeasuredCounts,
  MeasuredDay,
  MeasuredNode,
  MeasuredZone,
} from '@/ports/scr13Measured';
import { countedOf, missingOf, ratioValue, type InZone } from '@/pages/shared/inZone';
import { isTrialDay } from '@/pages/shared/Trial';
import { text } from '@/texts';
import { clockAt, counted, fill, rich, weekday } from './format';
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

/**
 * La frase de la exposición (A-154, E6): el tiempo en zona que suma, sobre lo observable, lo por
 * revisar y el riesgo controlado aparte (D3). Sin cifras, por qué (D11: sin señal dura, nunca 0).
 * `zones`: con más de una, la suma de las zonas y el porcentaje «hasta» (R-EXP-10).
 */
function exposureSaid(
  inZone: InZone | null | undefined,
  values: Readonly<Record<string, string>>,
  zones = 1,
): ReactNode | null {
  const found = countedOf(inZone);
  if (found === null) return fill(`scr13_day.say.in_zone_${missingOf(inZone)}`, values);
  if (found.counted === 0 && found.controlled === 0) return null;
  const parts: ReactNode[] = [];
  if (found.counted === 0)
    parts.push(
      rich('scr13_day.say.in_zone_all_controlled', {
        ...values,
        controlled: duration(found.controlled),
      }),
    );
  else {
    const ratio = ratioValue(inZone, zones);
    const key =
      zones > 1
        ? ratio === null
          ? 'scr13_day.say.in_zone_zones'
          : 'scr13_day.say.in_zone_zones_ratio'
        : ratio === null
          ? 'scr13_day.say.in_zone'
          : 'scr13_day.say.in_zone_ratio';
    parts.push(rich(key, { ...values, duration: duration(found.counted), percent: ratio ?? '' }));
    if (found.pending > 0)
      parts.push(' ', rich('scr13_day.say.in_zone_pending', { part: duration(found.pending) }));
    if (found.controlled > 0)
      parts.push(
        ' ',
        rich('scr13_day.say.in_zone_controlled', { controlled: duration(found.controlled) }),
      );
  }
  if (found.inProgress) parts.push(' ', text('scr13_day.say.in_zone_in_progress'));
  return createElement(Fragment, null, ...parts);
}

export function zoneSpeech(entry: ZoneDay, today: string, canClassify: boolean): Speech {
  const { day, name } = entry;
  const { totals, counts } = day;
  if (totals.minutes_received === 0) return silentSpeech([entry], today);
  const said = exposureSaid(day.in_zone, { place: name });
  if (said === null)
    return {
      said: fill('scr13_day.say.no_exposure', { place: name }),
      advice: aboutActivation(entry) ?? text('scr13_day.say.no_exposure_hint'),
    };
  return {
    said,
    advice: aboutActivation(entry) ?? aboutReview(counts, canClassify),
  };
}

/** El riesgo controlado del día según la serie (D3); sin cifras, nada. */
const controlledOf = ({ day }: ZoneDay): number => countedOf(day.in_zone)?.controlled ?? 0;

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
        Number(controlledOf(a) > 0) - Number(controlledOf(b) > 0) ||
        b.day.counts.pending - a.day.counts.pending,
    )[0] ?? null
  );
}

/** Lo que dice de un nodo: `zones`, las que mandaron datos; `place`, cómo se llaman juntas. */
export function nodeSpeech(
  node: MeasuredNode,
  zones: readonly ZoneDay[],
  place: string,
  canClassify: boolean,
): Speech {
  const several = zones.length > 1;
  const exposure = exposureSaid(
    node.in_zone,
    { place: several ? place : (zones[0]?.name ?? place) },
    several ? zones.length : 1,
  );
  if (exposure === null)
    return {
      said: fill('scr13_day.say.no_exposure', { place }),
      advice: text('scr13_day.say.no_exposure_hint'),
    };
  const said = exposure;
  if (zones.every(({ day: each }) => each.active.length === 0))
    return { said, advice: text('scr13_day.say.zones_inactive') };
  const start = startingZone(zones);
  if (start === null || !canClassify) return { said, advice: aboutReview(node.counts, false) };
  const advice =
    several && controlledOf(start) === 0 && zones.some((each) => controlledOf(each) > 0)
      ? 'start_with_uncontrolled'
      : 'start_with';
  return {
    said,
    advice: `${fill(`scr13_day.say.${advice}`, { zone: start.name })} ${counted('scr13_day.say.left', start.day.counts.pending)}`,
  };
}
