/**
 * Bandeja de proyección: cursor opaco, filtros en bloque y refresco de la instantánea. Una sola
 * actualización, en la cabecera (VIG-365, S3-08): «Actualizar» repite todas las lecturas de la
 * página (la bandeja, sus compuertas y los vencidos).
 *
 * «Lazos de cierre» (VIG-365, S3-05) es esta misma bandeja con los estados de lazo vivo: abierto,
 * con acción, vencido o sin alternativa segura (`LOOP_STATES`), y el filtro de estado limitado a
 * ellos. No es una regla propia: son los estados del servidor con un registro del lazo pendiente.
 *
 * Filtro por área (TASK-622): el área se traduce a las zonas actuales del área (`AreaFilter`) y se
 * envía como `zone_id`; la URL lo conserva (`?area=`). Una zona elegida prevalece sobre el área. El
 * selector de zona agrupa las zonas por su área.
 *
 * `?state=` (A-141), repetible, abre la bandeja con solo esos estados: es la salida de los recuentos
 * del coordinador, y la pantalla dice cuáles son y cómo volver a verlas todas.
 */
import { lazy, Suspense, useState } from 'react';
import { useSearchParams } from 'react-router';
import { guardChunkLoad } from '@/app/chunkLoadGuard';
import { AreaFilter, ZoneOptions, zonesOfArea } from '@/components/AreaFilter/AreaFilter';
import { DateInput } from '@/components/DateFields/DateFields';
import { useFormCheck } from '@/components/DateFields/useFormCheck';
import { ZoneHeader } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { opensSteps } from '@/pages/shared/observationDoor';
import type { Origin } from '@/pages/shared/observationOrigin';
import { PageRefresh } from '@/pages/shared/PageRefresh';
import { ScreenState } from '@/pages/shared/ScreenState';
import { readInbox, type InboxFilters } from '@/ports/scr08Findings';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { text } from '@/texts';
import {
  dayEnd,
  dayStart,
  filterTimeZone,
  OverdueHeader,
  Result,
  useFindingsContext,
} from '../shared';
import { FAMILIES, TIERS, INBOX_STATES, findingLabel } from './FindingsView';
import { GatedFindingsView } from './GatedFindingsView';
import styles from './inbox.module.css';

const JustRegistered = lazy(() =>
  guardChunkLoad(() => import('@/pages/scr13/metrics/JustRegistered')),
);

/** Estados con el lazo vivo: lo que lista «Lazos de cierre». */
export const LOOP_STATES = ['open', 'action_assigned', 'overdue', 'unclosable'] as const;

export default function Page() {
  return <InboxScreen title="scr08.inbox.title" />;
}

export function InboxScreen({
  title,
  intro,
  states,
}: {
  readonly title: string;
  readonly intro?: string;
  /** Estados que la lista admite; sin ellos, todos. */
  readonly states?: readonly string[];
}) {
  const context = useFindingsContext();
  const check = useFormCheck();
  const [invalidPeriod, setInvalidPeriod] = useState(false);
  const [zoneId, setZoneId] = useState('');
  const [searchParams, setSearchParams] = useSearchParams();
  const area = searchParams.get('area') ?? '';
  /** De aquí se abren las observaciones, y aquí se vuelve (A-141). */
  const origin: Origin = {
    from: states === undefined ? 'search' : 'loops',
    view: searchParams.toString(),
  };
  const [areaDraft, setAreaDraft] = useState(area);
  const timeZone = filterTimeZone(context.plants, zoneId === '' ? null : zoneId);
  const admitted =
    states === undefined ? INBOX_STATES : INBOX_STATES.filter((state) => states.includes(state));
  const [asked] = useState(() =>
    admitted.filter((state) => searchParams.getAll('state').includes(state)),
  );
  const base: InboxFilters = states === undefined ? {} : { lifecycle_state: [...states] };
  const [selection, setSelection] = useState<{ filters: InboxFilters; pages: number }>({
    filters: asked.length === 0 ? base : { lifecycle_state: [...asked] },
    pages: 1,
  });
  // O-11: el filtro solo ofrece lo que admite la bandeja (cerrado y descartado darían 400).
  const offered = admitted;
  // Con un solo estado, el filtro lo enseña; con varios, los dice una línea.
  const [several, setSeveral] = useState(asked.length > 1);
  const operation = 'GET /loop/findings';
  // El área, por sus zonas actuales (nunca por el nombre); una zona elegida prevalece.
  const areaZones =
    area === '' || context.hierarchy.data === undefined ? null : zonesOfArea(context.choices, area);
  const filters: InboxFilters =
    selection.filters.zone_id === undefined && areaZones !== null && areaZones.length > 0
      ? { ...selection.filters, zone_id: [...areaZones] }
      : selection.filters;
  const emptyArea = selection.filters.zone_id === undefined && areaZones?.length === 0;
  const query = useScreenQuery({
    key: screenKey({
      screen: 'scr08',
      operation,
      scope: context.scope,
      concession: context.concession,
      params: { ...filters, pages: selection.pages },
    }),
    policy: policyFor(operation),
    enabled: area === '' || (areaZones !== null && !emptyArea),
    read: ({ signal }) => readInbox(filters, selection.pages, signal),
  });
  return (
    <main>
      <header className={styles.header}>
        <h1>{text(title)}</h1>
        <PageRefresh
          screen="scr08"
          reads={[
            { fetchedAt: context.hierarchy.fetchedAt, operation: 'GET /hierarchy' },
            { fetchedAt: query.fetchedAt, operation },
          ]}
        />
      </header>
      {opensSteps(new Set(context.permissions)) && (
        <Suspense fallback={null}>
          <JustRegistered
            origin={origin}
            timeZoneOf={(id) =>
              context.plants.find((plant) => plant.zones.some((zone) => zone.zone_id === id))
                ?.timezone ?? 'UTC'
            }
            scope={context.scope}
            concession={context.concession}
          />
        </Suspense>
      )}
      {intro !== undefined && <p>{text(intro)}</p>}
      {states === undefined && <OverdueHeader context={context} />}
      <form
        className={styles.filters}
        aria-label={text('scr08.inbox.filters')}
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (!check.run(event.currentTarget)) return;
          const data = new FormData(event.currentTarget);
          const family = FAMILIES.find((value) => value === data.get('family'));
          const tier = TIERS.find((value) => value === data.get('tier'));
          const state = offered.find((value) => value === data.get('state'));
          const zone = data.get('zone');
          const chosenArea = data.get('area');
          const from = data.get('from');
          const to = data.get('to');
          // Los días se cuentan en la hora de la planta, no en UTC (S3-11).
          const start = typeof from === 'string' && from !== '' ? dayStart(from, timeZone) : null;
          const end = typeof to === 'string' && to !== '' ? dayEnd(to, timeZone) : null;
          if (
            (typeof from === 'string' && from !== '' && start === null) ||
            (typeof to === 'string' && to !== '' && end === null)
          ) {
            setInvalidPeriod(true);
            return;
          }
          setInvalidPeriod(false);
          setSearchParams(
            (previous) => {
              const next = new URLSearchParams(previous);
              if (typeof chosenArea === 'string' && chosenArea !== '') next.set('area', chosenArea);
              else next.delete('area');
              next.delete('state');
              return next;
            },
            { replace: true },
          );
          setSeveral(false);
          setSelection({
            pages: 1,
            filters: {
              ...(family === undefined ? {} : { family }),
              ...(tier === undefined ? {} : { tier }),
              ...(state === undefined ? base : { lifecycle_state: [state] }),
              ...(typeof zone === 'string' && zone !== '' ? { zone_id: [zone] } : {}),
              ...(start === null ? {} : { from: start.toISOString() }),
              ...(end === null ? {} : { to: end.toISOString() }),
            },
          });
        }}
      >
        <label>
          {text('scr08.inbox.zone')}
          <select
            name="zone"
            value={zoneId}
            onChange={(event) => {
              setZoneId(event.currentTarget.value);
            }}
          >
            <option value="">{text('scr08.inbox.all')}</option>
            <ZoneOptions plants={context.choicesWith(zoneId === '' ? null : zoneId)} />
          </select>
        </label>
        <AreaFilter plants={context.choices} value={areaDraft} onChange={setAreaDraft} />
        {(['family', 'tier', 'state'] as const).map((kind) => (
          <label key={kind}>
            {text(`scr08.inbox.${kind}`)}
            <select
              name={kind}
              defaultValue={kind === 'state' && asked.length === 1 ? asked[0] : ''}
            >
              <option value="">{text('scr08.inbox.all')}</option>
              {(kind === 'family' ? FAMILIES : kind === 'tier' ? TIERS : offered).map((value) => (
                <option key={value} value={value}>
                  {findingLabel(kind, value)}
                </option>
              ))}
            </select>
          </label>
        ))}
        <label>
          <span>
            {text('scr08.inbox.from')}
            <ZoneHeader timeZone={timeZone} />
          </span>
          <DateInput name="from" />
        </label>
        <label>
          <span>
            {text('scr08.inbox.to')}
            <ZoneHeader timeZone={timeZone} />
          </span>
          <DateInput name="to" />
        </label>
        <button type="submit">{text('scr08.inbox.apply')}</button>
      </form>
      {several && (
        <p data-part="asked_states">
          {text('scr08.inbox.only')}{' '}
          {asked.map((state) => findingLabel('state', state).toLocaleLowerCase('es-CO')).join('; ')}
          .{' '}
          <button
            type="button"
            onClick={() => {
              setSeveral(false);
              setSearchParams(
                (previous) => {
                  const next = new URLSearchParams(previous);
                  next.delete('state');
                  return next;
                },
                { replace: true },
              );
              setSelection({ filters: base, pages: 1 });
            }}
          >
            {text('scr08.inbox.only.all')}
          </button>
        </p>
      )}
      {invalidPeriod && <p role="alert">{text('scr08.inbox.invalid_period')}</p>}
      {emptyArea && <ScreenState state="empty" message={text('area_filter.empty_area')} />}
      <Result query={query}>
        {query.data !== undefined && (
          <GatedFindingsView page={query.data} context={context} origin={origin} />
        )}
        {query.data?.items.length === 0 && (
          <ScreenState state="empty" message={text('scr08.inbox.empty')} />
        )}
        {query.data?.next_cursor != null && (
          <button
            type="button"
            disabled={query.isFetching}
            onClick={() => {
              setSelection((current) => ({ ...current, pages: current.pages + 1 }));
            }}
          >
            {text('scr08.inbox.more')}
          </button>
        )}
      </Result>
    </main>
  );
}
