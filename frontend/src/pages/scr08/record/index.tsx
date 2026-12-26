/**
 * SCR-08 `record` · «Historial» del coordinador SST (A-141): lo terminado, con sus respuestas,
 * evidencias y firmas. Las cerradas con firma y las que no fueron un problema van en su lista; las de
 * riesgo controlado, que son cientos y las clasificó el sistema, aparte y por día.
 *
 * Los casos del ensayo (A-152) van en su propia pestaña, todos y en cualquier estado: también los que
 * quedaron abiertos o sin responder. Solo sale si hay alguno. Un mes anterior al inicio, pedido desde
 * la reunión, se ve entero en «Cerradas con firma», con la marca.
 *
 * Los números son los del servidor (`GET /loop/closed-findings/summary`) y las listas, por páginas.
 * Leer la lista no se audita; abrir una observación, sí (BR-LAZ-09).
 */
import { formatInTimeZone } from 'date-fns-tz';
import type { ReactNode } from 'react';
import { Link } from 'react-router';

import { counted, fill } from '@/pages/scr13/metrics/format';
import { stateName } from '@/pages/scr13/metrics/marks';
import { stateOfOutcome } from '@/pages/scr13/metrics/review/queue';
import { PageRefresh } from '@/pages/shared/PageRefresh';
import { ScreenState } from '@/pages/shared/ScreenState';
import { reasonList } from '@/ports/scr08Detail';
import {
  HISTORY_STATES,
  readClosed,
  readClosedSummary,
  type ClosedFinding,
  type HistoryFilters,
} from '@/ports/scr08History';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { text } from '@/texts';
import { labelInline } from '@/texts/labels';

import { ObservationRow } from '../observations/ObservationRow';
import {
  byDay,
  dayTitle,
  figureOfRow,
  longestOf,
  placed,
  seenOfRow,
  type Placed,
} from '../observations/rows';
import { roleOf } from '../observations/role';
import { useKept } from '../observations/useKept';
import { MOST_PAGES } from '../observations/location';
import { useListPlace } from '../observations/useListPlace';
import { Tabs, ZoneFilter } from '../observations/ZoneFilter';
import styles from '../observations/observations.module.css';
import { Result, useFindingsContext } from '../shared';
import { ControlledDays } from './ControlledDays';
import { Limit } from './Limit';
import { recordTarget } from './target';

const CLOSED = 'GET /loop/closed-findings';
const SUMMARY = 'GET /loop/closed-findings/summary';

const TABS = ['closed', 'excluded', 'controlled', 'trial'] as const;
type Tab = (typeof TABS)[number];
/** Lo que se le pide al servidor en cada lista. */
const ASKED = {
  closed: { lifecycle_state: ['closed'] },
  excluded: { lifecycle_state: ['discarded'] },
  trial: { trial: true },
} as const;

const MONTH_YEAR = new Intl.DateTimeFormat('es-CO', {
  month: 'long',
  year: 'numeric',
  timeZone: 'UTC',
});

type Context = ReturnType<typeof useFindingsContext>;

/** Los demás solo salen entre los del ensayo: quedaron como estaban. */
const ENDED: ReadonlySet<string> = new Set(HISTORY_STATES);

/** Cómo terminó: cuándo se firmó y qué se hizo, o por qué no fue un problema. */
function Ending({ row: { item, timeZone } }: { readonly row: Placed<ClosedFinding> }): ReactNode {
  if (item.lifecycle_state === 'closed')
    return (
      <>
        {item.closed_at !== null && (
          <b>
            {text('scr08_lists.signed')}{' '}
            {dayTitle(formatInTimeZone(item.closed_at, timeZone, 'yyyy-MM-dd')).toLocaleLowerCase(
              'es-CO',
            )}
          </b>
        )}
        {item.action !== null && (
          <span data-part="summary">
            {' '}
            {item.action.summary} · {roleOf(item.action)}
          </span>
        )}
      </>
    );
  const list = reasonList(item.classification_outcome ?? '');
  return (
    <>
      <b>{stateName(stateOfOutcome(item.classification_outcome))}</b>
      {!ENDED.has(item.lifecycle_state) && ` · ${text('scr08_lists.trial.left_open')}`}
      {list !== null && item.reason_category !== null && (
        <span> · {labelInline(list, item.reason_category)}</span>
      )}
    </>
  );
}

function Finished({
  context,
  tab,
  zoneId,
  list,
}: {
  readonly context: Context;
  readonly tab: keyof typeof ASKED;
  readonly zoneId: string | null;
  readonly list: ReturnType<typeof useListPlace<Tab>>;
}): ReactNode {
  const { plants, scope, concession, permissions } = context;
  const { pages } = list.place;
  const month = tab === 'closed' ? list.place.month : null;
  const asked: HistoryFilters =
    tab === 'trial' ? { trial: true } : { lifecycle_state: [...ASKED[tab].lifecycle_state] };
  const filters = {
    ...asked,
    ...(month === null ? {} : { closed_in: month }),
    ...(zoneId === null ? {} : { zone_id: [zoneId] }),
  };
  const query = useKept(
    useScreenQuery({
      key: screenKey({
        screen: 'scr08',
        operation: CLOSED,
        scope,
        concession,
        params: { ...filters, pages },
      }),
      policy: policyFor(CLOSED),
      read: ({ signal }) => readClosed(filters, pages, signal),
    }),
  );
  const rows = placed(query.data?.items ?? [], plants);
  const longest = longestOf(rows);
  const names = new Map(
    plants.flatMap((plant) => plant.zones.map((zone) => [zone.zone_id, zone.name] as const)),
  );
  return (
    <Result query={query}>
      {tab === 'trial' && <p className={styles.muted}>{text('scr08_lists.trial.why')}</p>}
      {month !== null && (
        <p data-part="month">
          {fill('scr08_lists.history.month', {
            month: MONTH_YEAR.format(Date.parse(`${month}-15T12:00:00Z`)),
          })}{' '}
          <button
            type="button"
            className={styles.plainLink}
            onClick={() => {
              list.go({ month: null, pages: 1 });
            }}
          >
            {text('scr08_lists.history.every_month')}
          </button>
        </p>
      )}
      {rows.length === 0 && (
        <ScreenState
          state="empty"
          message={text(month === null ? `scr08_lists.none.${tab}` : 'scr08_lists.none.month')}
        />
      )}
      {byDay(rows).map(({ day, rows: own }) => (
        <section key={day} className={styles.group} data-part="rows" data-rows={day}>
          <h2>
            {dayTitle(day)} <span>{counted('scr13_day.count.observations', own.length)}</span>
          </h2>
          <ul className={styles.list}>
            {own.map((row) => {
              const id = row.item.finding_state_id;
              return (
                <ObservationRow
                  key={id}
                  id={id}
                  day={day}
                  time={row.time}
                  zoneName={names.get(row.item.zone_id) ?? text('scr08.inbox.unknown')}
                  showZone={zoneId === null}
                  figure={figureOfRow(row.item)}
                  seenMs={seenOfRow(row.item)}
                  longest={longest}
                  note={<Ending row={row} />}
                  trial={row.item.trial}
                  action={text('scr08_lists.do.see')}
                  {...recordTarget(row, permissions, list.view(tab, null))}
                  returned={list.place.observation === id}
                  onOpen={(event, to, state) => {
                    list.open(event, id, tab, to, state);
                  }}
                />
              );
            })}
          </ul>
        </section>
      ))}
      {query.data?.next_cursor != null &&
        (pages < MOST_PAGES ? (
          <button
            type="button"
            data-part="more"
            disabled={query.isFetching}
            onClick={() => {
              list.go({ pages: pages + 1 });
            }}
          >
            {text('scr08_lists.more')}
          </button>
        ) : (
          <Limit />
        ))}
    </Result>
  );
}

export default function Page(): ReactNode {
  const context = useFindingsContext();
  const { plants, scope, concession } = context;
  const list = useListPlace(TABS);
  const { place, go } = list;
  const tab = place.tab ?? 'closed';
  const summary = useScreenQuery({
    key: screenKey({ screen: 'scr08', operation: SUMMARY, scope, concession, params: {} }),
    policy: policyFor(SUMMARY),
    read: ({ signal }) => readClosedSummary(null, signal),
  });
  const zones = plants.flatMap((plant) => plant.zones);
  const zoneId = zones.some((zone) => zone.zone_id === place.zoneId) ? place.zoneId : null;
  const totals = (summary.data?.zones ?? []).filter(
    (zone) => zoneId === null || zone.zone_id === zoneId,
  );
  const count = (of: 'closed' | 'discarded' | 'controlled_risk' | 'trial') =>
    totals.reduce((sum, zone) => sum + zone[of], 0);
  const counts: Readonly<Record<Tab, number>> = {
    closed: count('closed'),
    excluded: count('discarded'),
    controlled: count('controlled_risk'),
    trial: count('trial'),
  };
  const offered = TABS.filter((id) => id !== 'trial' || counts.trial > 0 || tab === 'trial');
  return (
    <main className={styles.page}>
      <header className={styles.head}>
        <div>
          <h1>{text('coordinator.menu.history')}</h1>
          <p className={styles.lead}>{text('scr08_lists.history.lead')}</p>
        </div>
        <ZoneFilter
          plants={context.choicesWith(zoneId)}
          zoneId={zoneId}
          onPick={(next) => {
            go({ zoneId: next, pages: 1, open: null });
          }}
        />
      </header>
      <Result query={context.hierarchy.data === undefined ? context.hierarchy : summary}>
        <Tabs
          label={text('scr08_lists.tabs.history')}
          tabs={offered.map((id) => ({
            id,
            name: text(`scr08_lists.tab.${id}`),
            count: counts[id],
          }))}
          value={tab}
          onPick={(next) => {
            go({ tab: next, pages: 1, open: null, month: null });
          }}
        />
        {summary.data !== undefined && summary.data.partitions.length > 0 && (
          <p role="status" className={styles.muted} data-part="partial">
            {text('coordinator.tasks.partial')}
          </p>
        )}
        <section
          className={styles.card}
          aria-label={text(`scr08_lists.tab.${tab}`)}
          data-part="group"
          data-group={tab}
        >
          {tab === 'controlled' ? (
            summary.data !== undefined && (
              <ControlledDays context={context} first={summary.data} zoneId={zoneId} list={list} />
            )
          ) : (
            <Finished
              key={`${tab}:${zoneId ?? ''}:${place.month ?? ''}`}
              context={context}
              tab={tab}
              zoneId={zoneId}
              list={list}
            />
          )}
        </section>
      </Result>
      <footer className={styles.foot}>
        <Link to="/findings/closed" data-part="all">
          {text('scr08_lists.search_history')} ›
        </Link>
        <PageRefresh
          screen="scr08"
          reads={[
            { fetchedAt: context.hierarchy.fetchedAt, operation: 'GET /hierarchy' },
            { fetchedAt: summary.fetchedAt, operation: SUMMARY },
          ]}
        />
      </footer>
    </main>
  );
}
