/**
 * Dónde está la persona en Métricas, en la dirección: la zona, el periodo, el día, el filtro de la
 * lista y la observación de la que vuelve. Así «atrás» funciona y se vuelve al mismo punto.
 *
 * `?z=<zona>&v=mes|semana&d=2026-03-10&f=pending&o=largo&obs=<de la que vuelve>&ver=<la que se está
 * viendo>&dudosa=1`, que dice que la que se ve no está en el día medido (7E). Lo que falta vale lo de
 * siempre: todas las zonas, el día de hoy, todas las observaciones y por hora. Un valor que no se
 * entiende se ignora: nunca rompe la pantalla.
 */
import type { MinuteState } from '@/ports/scr13Measured';

type View = 'day' | 'week' | 'month';
export type Filter = 'all' | Exclude<MinuteState, 'unobserved'>;
export type Order = 'hour' | 'longest';

export interface Place {
  readonly zoneId: string | null;
  readonly view: View;
  /** `aaaa-mm-dd`, o `null` = hoy en la hora de la planta. */
  readonly day: string | null;
  readonly filter: Filter;
  readonly order: Order;
  /** La observación que se abrió desde aquí: al volver, la lista la enseña. */
  readonly observation: string | null;
  /** La observación que se está viendo en lugar del día. */
  readonly review: string | null;
  /** La que se ve es una dudosa: se abre con su detalle por sí solo, sin el día. */
  readonly doubtful?: boolean;
}

const VIEWS: Readonly<Record<string, View>> = { mes: 'month', semana: 'week' };
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const FILTERS: readonly Filter[] = [
  'all',
  'pending',
  'confirmed',
  'false_alarm',
  'authorized',
  'controlled',
];

/** Entre qué días se puede pedir: fuera, ni había zonas ni el calendario da un día anterior. */
export const FIRST_DAY = '2020-01-01';
const LAST_DAY = '2099-12-31';

/** ¿Es `value` un día del calendario que se pueda pedir? `2026-02-30` no lo es. */
export function isDay(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value < FIRST_DAY || value > LAST_DAY) return false;
  const at = Date.parse(`${value}T00:00:00Z`);
  return Number.isFinite(at) && new Date(at).toISOString().slice(0, 10) === value;
}

/** El día `days` días después (o antes) de `day`, en el calendario. */
export function shiftDay(day: string, days: number): string {
  return new Date(Date.parse(`${day}T00:00:00Z`) + days * 86_400_000).toISOString().slice(0, 10);
}

function identifier(value: string | null): string | null {
  return value !== null && UUID.test(value) ? value : null;
}

export function readPlace(params: URLSearchParams): Place {
  const day = params.get('d');
  const filter = params.get('f');
  return {
    zoneId: identifier(params.get('z')),
    view: VIEWS[params.get('v') ?? ''] ?? 'day',
    day: day !== null && isDay(day) ? day : null,
    filter: FILTERS.find((candidate) => candidate === filter) ?? 'all',
    order: params.get('o') === 'largo' ? 'longest' : 'hour',
    observation: identifier(params.get('obs')),
    review: identifier(params.get('ver')),
    ...(params.get('dudosa') === '1' && identifier(params.get('ver')) !== null
      ? { doubtful: true }
      : {}),
  };
}

export function writePlace(place: Place): URLSearchParams {
  const params = new URLSearchParams();
  if (place.zoneId !== null) params.set('z', place.zoneId);
  if (place.view === 'month') params.set('v', 'mes');
  if (place.view === 'week') params.set('v', 'semana');
  if (place.day !== null) params.set('d', place.day);
  if (place.filter !== 'all') params.set('f', place.filter);
  if (place.order === 'longest') params.set('o', 'largo');
  if (place.observation !== null) params.set('obs', place.observation);
  if (place.review !== null) params.set('ver', place.review);
  if (place.review !== null && place.doubtful === true) params.set('dudosa', '1');
  return params;
}
