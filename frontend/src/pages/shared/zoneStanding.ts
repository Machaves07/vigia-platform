/**
 * Qué pasos tiene una zona para el productivo real (A-141, R-13; A-144), de sus registros: una
 * compuerta aprobada no prueba que haya acta, prueba ni acuerdo. Tres son obligatorios; el acuerdo de
 * uso se recomienda, no bloquea, y se dice siempre si no está.
 */
import type { ZoneStanding } from '@/ports/zoneStanding';
import { text } from '@/texts';

export type { ZoneStanding } from '@/ports/zoneStanding';

export interface Step {
  readonly id: 'camera' | 'scope' | 'test' | 'agreement';
  readonly state: 'done' | 'missing' | 'repeat' | 'recommended' | 'to_check';
}

/**
 * Del acta solo se sabe que existe y qué dice: no que sea cierta. El servidor no distingue una
 * sintética, así que nunca está «hecha»: está registrada y por comprobar, falte o no algo más.
 */
export function stepsOf(zone: ZoneStanding): readonly Step[] {
  const tested = zone.site_test_closed_at !== null;
  // Un equipo que dejó de enviar datos no es una cámara lista, esté o no aprobado su uso.
  const camera = zone.node_assigned && zone.reporting && zone.catalog_version !== null;
  const test = !tested ? 'missing' : zone.site_test_repeat ? 'repeat' : 'done';
  return [
    { id: 'camera', state: camera ? 'done' : 'missing' },
    { id: 'scope', state: zone.scope_record ? 'to_check' : 'missing' },
    { id: 'test', state: test },
    { id: 'agreement', state: zone.agreement_approved_at === null ? 'recommended' : 'done' },
  ];
}

/**
 * Los obligatorios: cuántos faltan por hacer y cuántos hay que comprobar. El acuerdo no cuenta
 * (A-144).
 */
export function mandatoryOf(zone: ZoneStanding): {
  readonly total: number;
  readonly missing: number;
  readonly toCheck: number;
} {
  const own = stepsOf(zone).filter(({ id }) => id !== 'agreement');
  return {
    total: own.length,
    missing: own.filter(({ state }) => state === 'missing' || state === 'repeat').length,
    toCheck: own.filter(({ state }) => state === 'to_check').length,
  };
}

/**
 * Está en uso, pero sin todos sus registros: lo que se guarda sirve para probar. Desde el día en que
 * la zona cuenta (`counts_from`, A-152) ya no es un ensayo: lo que falte se sigue diciendo aparte.
 */
export function isTrial(zone: ZoneStanding): boolean {
  return zone.in_use && zone.counts_from == null && mandatoryOf(zone).missing > 0;
}

/**
 * Con las dos compuertas aprobadas y sin datos de su equipo: debería verse y no se ve. Nunca se
 * aparta con las que no están en uso.
 */
export function isBlind(zone: ZoneStanding): boolean {
  return (
    zone.not_in_use === 'silent' ||
    zone.not_in_use === 'never_reported' ||
    zone.not_in_use === 'node_not_assigned'
  );
}

/** «11 de diciembre», y con el año si no es el de ahora, en la hora de la planta. */
export function dayOf(instant: string, timeZone: string, now: number): string {
  if (!Number.isFinite(Date.parse(instant))) return text('common.unknown');
  const year = (at: number | string) =>
    new Intl.DateTimeFormat('es-CO', { year: 'numeric', timeZone }).format(new Date(at));
  return new Intl.DateTimeFormat('es-CO', {
    day: 'numeric',
    month: 'long',
    timeZone,
    ...(year(instant) === year(now) ? {} : { year: 'numeric' }),
  }).format(new Date(instant));
}
