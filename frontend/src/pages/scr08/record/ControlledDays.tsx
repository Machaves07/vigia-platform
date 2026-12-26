/**
 * Las de riesgo controlado, por día de la planta y zona (A-141): cuántas y su riesgo controlado del
 * día según la serie del tiempo en zona (`controlled_ms`, A-154, E6), que va aparte y no suma en la
 * exposición (D3); lo visto con la máquina en marcha (A-139), como dato secundario. Sin cifra de la
 * serie (zona unipersonal, sin señal dura o falta un insumo), no se dice ninguna. Las de un día se
 * piden solo al abrirlo, y cada una se puede abrir. Los días anteriores se piden solos, sin repetir
 * los que ya están.
 */
import { useEffect, useRef, type ReactNode } from 'react';
import { Link } from 'react-router';

import { counted, fill } from '@/pages/scr13/metrics/format';
import { duration } from '@/texts/duration';
import { ScreenState } from '@/pages/shared/ScreenState';
import { readClosed, readClosedSummary, type ClosedSummary } from '@/ports/scr08History';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { text } from '@/texts';

import { dayTitle, figureOfRow, placed } from '../observations/rows';
import type { useListPlace } from '../observations/useListPlace';
import styles from '../observations/observations.module.css';
import { dayEnd, dayStart, Result, type useFindingsContext } from '../shared';
import { Limit } from './Limit';
import { recordTarget } from './target';

type Day = ClosedSummary['controlled_days'][number];
type List = ReturnType<typeof useListPlace<'closed' | 'excluded' | 'controlled' | 'trial'>>;
type Context = ReturnType<typeof useFindingsContext>;

const CLOSED = 'GET /loop/closed-findings';
const SUMMARY = 'GET /loop/closed-findings/summary';
/** Páginas de 200: las de un día entero, aunque sean cientos. */
const MOST_PAGES = 5;
/**
 * Lecturas de siete días que se tienen a la vez: unos tres meses. Son consultas vivas, y la caché
 * guarda 20 por pantalla (PAT-APP-ESC-02): con más se expulsarían entre ellas y no pararían de pedirse.
 */
const MOST_READS = 12;

interface DaysProps {
  readonly context: Context;
  readonly zoneId: string | null;
  readonly list: List;
}

export function ControlledDays({
  first,
  ...props
}: DaysProps & { readonly first: ClosedSummary }): ReactNode {
  return (
    <>
      <p className={styles.muted}>{text('scr08_lists.controlled.why')}</p>
      <Days {...props} of={first} at={1} />
    </>
  );
}

/** Los días de la lectura número `at` y, debajo, los anteriores. */
function Days({
  of,
  at,
  ...props
}: DaysProps & { readonly of: ClosedSummary; readonly at: number }): ReactNode {
  const { context, zoneId, list } = props;
  const { open, pages } = list.place;
  const days = of.controlled_days.filter((day) => zoneId === null || day.zone_id === zoneId);
  const before = of.next_before;
  const nameOf = (id: string) =>
    context.plants.flatMap((plant) => plant.zones).find((zone) => zone.zone_id === id)?.name ??
    text('scr08.inbox.unknown');
  return (
    <>
      {days.length === 0 && (before === null || at >= Math.min(pages, MOST_READS)) && (
        <ScreenState
          state="empty"
          message={text(
            at === 1 && before === null ? 'scr08_lists.none.controlled' : 'scr08_lists.none.days',
          )}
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
                {day.controlled_ms != null && (
                  <span data-part="controlled_ms">
                    {` · ${fill('scr08_lists.controlled.in_zone', { duration: duration(day.controlled_ms) })}`}
                  </span>
                )}
                {day.controlled_ms != null &&
                  day.exposure_ms !== null &&
                  ` · ${fill('scr08_lists.seen_running_value', { duration: duration(day.exposure_ms) })}`}{' '}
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
      {before !== null &&
        (at >= MOST_READS ? (
          <Limit />
        ) : at < pages ? (
          <Earlier key={before} {...props} before={before} at={at + 1} />
        ) : (
          <button
            type="button"
            data-part="earlier"
            onClick={() => {
              list.go({ pages: at + 1 });
            }}
          >
            {text('scr08_lists.controlled.earlier')}
          </button>
        ))}
    </>
  );
}

function Earlier({
  before,
  at,
  ...props
}: DaysProps & { readonly before: string; readonly at: number }): ReactNode {
  const { scope, concession } = props.context;
  const query = useScreenQuery({
    key: screenKey({ screen: 'scr08', operation: SUMMARY, scope, concession, params: { before } }),
    policy: policyFor(SUMMARY),
    read: ({ signal }) => readClosedSummary(before, signal),
  });
  // Nada salta: mientras llegan, el botón sigue en su sitio.
  if (query.data === undefined && query.error === null)
    return (
      <button type="button" data-part="earlier" disabled>
        {text('scr08_lists.controlled.earlier')}
      </button>
    );
  return (
    <Result query={query}>
      {query.data !== undefined && <Days {...props} of={query.data} at={at} />}
    </Result>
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
                {figureOfRow(row.item).value !== null && (
                  <span data-part="in_zone">
                    {fill('scr08_lists.in_zone_value', {
                      duration: figureOfRow(row.item).value ?? '',
                    })}
                  </span>
                )}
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
