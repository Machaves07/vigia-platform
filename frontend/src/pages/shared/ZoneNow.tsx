/**
 * Si AngeLIA está viendo cada zona ahora (H-11, A-141): en línea y la cámara ve bien, a medias, no la
 * ve, o sin conexión. Habla de la cámara, nunca de la zona (P2), y lleva la hora en que se comprobó:
 * no se actualiza sola, porque cada consulta de la cobertura queda en la auditoría. Se pide una vez
 * por apertura, para todas las zonas a la vez; si una falla, las demás se ven igual.
 */
import { formatInTimeZone } from 'date-fns-tz';
import type { ReactNode } from 'react';

import { causeLabel, encodingFor, LONGEST_CAUSE } from '@/components/ObservabilityBadge/encoding';
import { EyeIcon } from '@/components/ObservabilityBadge/EyeIcon';
import { findingsClock, findingsPort, type Coverage } from '@/ports/scr08Findings';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useSessionMemory, useUiSession } from '@/state/session';
import { text } from '@/texts';

import { fill } from '@/pages/scr13/metrics/format';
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

const NOTHING_SEEN: ReadonlyMap<string, Coverage | null> = new Map();

/** Lo último que se supo de cada zona en esta sesión, sin volver a consultarlo. */
const useSeen = () => useSessionMemory('zones.now', NOTHING_SEEN);
export const useLastSeen = (): ZonesNow => useSeen().value;

/** `undefined` mientras se comprueba; `null` si la sesión no puede consultarla. */
export function useZonesNow(
  zoneIds: readonly string[],
  opening: number,
  enabled = true,
): ZonesNow | null | undefined {
  const { principal } = useUiSession();
  const zones = zoneIds.slice(0, MOST_ZONES);
  const seen = useSeen();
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
      const now = new Map(
        zones.map((zone, index) => {
          const result = read[index];
          return [zone, result?.status === 'fulfilled' ? result.value : null] as const;
        }),
      );
      seen.update((last) => new Map([...last, ...now]));
      return now;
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

/** De la que mejor se ve a la que menos: activa y en línea, aunque la cámara no vea, antes que caída. */
const BY_SIGHT: readonly Standing[] = [
  'seen',
  'partly',
  'unseen',
  'offline',
  'unknown',
  'inactive',
];

/** La zona que mejor se veía la última vez que se supo; sin saber, la primera. `null` sin zonas. */
export function mostSeen(zoneIds: readonly string[], now: ZonesNow): string | null {
  const rank = (id: string) =>
    BY_SIGHT.indexOf(now.has(id) ? standingOf(now.get(id) ?? null) : 'unknown');
  return zoneIds.reduce<string | null>(
    (best, id) => (best === null || rank(id) < rank(best) ? id : best),
    null,
  );
}

const longest = (texts: readonly string[]) =>
  texts.reduce((most, each) => (each.length > most.length ? each : most), '');

/**
 * Lo más largo que puede decir el estado de una zona. Se le guarda el sitio desde que se pregunta:
 * si la línea creciera al llegar, en una tableta se iría de debajo del dedo lo que se toca.
 */
const reserveOf = (seen: readonly [string, string] | undefined) =>
  longest([
    ...(['partly', 'unseen'] as const).map(
      (each) =>
        `${text(`coordinator.now.${each}`)}${text(`coordinator.now.${each}_rest`)} ${text('coordinator.now.why')} ${LONGEST_CAUSE}. ${text('coordinator.now.checked')} 00:00.`,
    ),
    (seen ?? []).join(''),
  ]);

/** Lo que el coordinador tiene que saber: se ve por el icono y el texto, no solo por el color. */
const WARNS: ReadonlySet<Standing> = new Set(['partly', 'unseen', 'offline', 'unknown']);

export function ZoneNow({
  zoneId,
  now,
  timeZone,
  seen,
}: {
  readonly zoneId: string;
  readonly now: ZonesNow | null | undefined;
  readonly timeZone: string;
  /** Otras palabras para «En línea», en negrita y el resto, donde la zona ya es el tema. */
  readonly seen?: readonly [strong: string, rest: string];
}): ReactNode {
  if (now === null) return null;
  const line = {
    className: `${styles.now ?? ''} ${styles.reserve ?? ''}`,
    'data-part': 'zone_now',
    'data-reserve': reserveOf(seen),
  };
  if (now === undefined)
    return (
      <p {...line} data-standing="checking">
        <span className={styles.standing}>{text('coordinator.now.checking')}</span>
      </p>
    );
  if (!now.has(zoneId)) return null;
  const coverage = now.get(zoneId) ?? null;
  const standing = standingOf(coverage);
  const own = standing === 'seen' ? seen : undefined;
  const cause = standing === 'partly' || standing === 'unseen' ? coverage?.causes[0] : undefined;
  const why = cause === undefined ? undefined : causeLabel(cause);
  const checked =
    coverage !== null && Number.isFinite(Date.parse(coverage.instant)) && validTimeZone(timeZone)
      ? formatInTimeZone(coverage.instant, timeZone, 'HH:mm')
      : null;
  return (
    <p {...line} data-standing={standing}>
      <span
        className={
          WARNS.has(standing) ? `${styles.standing ?? ''} ${styles.warns ?? ''}` : styles.standing
        }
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
          <b>{own?.[0] ?? text(`coordinator.now.${standing}`)}</b>
          {own?.[1] ?? text(`coordinator.now.${standing}_rest`)}
          {why !== undefined && ` ${text('coordinator.now.why')} ${why}.`}
          {checked !== null && ` ${text('coordinator.now.checked')} ${checked}.`}
        </span>
      </span>
    </p>
  );
}

const BLIND: ReadonlySet<Standing> = new Set(['unseen', 'offline', 'unknown']);
const NAMES = new Intl.ListFormat('es', { type: 'conjunction' });

/** Con cuántos nombres se calcula el sitio del aviso: más zonas sin ver a la vez sería raro. */
const MOST_NAMED = 5;

/** A qué hora se comprobó y, si no se comprobaron todas, cuántas. */
const checkedAt = (time: string, first: number | null) =>
  `${text('coordinator.now.checked')} ${time}${first === null ? '' : fill('coordinator.now.first', { count: first })}`;

/**
 * Las zonas que no se están viendo, dichas arriba: su tarjeta puede quedar lejos. Se comprueba una vez
 * por apertura y la página puede llevar horas abierta, así que siempre va la hora. La alarma, delante y
 * en presente, como en su tarjeta; que no haya ninguna, en pasado: ya puede haber dejado de ser así. El
 * sitio se guarda mientras se comprueba, para que el aviso salga en cuanto se sabe sin empujar lo de
 * debajo. Si no hay ninguna sin ver, también se dice: es lo que ocupa ese sitio.
 */
export function BlindZones({
  zones,
  now,
  timeZone,
}: {
  readonly zones: readonly { readonly zone_id: string; readonly name: string }[];
  readonly now: ZonesNow | null | undefined;
  readonly timeZone: string;
}): ReactNode {
  if (now === null || zones.length === 0) return null;
  const most = zones
    .map(({ name }) => name)
    .sort((a, b) => b.length - a.length)
    .slice(0, MOST_NAMED);
  const first = zones.length > MOST_ZONES ? MOST_ZONES : null;
  const line = {
    role: 'status',
    className: styles.reserve,
    'data-part': 'zones_watch',
    'data-reserve': longest([
      `${text('coordinator.now.blind')} ${NAMES.format(most)}. ${text('coordinator.now.blind_rest')} ${checkedAt('00:00', first)}.`,
      `${checkedAt('00:00', first)}: ${text('coordinator.now.none_blind')}`,
    ]),
  };
  if (now === undefined)
    return (
      <div {...line}>
        <p className={styles.watch}>{text('coordinator.now.checking_all')}</p>
      </div>
    );
  const read = zones.flatMap((zone) => {
    const coverage = now.get(zone.zone_id);
    return coverage === undefined ? [] : [{ ...zone, coverage, standing: standingOf(coverage) }];
  });
  const instants = read.flatMap(({ coverage }) =>
    coverage === null ? [] : [Date.parse(coverage.instant)],
  );
  // De la comprobación más vieja, si alguna fuera de otro momento.
  const oldest = Math.min(...instants.filter(Number.isFinite));
  const time = Number.isFinite(oldest) ? formatInTimeZone(oldest, timeZone, 'HH:mm') : null;
  const blind = read.filter(({ standing }) => BLIND.has(standing));
  const active = read.some(({ standing }) => standing !== 'inactive');
  return (
    <div {...line}>
      {blind.length > 0 ? (
        <p className={styles.blind} data-part="blind_zones">
          {/* Sin hora, es que no se pudo comprobar ninguna. */}
          <b>{text(time === null ? 'coordinator.now.unchecked' : 'coordinator.now.blind')}</b>{' '}
          {NAMES.format(blind.map(({ name }) => name))}. {text('coordinator.now.blind_rest')}
          {time !== null && ` ${checkedAt(time, first)}.`}
        </p>
      ) : (
        time !== null && (
          <p className={styles.watch} data-part="none_blind">
            {checkedAt(time, first)}:{' '}
            {text(active ? 'coordinator.now.none_blind' : 'coordinator.now.none_active')}
          </p>
        )
      )}
    </div>
  );
}
