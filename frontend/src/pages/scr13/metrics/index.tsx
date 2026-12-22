/**
 * SCR-13 `metrics` · Métricas de un golpe de vista (A-139; BR-APP-28, UI-23): una sola pantalla que
 * va de lo general a lo específico: las zonas de cada nodo, una zona y sus observaciones.
 *
 * - La zona, el periodo y el día van en la dirección (`location.ts`): «atrás» funciona y, al volver
 *   de una observación, se vuelve al mismo punto.
 * - El servidor suma y reparte (`GET /accreditation/measured-exposure`); aquí solo se muestra.
 * - «Semana» y «Mes» (entrega 3) leen el resumen por día y por franja (`Period.tsx`). «Mes» conserva
 *   debajo las vistas mensuales de siempre: métricas del programa, exposición confirmada con su
 *   cobertura y uso del panel. Quien solo tiene `exposure.read` entra por ahí.
 * - Sin nombres de personas ni de turnos: las franjas son horas.
 * - Es el inicio del coordinador SST (A-141): con todas las zonas a la vista, AngeLIA le dice lo que
 *   tiene pendiente de todos los días y por dónde empezar, y cada zona dice si la está viendo ahora.
 */
import { formatInTimeZone } from 'date-fns-tz';
import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Link, useLocation, useNavigate } from 'react-router';

import { guardChunkLoad } from '@/app/chunkLoadGuard';
import { ZoneOptions, type AreaPlant } from '@/components/AreaFilter/AreaFilter';
import { RefreshIndicator } from '@/components/RefreshIndicator/RefreshIndicator';
import { isCoordinator } from '@/pages/shared/coordinator';
import { guideOf, startOf } from '@/pages/shared/pendingWork';
import { usePendingWork } from '@/pages/shared/usePendingWork';
import { PendingTasks, StartLink } from '@/pages/shared/PendingTasks';
import {
  asksToAdjust,
  observationPath,
  originName,
  readOrigin,
  returnTo,
  type Origin,
  type Stop,
} from '@/pages/shared/observationOrigin';
import { ScreenState } from '@/pages/shared/ScreenState';
import { allowedOn, TrialNote, trialOfAll } from '@/pages/shared/Trial';
import { useRealZones } from '@/pages/shared/useRealZones';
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
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import { Day } from './Day';
import { DayPicker } from './DayPicker';
import { fill, longDay } from './format';
import { readPlace, writePlace, type Place } from './location';
import { Notices } from './Notices';
import { PeriodView } from './Period';
import { PeriodPicker } from './PeriodPicker';
import { periodName, periodOf } from './periods';
import type { ZoneDay } from './phrases';
import { Summary, type NodeDay } from './Summary';
import styles from './metrics.module.css';
import { useWork, withSettled, type Landed, type Settled, type Unsaved } from './work';

/** Las vistas mensuales llegan con su biblioteca de gráficos solo al abrir «Mes». */
const ProgramPage = lazy(() =>
  guardChunkLoad(async () => ({
    default: (await import('../ProgramPage')).ProgramPage,
  })),
);

/** La observación llega con las fotos y la clasificación al abrir la primera. */
const Review = lazy(() => guardChunkLoad(() => import('./review/Review')));
const Doubtful = lazy(() => guardChunkLoad(() => import('./review/Doubtful')));

/**
 * Con más zonas, los botones no caben: van en botones solo las que tienen datos ese día, si son
 * pocas, y las demás en una lista agrupada por área.
 */
const MOST_BUTTONS = 4;

/** De dónde viene una dudosa que se abre sin decirlo: de su lista, y a ella se vuelve. */
const DOUBTFUL_ORIGIN: Origin = { from: 'pending', view: 't=doubtful' };

/** Las listas que, al volver, dicen lo último que quedó registrado; en las demás se calla al salir. */
const TELLS: ReadonlySet<Origin['from']> = new Set(['pending', 'notices', 'search', 'loops']);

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

/**
 * Las zonas de la respuesta con su nombre, agrupadas por nodo. Las retiradas no salen, ni el nodo que
 * solo tenía retiradas.
 */
function nodesOf(
  data: Measured,
  plants: readonly HierarchyPlant[],
  nodes: readonly HierarchyNode[],
  retired: ReadonlySet<string>,
): readonly NodeDay[] {
  const names = new Map(
    plants.flatMap((plant) => plant.zones.map((zone) => [zone.zone_id, zone.name] as const)),
  );
  const entries = new Map<string, ZoneDay>();
  for (const zone of data.zones) {
    const day = zone.days[0];
    if (day !== undefined && !retired.has(zone.zone_id))
      entries.set(zone.zone_id, {
        zone,
        day,
        name: names.get(zone.zone_id) ?? text('scr13_day.zone'),
      });
  }
  const shown = data.nodes.filter(
    (node) => node.zone_ids.length === 0 || node.zone_ids.some((id) => !retired.has(id)),
  );
  const loose = shown.filter((node) => node.node_id === null).length;
  return shown.map((node) => {
    // La planta de cualquiera de sus zonas a la vista: la primera puede ser una retirada.
    const plant = plants.find((each) =>
      each.zones.some((zone) => node.zone_ids.includes(zone.zone_id)),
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
  const navigate = useNavigate();
  const read = readPlace(new URLSearchParams(search));
  const place: Place = canMeasure ? read : { ...read, view: 'month' };
  // Una dudosa no está en el día medido (7E): ni se pide, ni se vuelve a él.
  const doubtful = place.view === 'day' && place.review !== null && place.doubtful === true;
  const origin = readOrigin(location.state) ?? (doubtful ? DOUBTFUL_ORIGIN : null);

  // Solo las zonas reales: las retiradas ni se ofrecen ni salen en el resumen de todas. La que pide
  // la dirección (un enlace a una observación) se enseña aunque esté retirada, con su nombre.
  const hierarchy = useRealZones(
    useScreenQuery({
      key: screenKey({
        screen: 'scr13',
        operation: 'GET /hierarchy',
        scope: organizationId,
        concession,
      }),
      policy: policyFor('GET /hierarchy'),
      read: ({ signal }) => measuredPort.hierarchy.read({}, signal),
    }),
    { keep: place.zoneId },
  );
  const { retired } = hierarchy;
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
    enabled: enabled && place.view === 'day' && !doubtful,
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
        : nodesOf(measured.data, plants, hierarchy.data?.nodes ?? [], retired),
    [measured.data, plants, hierarchy.data, retired],
  );

  /** La última observación que se abrió: al volver, la lista la enseña. */
  const [seen, setSeen] = useState<string | null>(null);
  // «Corregir» desde «Pendientes» la abre ya para cambiar la respuesta.
  const [adjusting, setAdjusting] = useState(() => asksToAdjust(location.state));
  const work = useWork();
  // Al salir se calla; lo que se sepa con la persona fuera la espera aquí. Salvo al terminar una cola:
  // «Pendientes» es la que dice lo último que quedó registrado.
  const hush = useRef(work.tell);
  const telling = useRef(false);
  useEffect(() => {
    const { current } = hush;
    return () => {
      if (!telling.current) current(null);
    };
  }, []);
  const [settled, setSettled] = useState<Settled>({ data: undefined, states: new Map() });

  const pathOf = (next: Partial<Place>) =>
    `/metrics?${writePlace({ ...place, day, observation: null, review: null, doubtful: false, ...next }).toString()}`;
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
  const review = (
    id: string,
    adjust = false,
    at: Partial<Pick<Place, 'zoneId' | 'day' | 'doubtful'>> = {},
  ) => {
    const { zoneId = place.zoneId, day: its = day, doubtful: alone = false } = at;
    void navigate(pathOf({ review: id, zoneId, day: its, doubtful: alone }), {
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
    if (origin === null) void navigate(pathOf({ observation: id }), { replace: true });
    else {
      const { to, state } = returnTo(origin, id);
      void navigate(to, { replace: true, state });
    }
    setSeen(id);
  };

  const zoneName = zones.find((zone) => zone.zone_id === place.zoneId)?.name;
  const period = place.view === 'day' || !canMeasure ? null : periodOf(place.view, day);
  const periodView =
    period === null || hierarchy.data === undefined || zones.length === 0 ? null : (
      <PeriodView
        key={`${place.zoneId ?? ''}:${period.from}`}
        period={period}
        zoneId={place.zoneId}
        names={new Map(zones.map((zone) => [zone.zone_id, zone.name]))}
        retired={retired}
        today={today}
        organizationId={organizationId}
        concession={concession}
        dayPath={(zoneId, its) => pathOf({ view: 'day', zoneId, day: its })}
        zonePath={(zoneId) => pathOf({ zoneId })}
      />
    );
  const where =
    place.zoneId === null ? text('scr13_day.all_zones') : (zoneName ?? text('scr13_day.zone'));
  const controls = (
    <>
      <Trail plants={plants} zoneId={place.zoneId} overview={pathOf({ zoneId: null })} />
      <div className={styles.controls}>
        {/* En Mes, la zona se elige desde sus tarjetas: debajo siguen las vistas mensuales con su formulario. */}
        {zones.length > 1 && place.view !== 'month' && (
          <ZonePicker
            plants={plants}
            zoneId={place.zoneId}
            heard={
              place.view !== 'day' ? null : (heard ?? (overview.error === null ? lastHeard : null))
            }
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
              { id: 'week', name: text('scr13_period.view_week') },
              { id: 'month', name: text('scr13_day.view_month') },
            ]}
            value={place.view}
            onPick={(view) => {
              go({ view });
            }}
          />
        )}
        {period !== null && (
          <PeriodPicker
            period={period}
            today={today}
            onPick={(next) => {
              go({ day: next });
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
                header: (
                  <>
                    {controls}
                    {periodView}
                  </>
                ),
              }
            : {})}
        />
      </Suspense>
    );

  if (place.view === 'week')
    return (
      <main className={styles.page}>
        <h1 className={styles.hidden}>
          {fill('scr13_day.heading', {
            place: where,
            day: period === null ? longDay(day) : periodName(period),
          })}
        </h1>
        {controls}
        {hierarchy.error !== null && hierarchy.data === undefined ? (
          <ScreenState state={failureOf(hierarchy.error)} />
        ) : hierarchy.data !== undefined && zones.length === 0 ? (
          <ScreenState state="empty" message={text('scr13_day.no_zones')} />
        ) : (
          (periodView ?? <ScreenState state="loading" />)
        )}
      </main>
    );

  let body: ReactNode;
  const inZone = (groups: readonly NodeDay[]) =>
    groups.flatMap((each) => each.zones).find(({ zone }) => zone.zone_id === place.zoneId);
  const served = inZone(entries);
  // Desde el Resumen ya se tiene el día de la zona: vale mientras llega el suyo, o si no llega.
  const known =
    served ??
    (overview.data === undefined ? undefined : inZone(nodesOf(overview.data, plants, [], retired)));
  const entry =
    known === undefined || settled.data !== measured.data ? known : withSettled(known, settled);
  const reviewed = place.review === null ? undefined : entry;
  const scope = scopeOf(principal);
  const pathBack = ({ id, zoneId, day: its, doubtful: alone }: Unsaved) =>
    pathOf({ zoneId, day: its, review: id, doubtful: alone === true });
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
  const notes = (
    <Notices
      work={work}
      current={place.review}
      pathBack={pathBack}
      replace={place.review !== null}
      elsewhere={(last) =>
        last.doubtful === true || last.zoneId !== place.zoneId || last.day !== day
      }
      timeZoneOf={() => timeZone}
      scope={scope}
      concession={concession}
      others={elsewhereLeft}
      onOpen={(last) => {
        work.tell(null);
        review(last.id, last.kind === 'answer', last);
      }}
    />
  );
  if (doubtful && origin !== null) {
    const id = place.review;
    return (
      <main className={styles.page}>
        <h1 className={styles.hidden}>
          {fill('scr13_day.heading', { place: where, day: longDay(day) })}
        </h1>
        {notes}
        {hierarchy.data === undefined ? (
          <ScreenState state={hierarchy.error === null ? 'loading' : failureOf(hierarchy.error)} />
        ) : (
          <Suspense fallback={<ScreenState state="loading" />}>
            <Doubtful
              id={id}
              place={{
                name: where,
                zone: {
                  zone_id: place.zoneId ?? '',
                  timezone: timeZone,
                  standard_es: null,
                  single_occupancy: false,
                },
                day: { day },
              }}
              origin={origin}
              scope={scope}
              concession={concession}
              permissions={permissions}
              code={zones.find((zone) => zone.zone_id === place.zoneId)?.code ?? null}
              back={text(originName(origin))}
              adjusting={adjusting}
              timeZoneOf={(plantId) =>
                plants.find((plant) => plant.plant_id === plantId)?.timezone ?? 'UTC'
              }
              onFollow={follow}
              onMisplaced={(stop) => {
                void navigate(observationPath(stop), { replace: true, state: { origin } });
              }}
              onClose={() => {
                work.tell(null);
                close(id);
              }}
              onLanded={(written, more) => {
                work.tell(written);
                if (more) return;
                telling.current = TELLS.has(origin.from);
                close(id);
              }}
            />
          </Suspense>
        )}
      </main>
    );
  }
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
            measured={reviewed}
            id={id}
            scope={scope}
            concession={concession}
            permissions={permissions}
            code={zones.find((zone) => zone.zone_id === place.zoneId)?.code ?? null}
            back={origin === null ? reviewed.name : text(originName(origin))}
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
              if (next === null) {
                telling.current = origin !== null && TELLS.has(origin.from);
                close(id);
              } else if (next !== undefined) move(next, true);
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
  // El día es del ensayo en todo lo que se ve: se dice arriba y no se pide revisar nada (A-152). Si
  // solo lo es en algunas zonas, cada una lleva su marca.
  const seenZones =
    place.zoneId === null
      ? entries.flatMap(({ zones: own }) => own.map(({ zone }) => zone))
      : entry === undefined
        ? []
        : [entry.zone];
  const trialDay = trialOfAll(seenZones, day);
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
        canClassify={canClassify && trialDay === null}
        zonePath={(zoneId) => pathOf({ zoneId })}
        pathTo={pathTo}
        home={
          !canFollow
            ? null
            : {
                guide:
                  pending.work !== undefined
                    ? guideOf(
                        pending.work,
                        formatInTimeZone(
                          pending.fetchedAt ?? measuredClock().now(),
                          timeZone,
                          'HH:mm',
                        ),
                      )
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
        canClassify={canClassify && trialDay === null}
        session={{
          organizationId,
          concession,
          permissions: allowedOn(permissions, trialDay !== null),
        }}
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
      {atHome && <BlindZones zones={zones} now={now} timeZone={timeZone} />}
      {outdated && (
        <p role="status" className={styles.unsaved} data-part="outdated">
          {text('scr13_day.outdated')}
        </p>
      )}
      {trialDay !== null && <TrialNote since={trialDay} />}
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
