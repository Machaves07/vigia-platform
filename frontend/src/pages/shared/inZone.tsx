/**
 * La exposición en la consola (A-154, E6): el **tiempo en zona** de la serie única, tal como lo da
 * el servidor (`in_zone`), y la cifra de cada observación (`time_in_zone_ms`). Aquí no se suma ni
 * se recalcula nada: se elige el texto. Métricas, Mes, las listas, el historial y la hoja de vida
 * leen la exposición con estas funciones, y la duración con el único formateador (R-EXP-12).
 *
 * - **Lo que suma** es `counted_ms` (confirmado y por revisar). El riesgo controlado va aparte y
 *   nunca suma (D3).
 * - **Sin cifra**, por qué (R-EXP-7): «No calculable» sin señal dura, nunca 0 (D11); «Sin dato» si
 *   faltó un insumo o la respuesta no trae la exposición.
 * - **Marcas del periodo**: «en curso, hasta ahora» (D9) y, si no está en curso, «parcial». Las dos
 *   no van juntas: un periodo que no ha terminado no se compara con el umbral del periodo entero.
 * - **Varias zonas** (R-EXP-10, D12): «suma de las zonas» y el porcentaje «hasta».
 * - **El porcentaje** es sobre el tiempo observable (D8), nunca sobre el tiempo en marcha.
 * - **Lo visto en marcha** (A-139) sale solo como dato secundario, con su nombre (R-EXP-11).
 * - **El ensayo** (A-152) se decide en un solo punto, `trialText`.
 */
import type { ReactNode } from 'react';

import { percentOf as percent } from '@/pages/shared/percent';
import { TrialMark } from '@/pages/shared/Trial';
import { text } from '@/texts';
import { duration } from '@/texts/duration';
import { label } from '@/texts/labels';

/** Lo común a la exposición de un periodo en Métricas: día, zona, nodo y resumen. */
export interface InZone {
  readonly status: 'computed' | 'partial' | 'not_computable' | 'unavailable';
  readonly in_progress: boolean;
  readonly confirmed_ms: number | null;
  readonly pending_ms: number | null;
  readonly controlled_ms: number | null;
  readonly counted_ms: number | null;
  readonly observable_ms: number | null;
  readonly ratio: number | null;
  readonly trial_ms?: number | null;
}

/** La exposición con cifras, ya comprobada. */
export interface Counted {
  readonly counted: number;
  readonly confirmed: number;
  readonly pending: number;
  readonly controlled: number;
  readonly ratio: number | null;
  readonly partial: boolean;
  readonly inProgress: boolean;
  readonly trial: number | null;
}

const fillIn = (key: string, values: Readonly<Record<string, string>>): string =>
  Object.entries(values).reduce(
    (said, [name, value]) => said.replaceAll(`{${name}}`, value),
    text(key),
  );

/** Las cifras, o `null` si no las hay (sin señal dura, falta un insumo o no vino la exposición). */
export function countedOf(inZone: InZone | null | undefined): Counted | null {
  if (inZone == null) return null;
  if (inZone.status === 'not_computable' || inZone.status === 'unavailable') return null;
  if (inZone.counted_ms === null) return null;
  return {
    counted: inZone.counted_ms,
    confirmed: inZone.confirmed_ms ?? 0,
    pending: inZone.pending_ms ?? 0,
    controlled: inZone.controlled_ms ?? 0,
    ratio: inZone.ratio,
    partial: inZone.status === 'partial',
    inProgress: inZone.in_progress,
    trial: inZone.trial_ms ?? null,
  };
}

/** El estado sin cifra: `not_computable` o `unavailable` (también si la respuesta no la trae). */
export function missingOf(inZone: InZone | null | undefined): 'not_computable' | 'unavailable' {
  return inZone?.status === 'not_computable' ? 'not_computable' : 'unavailable';
}

/** La cifra principal: lo que suma, o por qué no hay. */
export function inZoneValue(inZone: InZone | null | undefined): string {
  const found = countedOf(inZone);
  if (found === null) return label('in_zone_status', missingOf(inZone));
  return duration(found.counted);
}

/** Por qué no hay cifra, en una frase corta. */
export function missingHint(inZone: InZone | null | undefined): string {
  return text(`common.in_zone.${missingOf(inZone)}_hint`);
}

/**
 * Las marcas del periodo: «en curso, hasta ahora», o «parcial»; nunca las dos. Con `zones` (más de
 * una zona sumada), «suma de las zonas».
 */
export function inZoneMarks(inZone: InZone | null | undefined, zones = 1): readonly string[] {
  const found = countedOf(inZone);
  if (found === null) return [];
  return [
    zones > 1 ? text('common.in_zone.zones_sum') : null,
    found.inProgress
      ? text('common.in_zone.in_progress')
      : found.partial
        ? text('common.in_zone.partial')
        : null,
  ].filter((mark): mark is string => mark !== null);
}

/** El porcentaje sobre lo observable (D8); entre varias zonas, «hasta» (R-EXP-10). */
export function ratioValue(inZone: InZone | null | undefined, zones = 1): string | null {
  const ratio = countedOf(inZone)?.ratio ?? null;
  if (ratio === null) return null;
  return zones > 1 ? fillIn('common.in_zone.up_to', { percent: percent(ratio) }) : percent(ratio);
}

/** La frase del porcentaje: «del tiempo observable», o «de la zona que más tuvo». */
export function ratioHint(zones = 1): string {
  return text(zones > 1 ? 'common.in_zone.ratio_up_to_hint' : 'common.in_zone.ratio_hint');
}

/**
 * El ensayo (A-152) en un **solo punto**. Decisión del dueño (26-12): lo de antes del corte se enseña
 * con su cifra y la marca «Ensayo, no cuenta», y nunca suma al total ni al porcentaje (eso ya lo hace
 * el servidor: `trial_ms` va aparte). Si algún día se enseña «sin cifras», basta con que
 * `TRIAL.withFigures` sea `false`.
 */
export const TRIAL: { readonly withFigures: boolean } = { withFigures: true };

export function trialText(ms: number | null | undefined): string | null {
  if (ms == null || ms <= 0) return null;
  return TRIAL.withFigures
    ? fillIn('common.in_zone.trial', { duration: duration(ms) })
    : text('common.in_zone.trial_plain');
}

/** La marca del ensayo con su cifra, si la hay. */
export function TrialPart({ ms }: { readonly ms: number | null | undefined }): ReactNode {
  const said = trialText(ms);
  if (said === null) return null;
  return (
    <p data-part="in_zone_trial">
      <TrialMark /> {said}
    </p>
  );
}

/** Lo visto en marcha (A-139), como dato secundario y con su nombre (R-EXP-11). */
export function seenRunningText(ms: number): string {
  return fillIn('common.in_zone.seen_running', { duration: duration(ms) });
}

export function SeenRunning({
  ms,
  className,
}: {
  readonly ms: number | null | undefined;
  readonly className?: string | undefined;
}): ReactNode {
  if (ms == null || ms <= 0) return null;
  return (
    <p className={className} data-part="seen_running">
      {seenRunningText(ms)}
    </p>
  );
}

/** Lo que el servidor da de una observación (Métricas, listas, historial). */
export interface ObservedInZone {
  readonly time_in_zone_ms?: number | null;
  readonly time_in_zone_approximate?: boolean | null;
  readonly counted_ms?: number | null;
  readonly counted_status?:
    | 'counts'
    | 'controlled'
    | 'not_counted_state'
    | 'not_counted_standard'
    | 'trial'
    | 'not_computable'
    | null;
  readonly uncovered_ms?: number | null;
  readonly shared_ms?: number | null;
}

/** La cifra de una observación (R-EXP-8, D7) y, si no suma entera, por qué. */
export interface Figure {
  /** El tiempo en zona; `null` sin cifra por observación (zona unipersonal) o sin dato. */
  readonly ms: number | null;
  /** «38 s», «≈ 38 s», «Sin dato» o, en una zona unipersonal, `null`: no se dice nada. */
  readonly value: string | null;
  readonly notes: readonly string[];
}

/**
 * La cifra de cada observación es su tiempo en zona, la misma en todas las pantallas. En una zona
 * unipersonal (R-EXP-9, D4) no hay ninguna cifra por observación: solo sumas por ventana.
 */
export function figureOf(observed: ObservedInZone, single: boolean): Figure {
  if (single) return { ms: null, value: null, notes: [] };
  const ms = observed.time_in_zone_ms ?? null;
  if (ms === null) return { ms: null, value: text('common.in_zone.no_figure'), notes: [] };
  const said = duration(ms);
  const value =
    observed.time_in_zone_approximate === true
      ? fillIn('common.in_zone.approximate', { duration: said })
      : said;
  return { ms, value, notes: notesOf(observed) };
}

function notesOf(observed: ObservedInZone): readonly string[] {
  switch (observed.counted_status) {
    case 'controlled':
      return [text('common.in_zone.note.controlled')];
    case 'not_counted_state':
    case 'not_counted_standard':
      return [text('common.in_zone.note.not_counted')];
    case 'trial':
      return [text('common.in_zone.trial_plain')];
    case 'not_computable':
      return [text('common.in_zone.note.no_signal')];
    case 'counts': {
      const shared = observed.shared_ms ?? 0;
      const uncovered = observed.uncovered_ms ?? 0;
      return [
        shared > 0 ? fillIn('common.in_zone.note.shared', { duration: duration(shared) }) : null,
        uncovered > 0
          ? fillIn('common.in_zone.note.uncovered', { duration: duration(uncovered) })
          : null,
      ].filter((note): note is string => note !== null);
    }
    default:
      return [];
  }
}
