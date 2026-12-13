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
 */
import { formatInTimeZone } from 'date-fns-tz';
import { lazy, Suspense, useMemo, useState, type ReactNode } from 'react';
import { Link, useLocation, useNavigate } from 'react-router';

import { ZoneOptions, type AreaPlant } from '@/components/AreaFilter/AreaFilter';
import { RefreshIndicator } from '@/components/RefreshIndicator/RefreshIndicator';
import { ScreenState } from '@/pages/shared/ScreenState';
import { validTimeZone } from '@/pages/shared/timeZone';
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
import { fill, longDay } from './format';
import { FIRST_DAY, readPlace, shiftDay, writePlace, type Place } from './location';
import { observationPath } from './ObservationList';
import type { ZoneDay } from './phrases';
import { Summary, type NodeDay } from './Summary';
import styles from './metrics.module.css';

/** Las vistas mensuales llegan con su biblioteca de gráficos solo al abrir «Mes». */
const ProgramPage = lazy(async () => ({
  default: (await import('../ProgramPage')).ProgramPage,
}));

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
  const { search } = useLocation();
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
  const entries = useMemo(
    () =>
      measured.data === undefined
        ? []
        : nodesOf(measured.data, plants, hierarchy.data?.nodes ?? []),
    [measured.data, plants, hierarchy.data],
  );

  const pathOf = (next: Partial<Place>) =>
    `/metrics?${writePlace({ ...place, day, observation: null, ...next }).toString()}`;
  /** Cambiar de zona, periodo o día entra en el historial; filtrar u ordenar, no. */
  const go = (next: Partial<Place>, replace = false) => {
    void navigate(pathOf(next), { replace, preventScrollReset: replace });
  };
  const open = (observation: MeasuredObservation) => {
    const path = observationPath(observation, canClassify);
    if (path === null) return;
    // La dirección se queda con la observación: «atrás» vuelve a este mismo punto.
    void navigate(pathOf({ observation: observation.finding_state_id }), {
      replace: true,
      preventScrollReset: true,
    });
    void navigate(path);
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
          <div className={styles.segmented}>
            <button
              type="button"
              aria-label={text('scr13_day.previous_day')}
              data-part="previous_day"
              disabled={day <= FIRST_DAY}
              onClick={() => {
                go({ day: shiftDay(day, -1) });
              }}
            >
              ‹
            </button>
            <span className={styles.date} data-part="day" aria-live="polite">
              {longDay(day)}
            </span>
            <button
              type="button"
              aria-label={text('scr13_day.next_day')}
              data-part="next_day"
              disabled={day >= today}
              onClick={() => {
                go({ day: shiftDay(day, 1) });
              }}
            >
              ›
            </button>
          </div>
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
          {...(canMeasure && hierarchy.data !== undefined ? { header: controls } : {})}
        />
      </Suspense>
    );

  let body: ReactNode;
  const entry = entries
    .flatMap((each) => each.zones)
    .find(({ zone }) => zone.zone_id === place.zoneId);
  if (hierarchy.error !== null) body = <ScreenState state={failureOf(hierarchy.error)} />;
  else if (hierarchy.data !== undefined && zones.length === 0)
    body = <ScreenState state="empty" message={text('scr13_day.no_zones')} />;
  else if (measured.error !== null) body = <ScreenState state={failureOf(measured.error)} />;
  else if (measured.data === undefined) body = <ScreenState state="loading" />;
  else if (place.zoneId === null)
    body = (
      <Summary
        nodes={entries}
        today={today}
        canClassify={canClassify}
        zonePath={(zoneId) => pathOf({ zoneId })}
        onZone={(zoneId) => {
          go({ zoneId });
        }}
        onOpen={(_zoneId, observation) => {
          open(observation);
        }}
      />
    );
  else if (entry !== undefined)
    body = (
      <Day
        key={`${place.zoneId}:${day}`}
        entry={entry}
        today={today}
        place={place}
        canClassify={canClassify}
        onFilter={(filter) => {
          go({ filter }, true);
        }}
        onOrder={(order) => {
          go({ order }, true);
        }}
        onOpen={open}
      />
    );

  return (
    <main className={styles.page}>
      <h1 className={styles.hidden}>
        {fill('scr13_day.heading', { place: where, day: longDay(day) })}
      </h1>
      {controls}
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
