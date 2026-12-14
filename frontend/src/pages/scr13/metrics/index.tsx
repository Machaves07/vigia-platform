/**
 * SCR-13 `metrics` · Métricas de un golpe de vista (A-139; BR-APP-28, UI-23): una sola pantalla que
 * va de lo general a lo específico: las zonas de cada nodo, una zona y sus observaciones.
 *
 * - La zona, el periodo y el día van en la dirección (`location.ts`): «atrás» funciona y, al volver
 *   de una observación, se vuelve al mismo punto.
 * - El servidor suma y reparte (`GET /accreditation/measured-exposure`); aquí solo se muestra.
 * - «Mes» conserva las vistas mensuales de siempre: métricas del programa, exposición confirmada con
 *   su cobertura y uso del panel. Quien solo tiene `exposure.read` entra por ahí.
 * - Sin nombres de personas ni de turnos: las franjas son horas.
 * - Es el inicio del coordinador SST (A-141): con todas las zonas a la vista, AngeLIA le dice lo que
 *   tiene pendiente de todos los días y por dónde empezar, y cada zona dice si la está viendo ahora.
 */
import { formatInTimeZone } from 'date-fns-tz';
import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link, useLocation, useNavigate } from 'react-router';

import { ZoneOptions, type AreaPlant } from '@/components/AreaFilter/AreaFilter';
import { RefreshIndicator } from '@/components/RefreshIndicator/RefreshIndicator';
import { isCoordinator } from '@/pages/shared/coordinator';
import { guideOf, startOf } from '@/pages/shared/pendingWork';
import { usePendingWork } from '@/pages/shared/usePendingWork';
import { PendingTasks, StartLink } from '@/pages/shared/PendingTasks';
import {
  observationPath,
  originPlace,
  readOrigin,
  type Origin,
  type Stop,
} from '@/pages/shared/observationOrigin';
import { ScreenState } from '@/pages/shared/ScreenState';
import { scopeOf } from '@/pages/shared/sessionScope';
import { validTimeZone } from '@/pages/shared/timeZone';
import { BlindZones, nextOpening, useZonesNow } from '@/pages/shared/ZoneNow';
import {
  measuredClock,
  measuredPort,
  readDay,
  type HierarchyNode,
  type HierarchyPlant,
  type Measured,
  type MeasuredObservation,
} from '@/ports/scr13Measured';
import { metricsFailure } from '@/ports/scr13Metrics';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUnloadWarning } from '@/state/reducers/useLeaveGuard';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import { Day } from './Day';
import { DayPicker } from './DayPicker';
import { fill, longDay } from './format';
import { readPlace, writePlace, type Place } from './location';
import type { ZoneDay } from './phrases';
import { Summary, type NodeDay } from './Summary';
import styles from './metrics.module.css';
import {
  isOpen,
  isWritten,
  useWork,
  withSettled,
  type Landed,
  type Settled,
  type Unsaved,
} from './work';

/** Las vistas mensuales llegan con su biblioteca de gráficos solo al abrir «Mes». */
const ProgramPage = lazy(async () => ({
  default: (await import('../ProgramPage')).ProgramPage,
}));

/** Los indicadores del minuto a minuto, también solo en «Mes». */
const IndicatorsView = lazy(async () => ({
  default: (await import('../process/IndicatorsView')).IndicatorsView,
}));

/** La observación llega con las fotos y la clasificación al abrir la primera. */
const Review = lazy(() => import('./review/Review'));
const Registered = lazy(() => import('./review/Registered'));

/**
 * Con más zonas, los botones no caben: van en botones solo las que tienen datos ese día, si son
 * pocas, y las demás en una lista agrupada por área.
 */
const MOST_BUTTONS = 4;

function failureOf(error: Error): 'error' | 'unavailable' | 'not_available_in_scope' {
  const failure = metricsFailure(error);
  return failure === 'not_computable' ? 'error' : failure;
}

function Segmented<T extends string>({
  label,
  options,
  value,
  onPick,
}: {
  readonly label: string;
  readonly options: readonly { readonly id: T; readonly name: string }[];
  readonly value: T;
  readonly onPick: (id: T) => void;
}): ReactNode {
  return (
    <div className={styles.segmented} role="group" aria-label={label}>
      {options.map(({ id, name }) => (
        <button
          key={id}
          type="button"
          aria-pressed={id === value}
          data-option={id}
          onClick={() => {
            onPick(id);
          }}
        >
          {name}
        </button>
      ))}
    </div>
  );
}

interface Pickable {
  readonly plants: readonly HierarchyPlant[];
  readonly zoneId: string | null;
  /** Las zonas con datos ese día; `null` si no se sabe. */
  readonly heard: ReadonlySet<string> | null;
  readonly onPick: (zoneId: string | null) => void;
}

/** «Todas las zonas» y cada una: en botones, en una lista, o las que tienen datos en botones. */
function ZonePicker({ plants, zoneId, heard, onPick }: Pickable): ReactNode {
  const zones = plants.flatMap((plant) => plant.zones);
  const many = zones.length > MOST_BUTTONS;
  // La elegida, siempre: aunque ese día no tenga datos.
  const shown = many
    ? zones.filter(
        ({ zone_id: id }) => heard?.has(id) === true || (heard !== null && id === zoneId),
      )
    : zones;
  const pick = (value: string) => {
    onPick(value === '' ? null : value);
  };
  if (shown.length === 0 || shown.length > MOST_BUTTONS)
    return (
      <select
        className={styles.picker}
        aria-label={text('scr13_day.zone')}
        value={zoneId ?? ''}
        onChange={(event) => {
          pick(event.target.value);
        }}
      >
        <option value="">{text('scr13_day.all_zones')}</option>
        <ZoneOptions plants={plants} />
      </select>
    );
  const others = fill('scr13_day.other_zones', { count: zones.length - shown.length });
  return (
    <>
      <Segmented
        label={text('scr13_day.zone')}
        options={[
          { id: '', name: text('scr13_day.all_zones') },
          ...shown.map((zone) => ({ id: zone.zone_id, name: zone.name })),
        ]}
        value={zoneId ?? ''}
        onPick={pick}
      />
      {shown.length < zones.length && (
        <select
          className={styles.picker}
          aria-label={others}
          value=""
          onChange={(event) => {
            pick(event.target.value);
          }}
        >
          <option value="">{others}</option>
          <ZoneOptions
            plants={plants.map((plant) => ({
              ...plant,
              zones: plant.zones.filter((zone) => !shown.includes(zone)),
            }))}
          />
        </select>
      )}
    </>
  );
}

/** Planta › Área › Todas las zonas › Zona. */
function Trail({
  plants,
  zoneId,
  overview,
}: {
  readonly plants: readonly AreaPlant[];
  readonly zoneId: string | null;
  readonly overview: string;
}): ReactNode {
  const plant =
    plants.find((each) => each.zones.some((zone) => zone.zone_id === zoneId)) ??
    (plants.length === 1 ? plants[0] : undefined);
  const zone = plant?.zones.find((each) => each.zone_id === zoneId);
  const area = plant?.areas?.find((each) => each.area_id === zone?.area_id);
  return (
    <nav className={styles.trail} aria-label={text('scr13_day.trail')}>
      <ol>
        {plant !== undefined && <li>{plant.name}</li>}
        {area !== undefined && <li>{area.name}</li>}
        <li>
          {zoneId === null ? (
            <b aria-current="page">{text('scr13_day.all_zones')}</b>
          ) : (
            <Link to={overview}>{text('scr13_day.all_zones')}</Link>
          )}
        </li>
        {zoneId !== null && (
          <li>
            <b aria-current="page">{zone?.name ?? text('scr13_day.zone')}</b>
          </li>
        )}
      </ol>
    </nav>
  );
}

/** Las zonas de la respuesta con su nombre, agrupadas por nodo. */
function nodesOf(
  data: Measured,
  plants: readonly HierarchyPlant[],
  nodes: readonly HierarchyNode[],
): readonly NodeDay[] {
  const names = new Map(
    plants.flatMap((plant) => plant.zones.map((zone) => [zone.zone_id, zone.name] as const)),
  );
  const entries = new Map<string, ZoneDay>();
  for (const zone of data.zones) {
    const day = zone.days[0];
    if (day !== undefined)
      entries.set(zone.zone_id, {
        zone,
        day,
        name: names.get(zone.zone_id) ?? text('scr13_day.zone'),
      });
  }
  const loose = data.nodes.filter((node) => node.node_id === null).length;
  return data.nodes.map((node) => {
    const plant = plants.find((each) =>
      each.zones.some((zone) => zone.zone_id === node.zone_ids[0]),
    );
    return {
      node,
      name: nodes.find((each) => each.node_id === node.node_id)?.code ?? null,
      plant: node.node_id === null && loose > 1 ? (plant?.name ?? null) : null,
      zones: node.zone_ids.flatMap((id) => entries.get(id) ?? []),
    };
  });
}

function Metrics(): ReactNode {
  const { principal } = useUiSession();
  const organizationId = principal?.organization.organization_id ?? '';
  const concession = principal?.concession_id ?? null;
  const permissions = principal?.effective_permissions ?? [];
  const canMeasure = permissions.includes('metrics.read');
  const canClassify = permissions.includes('findings.classify');
  const location = useLocation();
  const { search } = location;
  const origin = readOrigin(location.state);
  const navigate = useNavigate();
  const read = readPlace(new URLSearchParams(search));
  const place: Place = canMeasure ? read : { ...read, view: 'month' };

  const hierarchy = useScreenQuery({
    key: screenKey({
      screen: 'scr13',
      operation: 'GET /hierarchy',
      scope: organizationId,
      concession,
    }),
    policy: policyFor('GET /hierarchy'),
    read: ({ signal }) => measuredPort.hierarchy.read({}, signal),
  });
  const plants = useMemo(() => hierarchy.data?.plants ?? [], [hierarchy.data]);
  const zones = plants.flatMap((plant) => plant.zones);
  const declared =
    plants.find((plant) => plant.zones.some((zone) => zone.zone_id === place.zoneId)) ??
    plants.find((plant) => plant.zones.length > 0);
  const timeZone = validTimeZone(declared?.timezone) ? declared.timezone : 'UTC';
  const today = formatInTimeZone(measuredClock().now(), timeZone, 'yyyy-MM-dd');
  const day = place.day === null || place.day > today ? today : place.day;

  const request = (zoneId: string | null, enabled: boolean) => ({
    key: screenKey({
      screen: 'scr13' as const,
      operation: 'GET /accreditation/measured-exposure',
      scope: organizationId,
      concession,
      params: { day, zone_id: zoneId },
    }),
    policy: policyFor('GET /accreditation/measured-exposure'),
    enabled: enabled && place.view === 'day',
    read: ({ signal }: { readonly signal: AbortSignal }) => readDay(day, zoneId, signal),
  });
  const measured = useScreenQuery(request(place.zoneId, zones.length > 0));
  // Con muchas zonas, la lectura del Resumen (la misma de su caché) dice cuáles tienen datos.
  const overview = useScreenQuery(request(null, zones.length > MOST_BUTTONS));
  const heard = useMemo(
    () =>
      overview.data === undefined
        ? null
        : new Set(
            overview.data.zones
              .filter((zone) => zone.totals.minutes_received > 0)
              .map((zone) => zone.zone_id),
          ),
    [overview.data],
  );
  // Mientras carga otro día se conservan las del último: los botones no parpadean.
  const [lastHeard, setLastHeard] = useState(heard);
  if (heard !== null && heard !== lastHeard) setLastHeard(heard);
  // El inicio del coordinador SST (A-141): lo que le toca, de todos los días, y si cada zona se ve.
  const coordinator = isCoordinator(principal);
  const pending = usePendingWork(coordinator);
  const canFollow = coordinator && permissions.includes('findings.read');
  const start =
    pending.work === undefined || hierarchy.data === undefined
      ? null
      : startOf(
          pending.work,
          new Set(permissions),
          (id) => plants.find((plant) => plant.plant_id === id)?.timezone ?? 'UTC',
        );
  const [opening, setOpening] = useState(nextOpening);
  const atHome = coordinator && place.view === 'day' && place.zoneId === null;
  const now = useZonesNow(
    zones.map((zone) => zone.zone_id),
    opening,
    atHome,
  );
  const entries = useMemo(
    () =>
      measured.data === undefined
        ? []
        : nodesOf(measured.data, plants, hierarchy.data?.nodes ?? []),
    [measured.data, plants, hierarchy.data],
  );

  /** La última observación que se abrió: al volver, la lista la enseña. */
  const [seen, setSeen] = useState<string | null>(null);
  const [adjusting, setAdjusting] = useState(false);
  const work = useWork();
  const { landed } = work;
  // Moverse por la aplicación no pierde lo escrito; recargar o cerrar la pestaña, sí.
  useUnloadWarning([...work.unsaved.values()].some(isWritten));
  // Al salir se calla; lo que se sepa con la persona fuera la espera aquí.
  const hush = useRef(work.tell);
  useEffect(() => {
    const { current } = hush;
    return () => {
      current(null);
    };
  }, []);
  const [settled, setSettled] = useState<Settled>({ data: undefined, states: new Map() });

  const pathOf = (next: Partial<Place>) =>
    `/metrics?${writePlace({ ...place, day, observation: null, review: null, ...next }).toString()}`;
  /** Cambiar de zona, periodo o día entra en el historial; filtrar u ordenar, no. */
  const go = (next: Partial<Place>, replace = false) => {
    void navigate(pathOf(next), { replace, preventScrollReset: replace });
    setSeen(null);
    work.tell(null);
  };
  const pathTo = (zoneId: string, observation: MeasuredObservation) =>
    observation.finding_state_id === null
      ? null
      : pathOf({ zoneId, review: observation.finding_state_id });
  const open = (zoneId: string, observation: MeasuredObservation) => {
    const id = observation.finding_state_id;
    if (id === null) return;
    // La dirección se queda con la observación: «atrás» vuelve a este mismo punto.
    void navigate(pathOf({ observation: id }), { replace: true, preventScrollReset: true });
    void navigate(pathOf({ zoneId, review: id }));
    setSeen(id);
    work.tell(null);
    setAdjusting(false);
  };
  /** Pasar de una a otra no entra en el historial: «atrás» vuelve al día desde cualquiera. */
  const review = (id: string, adjust = false, at: Partial<Pick<Place, 'zoneId' | 'day'>> = {}) => {
    const { zoneId = place.zoneId, day: its = day } = at;
    void navigate(pathOf({ review: id, zoneId, day: its }), {
      // A la de otro sitio se va: «atrás» vuelve a donde se estaba.
      replace: zoneId === place.zoneId && its === day,
      ...(origin === null ? {} : { state: { origin } }),
    });
    setSeen(id);
    setAdjusting(adjust);
  };
  /** La siguiente de la cola de quien la abrió, que puede ser de otra zona u otro día. */
  const follow = (stop: Stop, from: Origin) => {
    void navigate(observationPath(stop), { replace: true, state: { origin: from } });
    setSeen(stop.id);
    setAdjusting(false);
  };
  const close = (id: string) => {
    const back = origin === null ? null : originPlace(origin);
    void navigate(back === null ? pathOf({ observation: id }) : back.to, {
      replace: true,
      ...(back?.state == null ? {} : { state: back.state }),
    });
    setSeen(id);
  };

  const zoneName = zones.find((zone) => zone.zone_id === place.zoneId)?.name;
  const where =
    place.zoneId === null ? text('scr13_day.all_zones') : (zoneName ?? text('scr13_day.zone'));
  const controls = (
    <>
      <Trail plants={plants} zoneId={place.zoneId} overview={pathOf({ zoneId: null })} />
      <div className={styles.controls}>
        {place.view === 'day' && zones.length > 1 && (
          <ZonePicker
            plants={plants}
            zoneId={place.zoneId}
            heard={heard ?? (overview.error === null ? lastHeard : null)}
            onPick={(zoneId) => {
              go({ zoneId });
            }}
          />
        )}
        {canMeasure && (
          <Segmented
            label={text('scr13_day.period')}
            options={[
              { id: 'day', name: text('scr13_day.view_day') },
              { id: 'month', name: text('scr13_day.view_month') },
            ]}
            value={place.view}
            onPick={(view) => {
              go({ view });
            }}
          />
        )}
        {place.view === 'day' && (
          <DayPicker
            day={day}
            today={today}
            jumps={coordinator}
            onPick={(next) => {
              go({ day: next });
            }}
          />
        )}
      </div>
    </>
  );

  if (place.view === 'month')
    return (
      <Suspense fallback={<ScreenState state="loading" />}>
        <ProgramPage
          key={place.zoneId ?? ''}
          {...(place.zoneId === null ? {} : { initialZone: place.zoneId })}
          {...(canMeasure && hierarchy.data !== undefined
            ? {
                header: controls,
                footer: (
                  <Suspense fallback={<ScreenState state="loading" />}>
                    <IndicatorsView
                      plants={plants}
                      organizationId={organizationId}
                      concession={concession}
                      permissions={permissions}
                      organizationTarget={hierarchy.data.organization.organization_id}
                      organizationName={hierarchy.data.organization.name}
                      initialZone={place.zoneId}
                    />
                  </Suspense>
                ),
              }
            : {})}
        />
      </Suspense>
    );

  let body: ReactNode;
  const inZone = (groups: readonly NodeDay[]) =>
    groups.flatMap((each) => each.zones).find(({ zone }) => zone.zone_id === place.zoneId);
  const served = inZone(entries);
  // Desde el Resumen ya se tiene el día de la zona: vale mientras llega el suyo, o si no llega.
  const known =
    served ??
    (overview.data === undefined ? undefined : inZone(nodesOf(overview.data, plants, [])));
  const entry =
    known === undefined || settled.data !== measured.data ? known : withSettled(known, settled);
  const reviewed = place.review === null ? undefined : entry;
  const scope = scopeOf(principal);
  const others = [...work.unsaved.values()].filter(({ id }) => id !== place.review);
  const sendingOf = ({ id, entry: what }: Unsaved) => work.sendingOf(id, what);
  // Lo que va de camino, o en duda, no está «sin registrar».
  const left = others.findLast((each) => isWritten(each) && !isOpen(sendingOf(each)));
  const doubtful = others.findLast((each) =>
    ['checking', 'unsure'].includes(sendingOf(each)?.step ?? ''),
  );
  const pathBack = ({ id, zoneId, day: its }: Unsaved) => pathOf({ zoneId, day: its, review: id });
  // Terminado el día de la zona, las que quedan en los demás. Registrar ya volvió a contarlas; si el
  // recuento aún trae la recién registrada, no se ofrece volver a ella.
  const elsewhereLeft = ({ kind, id, left: remaining }: Landed) => {
    const [first, count, step] =
      kind === 'answer'
        ? [pending.work?.first_to_review, pending.work?.to_review, 'review']
        : [pending.work?.first_without_action, pending.work?.without_action, 'action'];
    return remaining > 0 ||
      (kind !== 'answer' && kind !== 'action') ||
      start?.id !== step ||
      first == null ||
      first.finding_state_id === id
      ? null
      : { count: count ?? 0, to: start.to };
  };
  // Pegadas arriba: al volver, el día baja solo hasta la observación.
  const notes = (landed !== null || left !== undefined || doubtful !== undefined) && (
    <div className={styles.notices}>
      {landed !== null && (
        <Suspense fallback={null}>
          <Registered
            key={`${landed.id}:${landed.kind}:${String(landed.left)}`}
            landed={landed}
            timeZone={timeZone}
            elsewhere={landed.zoneId !== place.zoneId || landed.day !== day}
            scope={scope}
            concession={concession}
            others={elsewhereLeft(landed)}
            onOpen={() => {
              work.tell(null);
              review(landed.id, landed.kind === 'answer', landed);
            }}
          />
        </Suspense>
      )}
      {doubtful !== undefined && (
        <p role="status" className={styles.unsaved} data-part="doubtful">
          {fill('scr13_review.doubtful', { time: doubtful.time })}{' '}
          {sendingOf(doubtful)?.step === 'checking' ? (
            text('scr13_review.doubtful.checking')
          ) : (
            <Link to={pathBack(doubtful)} replace={place.review !== null}>
              {text('scr13_review.doubtful.check')}
            </Link>
          )}
        </p>
      )}
      {left !== undefined && (
        <p role="status" className={styles.unsaved} data-part="unsaved">
          {fill('scr13_review.unsaved', { time: left.time })}{' '}
          <Link to={pathBack(left)} replace={place.review !== null}>
            {text('scr13_review.unsaved.open')}
          </Link>
        </p>
      )}
    </div>
  );
  if (place.review !== null && reviewed !== undefined) {
    const id = place.review;
    const stops = origin?.queue?.stops;
    const move = (next: string, done: boolean) => {
      const stop = stops?.find((each) => each.id === next);
      if (origin?.queue === undefined || stop === undefined) review(next);
      else
        follow(stop, {
          ...origin,
          // La registrada ya no espera nada: sale de la cola.
          queue: {
            ...origin.queue,
            stops: done ? origin.queue.stops.filter((each) => each.id !== id) : origin.queue.stops,
          },
        });
    };
    return (
      <main className={styles.page}>
        <h1 className={styles.hidden}>
          {fill('scr13_day.heading', { place: where, day: longDay(day) })}
        </h1>
        {notes}
        <Suspense fallback={<ScreenState state="loading" />}>
          <Review
            key={id}
            entry={reviewed}
            id={id}
            scope={scope}
            concession={concession}
            permissions={permissions}
            code={zones.find((zone) => zone.zone_id === place.zoneId)?.code ?? null}
            back={origin === null ? reviewed.name : text(originPlace(origin).title_text)}
            queue={
              origin?.queue === undefined || stops === undefined
                ? null
                : { kind: origin.queue.kind, ids: stops.map((stop) => stop.id) }
            }
            adjusting={adjusting}
            onMove={(next) => {
              work.tell(null);
              move(next, false);
            }}
            onClose={() => {
              work.tell(null);
              close(id);
            }}
            onLanded={(written, next) => {
              work.tell(written);
              setSettled((last) => ({
                data: measured.data,
                states: new Map(last.data === measured.data ? last.states : []).set(id, written),
              }));
              if (next === null) close(id);
              else if (next !== undefined) move(next, true);
            }}
            onStale={() => {
              // Lo que cambió es lo que se acaba de registrar: el día ya se está pidiendo.
              if (settled.data === measured.data && settled.states.has(id)) return;
              void measured.refresh();
            }}
          />
        </Suspense>
        {measured.data !== undefined && (
          <footer className={styles.foot}>
            <p data-part="usage_notice">{measured.data.usage_notice_es}</p>
          </footer>
        )}
      </main>
    );
  }
  // El día que ya se tenía sigue valiendo si no se puede actualizar; se dice.
  const usable = measured.data !== undefined || (measured.error !== null && entry !== undefined);
  const outdated = usable && (measured.error !== null || hierarchy.error !== null);
  if (hierarchy.error !== null && hierarchy.data === undefined)
    body = <ScreenState state={failureOf(hierarchy.error)} />;
  else if (hierarchy.data !== undefined && zones.length === 0)
    body = <ScreenState state="empty" message={text('scr13_day.no_zones')} />;
  else if (!usable)
    body =
      measured.error === null ? (
        <ScreenState state="loading" />
      ) : (
        <ScreenState state={failureOf(measured.error)} />
      );
  else if (place.zoneId === null)
    body = (
      <Summary
        nodes={entries}
        today={today}
        canClassify={canClassify}
        zonePath={(zoneId) => pathOf({ zoneId })}
        pathTo={pathTo}
        home={
          !canFollow
            ? null
            : {
                guide:
                  pending.work !== undefined
                    ? guideOf(pending.work)
                    : text(
                        pending.error === null
                          ? 'coordinator.guide.counting'
                          : 'coordinator.guide.unknown',
                      ),
                start: start === null ? null : <StartLink start={start} />,
                tasks: <PendingTasks pending={pending} />,
              }
        }
        now={coordinator ? now : null}
        onZone={(zoneId) => {
          go({ zoneId });
        }}
        onOpen={open}
      />
    );
  else if (entry !== undefined)
    body = (
      <Day
        key={`${place.zoneId}:${day}`}
        entry={entry}
        today={today}
        place={{ ...place, observation: seen ?? place.observation }}
        canClassify={canClassify}
        session={{ organizationId, concession, permissions }}
        onFilter={(filter) => {
          go({ filter }, true);
        }}
        onOrder={(order) => {
          go({ order }, true);
        }}
        pathTo={(observation) => pathTo(entry.zone.zone_id, observation)}
        onOpen={(observation) => {
          open(entry.zone.zone_id, observation);
        }}
      />
    );

  return (
    <main className={styles.page}>
      <h1 className={styles.hidden}>
        {fill('scr13_day.heading', { place: where, day: longDay(day) })}
      </h1>
      {controls}
      {notes}
      {atHome && <BlindZones zones={zones} now={now} />}
      {outdated && (
        <p role="status" className={styles.unsaved} data-part="outdated">
          {text('scr13_day.outdated')}
        </p>
      )}
      {body}
      {measured.data !== undefined && (
        <footer className={styles.foot}>
          <p data-part="usage_notice">{measured.data.usage_notice_es}</p>
          <RefreshIndicator
            clock={measuredClock()}
            fetchedAt={measured.fetchedAt}
            isFetching={measured.isFetching}
            refreshPolicy="on_demand"
            onRefresh={() => {
              void measured.refresh();
              if (atHome) setOpening(nextOpening());
              if (coordinator) void pending.refresh();
            }}
          />
        </footer>
      )}
    </main>
  );
}

export default function Page(): ReactNode {
  const { principal } = useUiSession();
  return (
    <Metrics
      key={`${principal?.organization.organization_id ?? ''}:${principal?.concession_id ?? ''}`}
    />
  );
}
