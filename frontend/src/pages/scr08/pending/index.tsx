/**
 * SCR-08 `pending` · «Pendientes» del coordinador SST (A-141): una sola lista con todo lo que espera
 * algo, de todos los días, ordenada por lo que hay que hacer. Vencidas, Por revisar, Dudosas, Sin
 * acción y En curso; las vencidas y las dudosas, solo si hay.
 *
 * - Son las filas que cuenta `GET /loop/pending` (la bandeja con `pending`), así que el número de cada
 *   pestaña es el de su lista. Si no se pudieron traer todas, se dice.
 * - Cada una abre la observación en sus cuatro pasos, con la cola que se está recorriendo, y se vuelve
 *   a la misma fila. También las dudosas (7E). Una por una: ninguna acción masiva.
 * - Los plazos son los del servidor, dichos por su último día.
 * - Vacía, nunca dice que no haya riesgo (P2).
 */
import { formatInTimeZone } from 'date-fns-tz';
import type { ReactNode } from 'react';
import { Link, useNavigate } from 'react-router';

import { counted, fill, longDay, rich } from '@/pages/scr13/metrics/format';
import { Notices } from '@/pages/scr13/metrics/Notices';
import { stateName } from '@/pages/scr13/metrics/marks';
import { stateOfOutcome } from '@/pages/scr13/metrics/review/queue';
import { useToldOnce } from '@/pages/scr13/metrics/useToldOnce';
import { useWork } from '@/pages/scr13/metrics/work';
import { canTake } from '@/pages/shared/NextStepPanel';
import {
  observationPath,
  type Origin,
  type QueueKind,
  type Stop,
} from '@/pages/shared/observationOrigin';
import { PageRefresh } from '@/pages/shared/PageRefresh';
import type { PendingGroup } from '@/pages/shared/pendingWork';
import { findingsClock, readPending, type Finding } from '@/ports/scr08Findings';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { text } from '@/texts';

import { FindingNotices } from '../inbox/FindingNotices';
import { ObservationRow } from '../observations/ObservationRow';
import {
  byDay,
  dayTitle,
  figureOfRow,
  lastDay,
  longestOf,
  placed,
  seenOfRow,
  waiting,
  type Placed,
} from '../observations/rows';
import { roleOf } from '../observations/role';
import { useListPlace } from '../observations/useListPlace';
import { Tabs, ZoneFilter } from '../observations/ZoneFilter';
import styles from '../observations/observations.module.css';
import { Result, useFindingsContext } from '../shared';
import { groupOf, MISSING, missingOf, TABS, tabsOf, withLanded, type Missing } from './groups';

const INBOX = 'GET /loop/findings';

/** Lo que viaja con la navegación: más observaciones que estas no se recorren de un tirón. */
const MOST_STOPS = 200;

/** Adónde mirar cuando un grupo se acaba. */
const NEXT: Readonly<Record<PendingGroup, PendingGroup>> = {
  overdue: 'to_review',
  to_review: 'without_action',
  doubtful: 'to_review',
  without_action: 'in_progress',
  in_progress: 'without_action',
};

/** Las pestañas que se recorren de una en una. */
const QUEUES: Readonly<Partial<Record<PendingGroup, QueueKind>>> = {
  to_review: 'pending',
  without_action: 'no_action',
  doubtful: 'doubtful',
};

type Row = Placed<Finding>;

const stopOf = ({ item, day }: Row): Stop => ({
  id: item.finding_state_id,
  zoneId: item.zone_id,
  day,
  ...(item.subject_kind === 'detection' ? { doubtful: true } : {}),
});

/** La acción, con el cargo de quien responde y su último día. */
function ActionNote({ row: { item, timeZone } }: { readonly row: Row }): ReactNode {
  const day = item.due_at === null ? null : lastDay(item.due_at, timeZone);
  const due =
    day === null
      ? null
      : fill(item.lifecycle_state === 'overdue' ? 'scr08_lists.was_due' : 'scr08_lists.due', {
          day,
        });
  const who = item.action === null ? null : roleOf(item.action);
  return (
    <>
      <b>{[who, due].filter((part) => part !== null).join(' · ')}</b>
      {item.action !== null && <span data-part="summary"> {item.action.summary}</span>}
    </>
  );
}

/** Cuándo hay que revisar el control temporal de una acción, y si ese día ya pasó (A-143). */
function controlReview({ item, timeZone }: Row, today: string) {
  const due = item.action?.control_review_due_at ?? null;
  if (due === null) return null;
  const day = formatInTimeZone(due, timeZone, 'yyyy-MM-dd');
  // El día que toca está a tiempo; atrasada es desde el siguiente.
  return { day, late: day < today, due: day <= today };
}

/** Hasta cuándo vale lo comprobado de su control temporal; si ya pasó, se destaca (A-143). */
function ControlNote({ row, today }: { readonly row: Row; readonly today: string }) {
  const review = controlReview(row, today);
  if (review === null) return null;
  const { day, late } = review;
  const said =
    day === today
      ? text('scr08_lists.control_today')
      : fill(late ? 'scr08_lists.control_was' : 'scr08_lists.control_on', { day: longDay(day) });
  return (
    <span data-part="control_review" data-late={late}>
      {' '}
      {review.due ? <b>{said}</b> : said}
    </span>
  );
}

function Note({ row, today }: { readonly row: Row; readonly today: string }): ReactNode {
  const { item, day } = row;
  const group = groupOf(item);
  if (group === 'without_action') return waiting(day, today);
  if (group === 'to_review' || group === 'doubtful') {
    const last = item.answer_last_day;
    if (last === null) return waiting(day, today);
    return fill(last < today ? 'scr08_lists.answer_was_due' : 'scr08_lists.answer_due', {
      day: longDay(last),
    });
  }
  const missing = group === 'in_progress' ? missingOf(item) : null;
  if (missing === 'paused') {
    return (
      <>
        <b>
          {fill('scr08_lists.now_is', {
            state: stateName(stateOfOutcome(item.classification_outcome)),
          })}
        </b>
        {item.action !== null && <span data-part="summary"> {item.action.summary}</span>}
      </>
    );
  }
  if (missing === 'unclosable')
    return item.unclosable_review_day === null
      ? null
      : fill(
          item.unclosable_review_day < today ? 'scr08_lists.review_was' : 'scr08_lists.review_on',
          { day: longDay(item.unclosable_review_day) },
        );
  return (
    <>
      <ActionNote row={row} />
      <ControlNote row={row} today={today} />
    </>
  );
}

export default function Page(): ReactNode {
  const context = useFindingsContext();
  const { plants, scope, concession } = context;
  const permissions = new Set(context.permissions);
  const navigate = useNavigate();
  const { place, view, go, open } = useListPlace(TABS);
  const work = useWork();
  const { landed, tell } = work;
  const query = useScreenQuery({
    key: screenKey({
      screen: 'scr08',
      operation: INBOX,
      scope,
      concession,
      params: { pending: true },
    }),
    policy: policyFor(INBOX),
    read: ({ signal }) => readPending(signal),
  });

  useToldOnce(tell);

  const zones = plants.flatMap((plant) => plant.zones);
  const zoneId = zones.some((zone) => zone.zone_id === place.zoneId) ? place.zoneId : null;
  const nameOf = (id: string) =>
    zones.find((zone) => zone.zone_id === id)?.name ?? text('scr08.inbox.unknown');
  const timeZoneOf = (id: string) =>
    plants.find((plant) => plant.zones.some((zone) => zone.zone_id === id))?.timezone ?? 'UTC';
  const now = findingsClock().now();

  const served = query.data?.items ?? [];
  const current = query.isFetching ? withLanded(served, landed) : served;
  const rows = placed(
    current.filter((item) => zoneId === null || item.zone_id === zoneId),
    plants,
  );
  const tabs = tabsOf(rows.map(({ item }) => item));
  const tab =
    tabs.find(({ id }) => id === place.tab)?.id ??
    tabs.find(({ count }) => count > 0)?.id ??
    'to_review';
  const shown = rows.filter(({ item }) => groupOf(item) === tab);
  const longest = longestOf(rows);
  /** La lista se pinta cuando están las dos lecturas. */
  const listed = query.data !== undefined && context.hierarchy.data !== undefined;
  const partial =
    query.data !== undefined && (query.data.partitions.length > 0 || !query.data.complete);

  const walkable = shown.map(stopOf);
  /** Adónde va y qué viaja con ella. */
  const target = (row: Row): { readonly to: string; readonly state?: unknown } => {
    const { item } = row;
    const id = item.finding_state_id;
    if (!permissions.has('metrics.read')) return { to: `/findings/${id}` };
    const origin: Origin = { from: 'pending', view: view(tab) };
    const kind = QUEUES[tab];
    const at = walkable.findIndex((stop) => stop.id === id);
    const first = Math.max(0, Math.min(at, walkable.length - MOST_STOPS));
    return {
      to: observationPath(stopOf(row)),
      state: {
        ...(toControl(row) ? { control: true } : {}),
        origin:
          kind === undefined
            ? origin
            : { ...origin, queue: { kind, stops: walkable.slice(first, first + MOST_STOPS) } },
      },
    };
  };
  /** En curso y sin evidencia, con su control por revisar: eso es lo que toca, y ahí lleva (A-143). */
  const toControl = (each: Row): boolean =>
    tab === 'in_progress' &&
    missingOf(each.item) === 'evidence' &&
    permissions.has('actions.manage') &&
    permissions.has('metrics.read') &&
    controlReview(each, formatInTimeZone(now, each.timeZone, 'yyyy-MM-dd'))?.due === true;
  const verbOf = (each: Row): string => {
    const { item } = each;
    if (toControl(each)) return text('scr08_lists.do.review_control');
    const missing: Missing | null = tab === 'in_progress' ? missingOf(item) : null;
    const may =
      tab === 'to_review'
        ? canTake('classify', permissions) && 'review'
        : tab === 'doubtful'
          ? canTake('review_queue', permissions) && 'review'
          : tab === 'without_action'
            ? canTake('action', permissions) && 'act'
            : tab === 'overdue'
              ? permissions.has('actions.manage') && 'solve'
              : missing === 'signature'
                ? permissions.has('findings.close_and_sign') && 'sign'
                : missing === 'evidence' && permissions.has('actions.manage') && 'record';
    return text(`scr08_lists.do.${may === false ? 'see' : may}`);
  };
  const row = (each: Row, dated: boolean) => {
    const { item } = each;
    const id = item.finding_state_id;
    return (
      <ObservationRow
        key={id}
        id={id}
        day={each.day}
        time={each.time}
        dated={dated}
        zoneName={nameOf(item.zone_id)}
        showZone={zoneId === null}
        figure={figureOfRow(item)}
        seenMs={seenOfRow(item)}
        longest={longest}
        strong={tab === 'to_review' || tab === 'doubtful'}
        note={
          <>
            <Note row={each} today={formatInTimeZone(now, each.timeZone, 'yyyy-MM-dd')} />
            <FindingNotices finding={item} timeZone={each.timeZone} />
          </>
        }
        action={verbOf(each)}
        {...target(each)}
        returned={place.observation === id}
        onOpen={(event, to, state) => {
          open(event, id, tab, to, state);
        }}
      />
    );
  };

  const first = shown[0];
  const starts = first !== undefined && QUEUES[tab] !== undefined;
  const start = starts ? target(first) : null;
  const say = (
    <div className={styles.say} data-part="say">
      <div>
        <p>
          {shown.length === 0
            ? text(`scr08_lists.none.${tab}`)
            : rich(`scr08_lists.say.${tab}_${shown.length === 1 ? 'one' : 'other'}`, {
                count: shown.length,
              })}
        </p>
        <p className={styles.muted}>
          {text(shown.length === 0 ? 'scr08_lists.none.risk' : `scr08_lists.say.${tab}_hint`)}
        </p>
      </div>
      {start !== null && first !== undefined && (
        <Link
          className={styles.primary}
          to={start.to}
          state={start.state}
          data-part="start"
          onClick={(event) => {
            open(event, first.item.finding_state_id, tab, start.to, start.state);
          }}
        >
          {tab === 'to_review' && canTake('classify', permissions)
            ? counted('scr08_lists.start.to_review', shown.length)
            : tab === 'doubtful' && canTake('review_queue', permissions)
              ? counted('scr08_lists.start.doubtful', shown.length)
              : tab === 'without_action' && canTake('action', permissions)
                ? text('scr08_lists.start.without_action')
                : text('scr08_lists.do.see')}{' '}
          ›
        </Link>
      )}
      {shown.length === 0 &&
        (tabs.some(({ id, count }) => id === NEXT[tab] && count > 0) ? (
          <button
            type="button"
            className={styles.primary}
            data-part="next"
            onClick={() => {
              go({ tab: NEXT[tab] });
            }}
          >
            {text(`scr08_lists.next.${NEXT[tab]}`)} ›
          </button>
        ) : (
          <Link className={styles.primary} to="/metrics" data-part="home">
            {text('scr08_lists.home')}
          </Link>
        ))}
    </div>
  );
  const groups =
    tab === 'in_progress'
      ? MISSING.map((missing) => ({
          id: missing,
          title: text(`scr08_lists.missing.${missing}`),
          hint: text(`scr08_lists.missing.${missing}_hint`),
          rows: shown.filter(({ item }) => missingOf(item) === missing),
        })).filter((group) => group.rows.length > 0)
      : byDay(shown).map(({ day, rows: own }) => ({
          id: day,
          title: dayTitle(day),
          hint: counted('scr13_day.count.observations', own.length),
          rows: own,
        }));

  return (
    <main className={styles.page}>
      <header className={styles.head}>
        <div>
          <h1>{text('coordinator.menu.pending')}</h1>
          <p className={styles.lead}>{text('coordinator.pending.lead')}</p>
        </div>
        <ZoneFilter
          plants={context.choicesWith(zoneId)}
          zoneId={zoneId}
          onPick={(next) => {
            go({ zoneId: next });
          }}
        />
      </header>
      <Notices
        work={work}
        current={null}
        pathBack={observationPath}
        state={{ origin: { from: 'pending', view: view(tab) } }}
        replace={false}
        elsewhere={() => true}
        timeZoneOf={timeZoneOf}
        scope={scope}
        concession={concession}
        others={() => null}
        onOpen={(last) => {
          void navigate(observationPath(last), {
            state: {
              origin: { from: 'pending', view: view(tab) },
              adjust: last.kind === 'answer',
            },
          });
        }}
      />
      <Result
        // Sin la zona horaria de la planta no se sabe de qué día es cada una.
        query={context.hierarchy.data === undefined ? context.hierarchy : query}
      >
        <Tabs
          label={text('scr08_lists.tabs.pending')}
          tabs={tabs.map(({ id, count }) => ({
            id,
            count,
            name: text(`coordinator.tasks.${id}`),
            warns: id === 'overdue',
          }))}
          value={tab}
          onPick={(next) => {
            go({ tab: next });
          }}
        />
        {partial && (
          <p role="status" className={styles.muted} data-part="partial">
            {text(query.data.complete ? 'coordinator.tasks.partial' : 'scr08_lists.too_many')}
          </p>
        )}
        <section
          className={styles.card}
          aria-label={text(`coordinator.tasks.${tab}`)}
          data-part="group"
          data-group={tab}
        >
          {say}
          {groups.map((group) => (
            <section key={group.id} className={styles.group} data-part="rows" data-rows={group.id}>
              <h2>
                {group.title} <span>{group.hint}</span>
              </h2>
              <ul className={styles.list}>
                {group.rows.map((each) => row(each, tab === 'in_progress'))}
              </ul>
            </section>
          ))}
        </section>
      </Result>
      {/* Debajo de la lista: antes de que llegue, se movería bajo el dedo. */}
      {(listed || context.hierarchy.error !== null || query.error !== null) && (
        <footer className={styles.foot}>
          <Link to="/findings" data-part="all">
            {text('scr08_lists.search_pending')} ›
          </Link>
          <PageRefresh
            screen="scr08"
            reads={[
              { fetchedAt: context.hierarchy.fetchedAt, operation: 'GET /hierarchy' },
              { fetchedAt: query.fetchedAt, operation: INBOX },
            ]}
          />
        </footer>
      )}
    </main>
  );
}
