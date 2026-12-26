/**
 * Puerto de SCR-13 para la exposición por zona y día: el tiempo en zona de la serie única (`in_zone`,
 * A-154) y, aparte, lo visto con la máquina en marcha (A-139). El servidor suma, reparte y
 * autoriza; la consola pide un día y lo muestra.
 *
 * Sin `zoneId`, las zonas que la sesión puede leer, agrupadas por nodo. Una respuesta de otro día o
 * de otra zona no se pinta nunca.
 */
import type { components } from '@/client/schema';
import { defineScreenPort } from './base';
import { currentTransport } from './base/http';

type Schemas = components['schemas'];

export type Measured = Schemas['MeasuredExposureOut'];
export type MeasuredNode = Schemas['MeasuredNodeOut'];
export type MeasuredZone = Schemas['MeasuredZoneOut'];
export type MeasuredDay = Schemas['MeasuredDayOut'];
export type MeasuredTotals = Schemas['MeasuredTotalsOut'];
export type MeasuredCounts = Schemas['MeasuredCountsOut'];
export type MeasuredMoment = Schemas['MeasuredMomentOut'];
export type MeasuredObservation = Schemas['MeasuredObservationOut'];
export type MeasuredSpan = Schemas['MeasuredSpanOut'];
export type MeasuredSignal = Schemas['MeasuredSignalOut'];
/** El resumen de la Semana y el Mes (A-139, entrega 3): por día, hora y franja, sin minutos. */
export type MeasuredSummary = Schemas['MeasuredSummaryOut'];
export type MeasuredSummaryZone = Schemas['MeasuredSummaryZoneOut'];
export type MeasuredSummaryDay = Schemas['MeasuredSummaryDayOut'];
export type MeasuredSummaryHour = Schemas['MeasuredSummaryHourOut'];
export type MeasuredSummaryBand = Schemas['MeasuredSummaryBandOut'];
export type MeasuredSummarySignal = Schemas['MeasuredSummarySignalOut'];
/** La exposición desde la serie del tiempo en zona (A-154, E5): de un periodo y de un día. */
export type MeasuredInZone = Schemas['MeasuredInZoneOut'];
export type MeasuredInZoneDay = Schemas['MeasuredInZoneDayOut'];
export type MeasuredInZoneHour = Schemas['MeasuredInZoneHourOut'];
export type MeasuredInZoneSpan = Schemas['MeasuredInZoneSpanOut'];
export type MeasuredSummaryInZoneBand = Schemas['MeasuredSummaryInZoneBandOut'];
/** Cómo cuenta un minuto con presencia en marcha, y el estado de una observación. */
export type MinuteState = Schemas['MinuteState'];
export type HierarchyPlant = Schemas['PlantView'];
export type HierarchyNode = Schemas['NodeView'];

export const measuredPort = defineScreenPort('SCR-13', {
  hierarchy: {
    kind: 'read',
    status: 'fixed',
    operationId: 'hierarchy_hierarchy_get',
    permission: 'session',
  },
  measured: {
    kind: 'read',
    status: 'fixed',
    operationId: 'get_measured_exposure_accreditation_measured_exposure_get',
    permission: 'metrics.read',
  },
  summary: {
    kind: 'read',
    status: 'fixed',
    operationId: 'get_measured_summary_accreditation_measured_exposure_summary_get',
    permission: 'metrics.read',
  },
});

export function measuredClock() {
  return currentTransport().clock;
}

/** Lo visto en marcha de un día local, de una zona o de todas las de la sesión. */
export async function readDay(
  day: string,
  zoneId: string | null,
  signal: AbortSignal,
): Promise<Measured> {
  const data = await measuredPort.measured.read(
    { query: { from: day, to: day, ...(zoneId === null ? {} : { zone_id: zoneId }) } },
    signal,
  );
  if (
    data.from !== day ||
    data.to !== day ||
    data.zones.some((zone) => zone.days.length !== 1 || zone.days[0]?.day !== day)
  )
    throw new Error('Exposición de otro día.');
  if (zoneId !== null && (data.zones.length !== 1 || data.zones[0]?.zone_id !== zoneId))
    throw new Error('Exposición de otra zona.');
  return data;
}

/** Las zonas que caben en un resumen de un mes: el servidor admite 155 zona-días. */
export const SUMMARY_ZONES = 5;

/** El resumen de los días `[from, to]`, de esas zonas o de todas las de la sesión. */
export async function readSummary(
  from: string,
  to: string,
  zoneIds: readonly string[] | null,
  signal: AbortSignal,
): Promise<MeasuredSummary> {
  const data = await measuredPort.summary.read(
    { query: { from, to, ...(zoneIds === null ? {} : { zone_id: [...zoneIds] }) } },
    signal,
  );
  const spans = (first: string) =>
    Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${first}T00:00:00Z`)) / 86_400_000) + 1;
  if (
    data.from !== from ||
    data.to !== to ||
    data.zones.some(({ days, counts_from: since }) => {
      // Si la zona empieza a contar dentro del periodo, sus días son los de esa fecha en adelante (A-152).
      const first = since != null && since > from && since <= to ? since : from;
      return days.length !== spans(first) || days[0]?.day !== first;
    })
  )
    throw new Error('Resumen de otro periodo.');
  if (zoneIds !== null && data.zones.map((zone) => zone.zone_id).join() !== zoneIds.join())
    throw new Error('Resumen de otra zona.');
  return data;
}
