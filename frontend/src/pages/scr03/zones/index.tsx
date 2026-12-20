/**
 * SCR-03 `zones` · «Zonas» del coordinador SST (A-141, entrega 7): si la estoy viendo, qué mido y qué
 * falta. Abre en las zonas **en uso** y deja las demás plegadas, cada una con su porqué. «En uso» lo
 * dice el servidor (montaje y uso aprobados y equipo que envía datos), nunca el nombre de la zona; si
 * no se puede saber, se enseñan todas. Una zona aprobada de la que no llegan datos no se pliega: se
 * avisa arriba, que es cuando más importa verla.
 *
 * La zona se elige una sola vez, va en la dirección (`?z=`) y se recuerda en memoria. Sin haber
 * elegido ninguna se abre la que mejor se veía según el inicio. Aquí solo se comprueba la zona que se
 * enseña: cada consulta de la cobertura queda en la auditoría.
 */
import { formatInTimeZone } from 'date-fns-tz';
import { useState, type ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router';

import { canEnterGroup } from '@/app/navigation';
import { SCREENS } from '@/app/screens';
import coordinator from '@/pages/shared/coordinator.module.css';
import { HubLinks } from '@/pages/shared/HubLinks';
import { ScreenState } from '@/pages/shared/ScreenState';
import { scopeOf } from '@/pages/shared/sessionScope';
import { validTimeZone } from '@/pages/shared/timeZone';
import { Title } from '@/pages/shared/Title';
import { useRealZones } from '@/pages/shared/useRealZones';
import { useSolutions } from '@/pages/shared/useSolutions';
import { useZoneStanding } from '@/pages/shared/useZoneStanding';
import styles from '@/pages/shared/zone.module.css';
import { mostSeen, nextOpening, useLastSeen, useZonesNow, ZoneNow } from '@/pages/shared/ZoneNow';
import { useWaiting, type Waiting } from '@/pages/shared/useWaiting';
import {
  dayOf,
  isBlind,
  isTrial,
  mandatoryOf,
  type ZoneStanding,
} from '@/pages/shared/zoneStanding';
import { counted, fill } from '@/pages/scr13/metrics/format';
import { sessionPort } from '@/ports/shared';
import type { ZoneSolutions } from '@/pages/shared/useSolutions';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import { label } from '@/texts/labels';

/** La última zona elegida, solo para quien la eligió; nunca en el almacenamiento del navegador. */
const remembered = { owner: '', zoneId: '' };
/** Desde cuándo el silencio de un equipo se dice en el botón de su zona. */
const QUIET_MS = 3_600_000;

interface Zone {
  readonly zone_id: string;
  readonly plant_id: string;
  readonly name: string;
  readonly area_id?: string | null;
}

interface Plant {
  readonly plant_id: string;
  readonly name: string;
  readonly timezone: string;
  readonly zones: readonly Zone[];
  readonly areas?: readonly { readonly area_id: string; readonly name: string }[];
}

function waitingText(waiting: Waiting | 'unknown'): string {
  if (waiting === 'unknown') return text('scr03_zones.waiting_unknown');
  const { count, more } = waiting;
  if (more) return fill('scr03_zones.waiting_more', { count });
  return count === 0 ? text('scr03_zones.waiting_none') : counted('scr03_zones.waiting', count);
}

function WaitingLine({ zoneId }: { readonly zoneId: string }): ReactNode {
  const waiting = useWaiting(zoneId);
  if (waiting === null) return null;
  // Lo más largo que dice, y el sitio del enlace: al llegar el número no se mueven las filas.
  const said = {
    className: coordinator.reserve,
    'data-reserve': text('scr03_zones.waiting_unknown'),
  };
  const place = (
    <span className={styles.kept} aria-hidden="true" data-part="kept_link">
      {text('scr03_zones.see_waiting')} ›
    </span>
  );
  if (waiting === undefined)
    return (
      <p className={styles.big} data-part="counting">
        <span {...said}>
          <span>{text('scr03_zones.counting')}</span>
        </span>
        {place}
      </p>
    );
  return (
    <p className={styles.big} data-part="waiting">
      <span {...said}>
        <span>{waitingText(waiting)}</span>
      </span>{' '}
      {waiting === 'unknown' || waiting.count === 0 ? (
        place
      ) : (
        // «Pendientes» de esa zona: las mismas, en «Por revisar» y «Dudosas».
        <Link to={`/pending?z=${zoneId}`} data-part="see_waiting">
          {text('scr03_zones.see_waiting')} ›
        </Link>
      )}
    </p>
  );
}

/** Una pantalla de la zona, con lo que se sabe de ella; solo si la sesión puede abrirla. */
function Row({
  slot,
  to,
  title,
  hint,
  tag,
}: {
  readonly slot: string;
  readonly to: string;
  readonly title: string;
  readonly hint: string;
  readonly tag?: string | null;
}): ReactNode {
  const { principal } = useUiSession();
  const [screenId, groupId] = slot.split(':');
  const group = SCREENS.find((each) => each.screen_id === screenId)?.route_groups.find(
    (each) => each.id === groupId,
  );
  if (group === undefined || !canEnterGroup(group, new Set(principal?.effective_permissions ?? [])))
    return null;
  return (
    <li>
      <Link className={coordinator.task} to={to} data-slot={slot}>
        <span>
          <b>{title}</b>
          <small>{hint}</small>
        </span>
        {tag != null && (
          <span className={styles.tag} data-tone="warn">
            {tag}
          </span>
        )}
        <span className={coordinator.arrow} aria-hidden="true">
          ›
        </span>
      </Link>
    </li>
  );
}

/** Cuántas hay y cuántas con un control temporal, que se cuentan dentro. */
function solutionsHint(found: ZoneSolutions | undefined): string {
  if (found === undefined) return text('scr03_zones.solutions_hint');
  const { length } = found.items;
  if (length === 0) return text('scr03_zones.solutions_none');
  if (found.truncated) return fill('scr03_zones.solutions_more', { count: length });
  const controlled = found.items.filter(({ control }) => control !== null).length;
  const said = counted('scr03_zones.solutions', length);
  return controlled === 0
    ? said
    : `${said} · ${fill('scr03_zones.solutions_controlled', { count: controlled })}`;
}

/** Lo vencido manda; si no, los controles que toca revisar, y cuántos de ellos van atrasados. */
function lateTag(found: ZoneSolutions | undefined, today: string): string | null {
  const items = found?.items ?? [];
  const overdue = items.filter((item) => item.overdue).length;
  if (overdue > 0) return counted('scr03_zones.solutions_overdue', overdue);
  const due = items.flatMap(({ control }) =>
    control !== null && (control.review_late || control.review_day <= today) ? [control] : [],
  );
  if (due.length === 0) return null;
  const said = counted('scr03_zones.solutions_review', due.length);
  const late = due.filter((control) => control.review_late).length;
  return late === 0 ? said : `${said}, ${counted('scr03_zones.solutions_late', late)}`;
}

function realHint(standing: ZoneStanding | undefined): string {
  if (standing === undefined) return text('scr03_zones.real_hint');
  const { total, missing, toCheck } = mandatoryOf(standing);
  const done =
    missing === 0
      ? fill('scr03_zones.real_complete', { total })
      : counted('scr03_zones.real_missing', missing, { total });
  const said = toCheck > 0 ? `${done} · ${text('scr03_zones.real_to_check')}` : done;
  return standing.agreement_approved_at === null
    ? `${said} · ${text('scr03_zones.real_no_agreement')}`
    : said;
}

export default function Page(): ReactNode {
  const { principal } = useUiSession();
  const [params, setParams] = useSearchParams();
  const [opening] = useState(nextOpening);
  const scope = scopeOf(principal);
  const owner = `${principal?.user_id ?? 'none'}:${scope}`;
  // Las retiradas no salen: ni en uso ni entre las «sin usar».
  const hierarchy = useRealZones(
    useScreenQuery({
      key: screenKey({
        screen: 'scr03',
        operation: 'GET /hierarchy',
        scope,
        concession: principal?.concession_id ?? null,
      }),
      policy: policyFor('GET /hierarchy'),
      read: ({ signal }) => sessionPort.hierarchy.read({}, signal),
    }),
  );
  const standings = useZoneStanding();
  const settled = !standings.allowed || standings.data !== undefined || standings.error !== null;
  const byZone = new Map(standings.data?.zones.map((each) => [each.zone_id, each]));
  const plants: readonly Plant[] = hierarchy.data?.plants ?? [];
  const zones = plants.flatMap((plant) => plant.zones);
  // Solo se aparta la que se sabe que no está en uso, y no porque dejara de verse.
  const blind = zones.filter(({ zone_id: id }) => {
    const found = byZone.get(id);
    return found !== undefined && isBlind(found);
  });
  const rest = zones.filter(
    (zone) => byZone.get(zone.zone_id)?.in_use === false && !blind.includes(zone),
  );
  const inUse = zones.filter((zone) => !rest.includes(zone));
  const seeing = inUse.filter((zone) => !blind.includes(zone));
  /** Alguna tuvo el uso y se retiró: «todavía» no sería cierto. */
  const retired = standings.data?.zones.some((each) => each.usage_status === 'revoked') ?? false;
  const approved = standings.data?.zones.some((each) => each.usage_status === 'approved') ?? true;
  const known = (id: string | null) => zones.find((zone) => zone.zone_id === id);
  const chosen =
    known(params.get('z')) ?? (remembered.owner === owner ? known(remembered.zoneId) : undefined);
  const seen = useLastSeen();
  /** La de entrada, decidida una vez: comprobarla no puede hacer que se abra otra. */
  const [first, setFirst] = useState<string | null>(null);
  if (first === null && settled && zones.length > 0)
    setFirst(
      mostSeen(
        (seeing.length > 0 ? seeing : inUse.length > 0 ? inUse : zones).map((each) => each.zone_id),
        seen,
      ),
    );
  const zone = settled ? (chosen ?? known(first)) : undefined;
  const plant = plants.find((each) => each.plant_id === zone?.plant_id);
  const now = useZonesNow(zone === undefined ? [] : [zone.zone_id], opening);
  const standing = zone === undefined ? undefined : byZone.get(zone.zone_id);
  const solutions = useSolutions(zone?.zone_id);
  const plantOf = (each: Zone) => plants.find(({ plant_id: id }) => id === each.plant_id);
  /** Dónde queda: el área, o la planta si hay varias. */
  const place = (each: Zone) =>
    plantOf(each)?.areas?.find(({ area_id: id }) => id === each.area_id)?.name ??
    (plants.length > 1 ? plantOf(each)?.name : undefined);
  const why = (each: Zone) => {
    const found = byZone.get(each.zone_id);
    if (found?.not_in_use == null) return undefined;
    return label('not_in_use', found.not_in_use);
  };
  const dayIn = (each: Zone, instant: string) =>
    dayOf(instant, plantOf(each)?.timezone ?? 'UTC', standings.now);
  const when = (each: Zone | undefined, instant: string) => {
    const zoneTime = each === undefined ? undefined : plantOf(each)?.timezone;
    const timeZone = validTimeZone(zoneTime) ? zoneTime : 'UTC';
    return fill('scr03_zones.when', {
      day: dayOf(instant, timeZone, standings.now),
      time: formatInTimeZone(instant, timeZone, 'HH:mm'),
    });
  };
  /** De cuándo es lo que se ve, si no se pudo volver a leer. */
  const readWhen = when(zones[0], new Date(standings.data?.readAt ?? standings.now).toISOString());
  /**
   * Más de una hora sin datos cuando se leyó: también lo dice el botón de la que no está elegida. No
   * se mide contra la hora de ahora, que sigue corriendo con la pantalla abierta.
   */
  const quiet = (each: Zone) => {
    const heard = byZone.get(each.zone_id)?.last_heartbeat_at;
    const readAt = standings.data?.readAt;
    return heard == null || readAt === undefined || !(readAt - Date.parse(heard) > QUIET_MS)
      ? undefined
      : fill('scr03_zones.quiet', { when: when(each, heard) });
  };
  /** La que se usa: si calla, desde cuándo; si no, dónde queda. */
  const about = (each: Zone) =>
    blind.includes(each) && byZone.get(each.zone_id)?.not_in_use !== 'silent'
      ? why(each)
      : (quiet(each) ?? place(each));
  const choices = (
    list: readonly Zone[],
    label: string,
    detail: (each: Zone) => string | undefined,
  ) => (
    <div className={styles.choices} role="group" aria-label={label}>
      {list.map((each) => {
        const said = detail(each);
        return (
          <button
            key={each.zone_id}
            type="button"
            aria-pressed={each.zone_id === zone?.zone_id}
            data-zone={each.zone_id}
            onClick={() => {
              remembered.owner = owner;
              remembered.zoneId = each.zone_id;
              standings.refreshIfOld();
              setParams({ z: each.zone_id }, { replace: true });
            }}
          >
            {each.name}
            {said !== undefined && <small>{said}</small>}
          </button>
        );
      })}
    </div>
  );
  return (
    <main className={coordinator.page}>
      <header>
        <Title>{text('coordinator.menu.zones')}</Title>
        <p className={coordinator.lead}>{text('scr03_zones.lead')}</p>
      </header>
      {hierarchy.error !== null ? (
        <ScreenState
          state="error"
          onRetry={() => {
            void hierarchy.refresh();
          }}
        />
      ) : hierarchy.data === undefined || (zones.length > 0 && !settled) ? (
        <ScreenState state="loading" />
      ) : zone === undefined || plant === undefined ? (
        <ScreenState state="empty" message={text('scr03_zones.none')} />
      ) : (
        <>
          {standings.error !== null && standings.data !== undefined && (
            <p className={coordinator.note} role="status" data-part="old_reading">
              {fill('scr03_zones.old_reading', { when: readWhen })}
            </p>
          )}
          {standings.error !== null && standings.data === undefined && zones.length > 1 && (
            <p className={coordinator.note} role="status" data-part="unknown_use">
              {text('scr03_zones.unknown')}
            </p>
          )}
          {blind.length > 0 && (
            <div role="status">
              <ul className={styles.alerts} data-part="blind">
                {blind.map((each) => {
                  const found = byZone.get(each.zone_id);
                  const heard = found?.last_heartbeat_at ?? null;
                  return (
                    <li key={each.zone_id}>
                      {fill(`scr03_zones.blind.${found?.not_in_use ?? 'silent'}`, {
                        zone: each.name,
                        day: heard === null ? '' : dayIn(each, heard),
                      })}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
          {inUse.length === 0 && !approved && (
            <p className={coordinator.note} data-part="none_in_use">
              {text(retired ? 'scr03_zones.none_in_use_now' : 'scr03_zones.none_in_use')}
            </p>
          )}
          {inUse.length > 0 && choices(inUse, text('scr03_zones.choose'), about)}
          {rest.length > 0 && (
            <details
              className={styles.fold}
              data-part="rest"
              // La elegida no queda escondida, y sin ninguna en uso no hay nada más que enseñar.
              open={inUse.length === 0 || rest.includes(zone) ? true : undefined}
            >
              <summary>{counted('scr03_zones.rest', rest.length)}</summary>
              <p>{text('scr03_zones.rest_lead')}</p>
              {choices(rest, text('scr03_zones.rest_choose'), why)}
            </details>
          )}
          <section className={styles.card} aria-label={zone.name} data-part="zone_card">
            <h2>{zone.name}</h2>
            <ZoneNow
              zoneId={zone.zone_id}
              now={now}
              timeZone={plant.timezone}
              seen={[text('scr03_zones.seen'), text('scr03_zones.seen_rest')]}
            />
            <WaitingLine key={zone.zone_id} zoneId={zone.zone_id} />
          </section>
          <ul className={styles.rows} data-part="zone_rows">
            <Row
              slot="SCR-04:catalog"
              to={`/zones/${zone.zone_id}/catalog`}
              title={text('scr03_zones.measure')}
              hint={text('scr03_zones.measure_hint')}
            />
            <Row
              slot="SCR-08:solutions"
              to={`/zones/${zone.zone_id}/solutions`}
              title={text('scr03_zones.solutions')}
              hint={solutionsHint(solutions.data)}
              tag={lateTag(
                solutions.data,
                formatInTimeZone(
                  standings.now,
                  validTimeZone(plant.timezone) ? plant.timezone : 'UTC',
                  'yyyy-MM-dd',
                ),
              )}
            />
            <Row
              slot="SCR-05:gates"
              to={`/zones/${zone.zone_id}/gates`}
              title={text('scr03_zones.real')}
              hint={realHint(standing)}
              tag={standing !== undefined && isTrial(standing) ? text('scr03_zones.trial') : null}
            />
            <Row
              slot="SCR-03:coverage"
              to={`/zones/${zone.zone_id}/coverage`}
              title={text('scr03_zones.coverage')}
              hint={text('scr03_zones.coverage_hint')}
            />
          </ul>
          <HubLinks
            title={text('scr03_zones.more')}
            links={[
              {
                slot: 'SCR-13:metrics',
                to: `/metrics?z=${zone.zone_id}`,
                title_text: 'scr03_zones.day',
              },
              {
                slot: 'SCR-16:zone',
                to: `/transparency/${zone.zone_id}`,
                title_text: 'scr03_zones.transparency',
              },
            ]}
          />
          <p className={styles.aside} data-part="live_view">
            {text('scr03_zones.live')}
          </p>
        </>
      )}
    </main>
  );
}
