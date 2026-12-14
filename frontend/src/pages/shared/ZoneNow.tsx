/**
 * Si AngeLIA está viendo cada zona ahora (H-11, A-141): en línea y la cámara ve bien, a medias, no la
 * ve, o sin conexión. Habla de la cámara, nunca de la zona (P2), y lleva la hora en que se comprobó:
 * no se actualiza sola, porque cada consulta de la cobertura queda en la auditoría. Se pide una vez
 * por apertura, para todas las zonas a la vez; si una falla, las demás se ven igual.
 */
import { formatInTimeZone } from 'date-fns-tz';
import type { ReactNode } from 'react';

import { causeLabel, encodingFor } from '@/components/ObservabilityBadge/encoding';
import { EyeIcon } from '@/components/ObservabilityBadge/EyeIcon';
import { findingsClock, findingsPort, type Coverage } from '@/ports/scr08Findings';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';

import { scopeOf } from './sessionScope';
import { validTimeZone } from './timeZone';
import styles from './coordinator.module.css';

const COVERAGE = 'GET /zones/{zone_id}/coverage/at';
/** Zonas que se comprueban al abrir, como en el inicio de siempre. */
const MOST_ZONES = 50;

/** Cada apertura de una pantalla es una consulta nueva. */
let openings = 0;
export const nextOpening = () => (openings += 1);

/** La cobertura de ahora por zona: `null` si esa zona no se pudo comprobar. */
export type ZonesNow = ReadonlyMap<string, Coverage | null>;

/** `undefined` mientras se comprueba; `null` si la sesión no puede consultarla. */
export function useZonesNow(
  zoneIds: readonly string[],
  opening: number,
  enabled = true,
): ZonesNow | null | undefined {
  const { principal } = useUiSession();
  const zones = zoneIds.slice(0, MOST_ZONES);
  const allowed = principal?.effective_permissions.includes('coverage.read') ?? false;
  const query = useScreenQuery({
    key: screenKey({
      screen: 'home',
      operation: COVERAGE,
      scope: scopeOf(principal),
      concession: principal?.concession_id ?? null,
      params: { zones, opening },
    }),
    policy: policyFor(COVERAGE),
    enabled: enabled && allowed && zones.length > 0,
    read: async ({ signal }): Promise<ZonesNow> => {
      const instant = new Date(findingsClock().now()).toISOString();
      const read = await Promise.allSettled(
        zones.map((zone_id) =>
          findingsPort.coverage.read({ path: { zone_id }, query: { instant } }, signal),
        ),
      );
      signal.throwIfAborted();
      return new Map(
        zones.map((zone, index) => {
          const result = read[index];
          return [zone, result?.status === 'fulfilled' ? result.value : null];
        }),
      );
    },
  });
  return allowed ? query.data : null;
}

type Standing = 'seen' | 'partly' | 'unseen' | 'offline' | 'inactive' | 'unknown';

/** Qué se dice de una cobertura. La causa de la plataforma manda: sin conexión no se sabe nada. */
export function standingOf(coverage: Coverage | null): Standing {
  if (coverage === null) return 'unknown';
  if (coverage.causes.includes('zone_not_active')) return 'inactive';
  if (coverage.causes.some((cause) => cause === 'no_communication' || cause === 'never_reported'))
    return 'offline';
  if (coverage.state === 'observable') return 'seen';
  if (coverage.state === 'degraded') return 'partly';
  return coverage.state === 'not_observable' ? 'unseen' : 'unknown';
}

/** Lo que el coordinador tiene que saber: se ve por el icono y el texto, no solo por el color. */
const WARNS: ReadonlySet<Standing> = new Set(['partly', 'unseen', 'offline', 'unknown']);

export function ZoneNow({
  zoneId,
  now,
  timeZone,
}: {
  readonly zoneId: string;
  readonly now: ZonesNow | null | undefined;
  readonly timeZone: string;
}): ReactNode {
  if (now === null) return null;
  if (now === undefined)
    return (
      <p className={styles.now} data-part="zone_now" data-standing="checking">
        {text('coordinator.now.checking')}
      </p>
    );
  if (!now.has(zoneId)) return null;
  const coverage = now.get(zoneId) ?? null;
  const standing = standingOf(coverage);
  const cause = standing === 'partly' || standing === 'unseen' ? coverage?.causes[0] : undefined;
  const why = cause === undefined ? undefined : causeLabel(cause);
  const checked =
    coverage !== null && Number.isFinite(Date.parse(coverage.instant)) && validTimeZone(timeZone)
      ? formatInTimeZone(coverage.instant, timeZone, 'HH:mm')
      : null;
  return (
    <p
      className={WARNS.has(standing) ? `${styles.now ?? ''} ${styles.warns ?? ''}` : styles.now}
      data-part="zone_now"
      data-standing={standing}
    >
      <EyeIcon
        kind={
          standing === 'offline' || standing === 'inactive'
            ? 'eye_unknown'
            : encodingFor(coverage?.state ?? '').icon
        }
        className={styles.eye}
      />
      <span>
        <b>{text(`coordinator.now.${standing}`)}</b>
        {text(`coordinator.now.${standing}_rest`)}
        {why !== undefined && ` ${text('coordinator.now.why')} ${why}.`}
        {checked !== null && ` ${text('coordinator.now.checked')} ${checked}.`}
      </span>
    </p>
  );
}

const BLIND: ReadonlySet<Standing> = new Set(['unseen', 'offline', 'unknown']);
const NAMES = new Intl.ListFormat('es', { type: 'conjunction' });

/** Las zonas que ahora no se están viendo, dichas arriba: su tarjeta puede quedar lejos. */
export function BlindZones({
  zones,
  now,
}: {
  readonly zones: readonly { readonly zone_id: string; readonly name: string }[];
  readonly now: ZonesNow | null | undefined;
}): ReactNode {
  if (now == null) return null;
  const blind = zones.filter(
    ({ zone_id: id }) => now.has(id) && BLIND.has(standingOf(now.get(id) ?? null)),
  );
  if (blind.length === 0) return null;
  return (
    <p role="status" className={styles.blind} data-part="blind_zones">
      <b>{text('coordinator.now.blind')}</b> {NAMES.format(blind.map(({ name }) => name))}.{' '}
      {text('coordinator.now.blind_rest')}
    </p>
  );
}
