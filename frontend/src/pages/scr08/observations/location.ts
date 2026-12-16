/**
 * Cómo está la lista, en la dirección: la pestaña, la zona, hasta dónde se ha pedido, el día abierto y
 * la observación de la que se vuelve. Así «atrás», recargar y «Volver a…» dejan en el mismo sitio.
 * Cada parámetro tiene su forma cerrada; lo que no se entiende se ignora.
 */
import { isDay } from '@/pages/scr13/metrics/location';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const MONTH = /^\d{4}-(?:0[1-9]|1[0-2])$/;
const identifier = (value: string | null) => (value !== null && UUID.test(value) ? value : null);

/** Hasta dónde llega una lista: lo anterior se busca por fecha, área y estado. */
export const MOST_PAGES = 20;

export interface ListPlace<T extends string> {
  /** `null`: la primera que tenga algo. */
  readonly tab: T | null;
  readonly zoneId: string | null;
  /** `aaaa-mm`: solo las que se cerraron ese mes (R-16). */
  readonly month: string | null;
  /** Hasta qué página se ha pedido. */
  readonly pages: number;
  /** El día y la zona de riesgo controlado que están abiertos. */
  readonly open: { readonly day: string; readonly zoneId: string } | null;
  /** La observación de la que se vuelve. */
  readonly observation: string | null;
}

export function readListPlace<T extends string>(
  params: URLSearchParams,
  tabs: readonly T[],
): ListPlace<T> {
  const tab = params.get('t');
  const day = params.get('d');
  const zoneOfDay = identifier(params.get('dz'));
  return {
    tab: tabs.find((candidate) => candidate === tab) ?? null,
    zoneId: identifier(params.get('z')),
    month: MONTH.test(params.get('m') ?? '') ? params.get('m') : null,
    pages: /^[1-9]\d*$/.test(params.get('p') ?? '')
      ? Math.min(Number(params.get('p')), MOST_PAGES)
      : 1,
    open: day !== null && isDay(day) && zoneOfDay !== null ? { day, zoneId: zoneOfDay } : null,
    observation: identifier(params.get('obs')),
  };
}

export function writeListPlace(place: ListPlace<string>): string {
  const params = new URLSearchParams();
  if (place.tab !== null) params.set('t', place.tab);
  if (place.zoneId !== null) params.set('z', place.zoneId);
  if (place.month !== null) params.set('m', place.month);
  if (place.pages > 1) params.set('p', String(place.pages));
  if (place.open !== null) {
    params.set('d', place.open.day);
    params.set('dz', place.open.zoneId);
  }
  if (place.observation !== null) params.set('obs', place.observation);
  return params.toString();
}
