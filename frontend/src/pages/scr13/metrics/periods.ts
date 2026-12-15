/**
 * La Semana y el Mes de Métricas (A-139, entrega 3): qué días son y cómo se nombran. La semana va
 * de lunes a domingo y el mes, del 1 al último día; los dos contienen el día de la dirección.
 */
import { text } from '@/texts';

import { fill } from './format';
import { FIRST_DAY, shiftDay } from './location';

export type PeriodView = 'week' | 'month';

export interface Period {
  readonly view: PeriodView;
  /** `aaaa-mm-dd`, el primero y el último del periodo. */
  readonly from: string;
  readonly to: string;
}

const DAY_MONTH = new Intl.DateTimeFormat('es-CO', {
  day: 'numeric',
  month: 'long',
  timeZone: 'UTC',
});
const MONTH_YEAR = new Intl.DateTimeFormat('es-CO', {
  month: 'long',
  year: 'numeric',
  timeZone: 'UTC',
});
const DAY_ONLY = new Intl.DateTimeFormat('es-CO', { day: 'numeric', timeZone: 'UTC' });

const noon = (day: string) => Date.parse(`${day}T12:00:00Z`);

/** El periodo `view` que contiene `day`. */
export function periodOf(view: PeriodView, day: string): Period {
  if (view === 'week') {
    // getUTCDay: 0 es domingo; la semana empieza el lunes.
    const back = (new Date(noon(day)).getUTCDay() + 6) % 7;
    const from = shiftDay(day, -back);
    return { view, from, to: shiftDay(from, 6) };
  }
  const from = `${day.slice(0, 7)}-01`;
  const [year, month] = [Number(day.slice(0, 4)), Number(day.slice(5, 7))];
  const last = new Date(Date.UTC(year, month, 0)).getUTCDate();
  return { view, from, to: `${day.slice(0, 7)}-${String(last).padStart(2, '0')}` };
}

/** Los días del periodo, en orden. */
export function daysOf(period: Period): readonly string[] {
  const days: string[] = [];
  for (let day = period.from; day <= period.to; day = shiftDay(day, 1)) days.push(day);
  return days;
}

/** El periodo anterior (`-1`) o el siguiente (`1`). */
export function shiftPeriod(period: Period, step: -1 | 1): Period {
  return periodOf(period.view, step < 0 ? shiftDay(period.from, -1) : shiftDay(period.to, 1));
}

/** ¿Se puede ir al anterior o al siguiente? Nunca antes del primer día ni después de hoy. */
export function canShift(period: Period, step: -1 | 1, today: string): boolean {
  return step < 0 ? shiftDay(period.from, -1) >= FIRST_DAY : shiftDay(period.to, 1) <= today;
}

/** «7 de diciembre», o solo «7» si el mes es el del otro extremo. */
function edges(period: Period): { readonly from: string; readonly to: string } {
  const sameMonth = period.from.slice(0, 7) === period.to.slice(0, 7);
  return {
    from: (sameMonth ? DAY_ONLY : DAY_MONTH).format(noon(period.from)),
    to: DAY_MONTH.format(noon(period.to)),
  };
}

/** «Del 7 al 13 de diciembre» o «diciembre de 2026». */
export function periodName(period: Period): string {
  return period.view === 'week'
    ? fill('scr13_period.week', edges(period))
    : MONTH_YEAR.format(noon(period.from));
}

/** «del 7 al 13 de diciembre» o «en diciembre», para las frases. */
export function periodWhen(period: Period): string {
  return period.view === 'week'
    ? fill('scr13_period.when.week', edges(period))
    : fill('scr13_period.when.month', { month: MONTH_YEAR.format(noon(period.from)) });
}

/** «esta semana» o «este mes». */
export function periodThis(period: Period): string {
  return text(`scr13_period.this.${period.view}`);
}
