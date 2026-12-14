/**
 * Las de riesgo controlado, por día de la planta y zona (A-141): cuántas y cuánta exposición, ya
 * sumadas por el servidor. Las de un día se piden solo al abrirlo, y cada una se puede abrir.
 */
import { useEffect, useRef, type ReactNode } from 'react';
import { Link } from 'react-router';

import { counted, duration } from '@/pages/scr13/metrics/format';
import { ScreenState } from '@/pages/shared/ScreenState';
import { readClosed, type ClosedSummary } from '@/ports/scr08History';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { text } from '@/texts';

import { dayTitle, placed } from '../observations/rows';
import type { useListPlace } from '../observations/useListPlace';
import styles from '../observations/observations.module.css';
import { dayEnd, dayStart, Result, type useFindingsContext } from '../shared';
import { recordTarget } from './target';

type Day = ClosedSummary['controlled_days'][number];
type List = ReturnType<typeof useListPlace<'closed' | 'excluded' | 'controlled'>>;
type Context = ReturnType<typeof useFindingsContext>;

const CLOSED = 'GET /loop/closed-findings';
/** Páginas de 200: las de un día entero, aunque sean cientos. */
const MOST_PAGES = 5;

export function ControlledDays({
  context,
  days,
  list,
  more,
  fetching,
}: {
  readonly context: Context;
  readonly days: readonly Day[];
  readonly list: List;
  /** Pide los días anteriores; `null` si no hay. */
  readonly more: (() => void) | null;
  readonly fetching: boolean;
}): ReactNode {
  const { open } = list.place;
  const nameOf = (id: string) =>
    context.plants.flatMap((plant) => plant.zones).find((zone) => zone.zone_id === id)?.name ??
    text('scr08.inbox.unknown');
  return (
    <>
      <p className={styles.muted}>{text('scr08_lists.controlled.why')}</p>
      {days.length === 0 && (
        <ScreenState
          state="empty"
          message={text(more === null ? 'scr08_lists.none.controlled' : 'scr08_lists.none.days')}
        />
      )}
      {days.map((day) => {
        const opened = open?.day === day.day && open.zoneId === day.zone_id;
        const name = `${dayTitle(day.day)} · ${nameOf(day.zone_id)}`;
        return (
          <section
            key={`${day.day}:${day.zone_id}`}
            className={styles.group}
            data-part="controlled_day"
            data-day={day.day}
            data-zone={day.zone_id}
          >
            <h2>
              {name}{' '}
              <span>
                {counted('scr13_day.count.observations', day.count)}
                {day.exposure_ms !== null && ` · ${duration(day.exposure_ms)}`}{' '}
                <button
                  type="button"
                  aria-expanded={opened}
                  aria-label={`${text(opened ? 'scr08_lists.controlled.hide' : 'scr08_lists.controlled.show')}, ${name}`}
                  onClick={() => {
                    list.go({ open: opened ? null : { day: day.day, zoneId: day.zone_id } });
                  }}
                >
                  {text(opened ? 'scr08_lists.controlled.hide' : 'scr08_lists.controlled.show')}
                </button>
              </span>
            </h2>
            {opened && <Opened context={context} day={day} list={list} />}
          </section>
        );
      })}
      {more !== null && (
        <button type="button" data-part="earlier" disabled={fetching} onClick={more}>
          {text('scr08_lists.controlled.earlier')}
        </button>
      )}
    </>
  );
}

function Opened({
  context,
  day,
  list,
}: {
  readonly context: Context;
  readonly day: Day;
  readonly list: List;
}): ReactNode {
  const { plants, scope, concession, permissions } = context;
  const timeZone = plants.find((plant) => plant.plant_id === day.plant_id)?.timezone ?? 'UTC';
  const from = dayStart(day.day, timeZone)?.toISOString() ?? null;
  const to = dayEnd(day.day, timeZone)?.toISOString() ?? null;
  const filters = { lifecycle_state: ['controlled_risk'], zone_id: [day.zone_id], from, to };
  const query = useScreenQuery({
    key: screenKey({ screen: 'scr08', operation: CLOSED, scope, concession, params: filters }),
    policy: policyFor(CLOSED),
    read: ({ signal }) => readClosed(filters, MOST_PAGES, signal, 200),
  });
  // El servidor las da de la más reciente a la más antigua; un día se lee al revés.
  const rows = [...placed(query.data?.items ?? [], plants)].reverse();
  const returned = useRef<HTMLAnchorElement>(null);
  const back = rows.some(({ item }) => item.finding_state_id === list.place.observation);
  useEffect(() => {
    if (!back) return;
    returned.current?.scrollIntoView({ block: 'center' });
    returned.current?.focus({ preventScroll: true });
  }, [back]);
  return (
    <Result query={query}>
      <ul className={styles.chips} data-part="controlled_list">
        {rows.map((row) => {
          const id = row.item.finding_state_id;
          const target = recordTarget(row, permissions, list.view('controlled'));
          const here = list.place.observation === id;
          return (
            <li key={id}>
              <Link
                ref={here ? returned : undefined}
                {...target}
                data-row={id}
                data-returned={here}
                onClick={(event) => {
                  list.open(event, id, 'controlled', target.to, target.state);
                }}
              >
                <b>{row.time}</b>
                {row.item.exposure_ms !== null && <span>{duration(row.item.exposure_ms)}</span>}
              </Link>
            </li>
          );
        })}
      </ul>
      {query.data?.next_cursor != null && (
        <p role="status" className={styles.muted}>
          {text('scr08_lists.too_many')}
        </p>
      )}
    </Result>
  );
}
