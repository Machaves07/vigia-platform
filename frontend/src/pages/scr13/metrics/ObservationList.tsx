/**
 * Las observaciones del día (A-139): todas, en orden de hora, con su propio desplazamiento para que
 * el gráfico siga a la vista. Se filtran por estado y se ordenan por hora o de la más larga a la más
 * corta. Cada fila abre la observación que ya existe: una por una, sin acción masiva.
 *
 * Una zona que no registró observaciones enseña los momentos que se midieron, sin nada que abrir.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, type ReactNode } from 'react';
import { Link } from 'react-router';

import type {
  MeasuredDay,
  MeasuredMoment,
  MeasuredObservation,
  MeasuredZone,
  MinuteState,
} from '@/ports/scr13Measured';
import { ScrollBox } from '@/pages/scr13/shared/ScrollBox';
import { text } from '@/texts';
import type { Span } from './DayChart';
import { figureOf } from '@/pages/shared/inZone';
import { clockAt, counted, edgeAt, fill } from './format';
import { duration } from '@/texts/duration';
import type { Filter, Order } from './location';
import { StateIcon, stateName } from './marks';
import styles from './metrics.module.css';

const FILTERS: readonly Filter[] = [
  'all',
  'pending',
  'confirmed',
  'false_alarm',
  'authorized',
  'controlled',
];

interface Row {
  readonly index: number;
  readonly observation: MeasuredObservation;
}

const matches = (filter: Filter, state: MinuteState) =>
  filter === 'all' ? state !== 'controlled' : state === filter;

/**
 * El filtro que se aplica: el pedido, si ese día tiene algo que enseñar. Sin más observaciones que
 * las de riesgo controlado, se enseñan esas.
 */
export function effectiveFilter(
  asked: Filter,
  observations: readonly { readonly state: MinuteState }[],
  returned: number | null = null,
): Filter {
  // Al volver de una que ya no cabe en el filtro (acaba de revisarse), se enseñan todas: con ella.
  const back = returned === null ? undefined : observations[returned];
  const filter = back === undefined || matches(asked, back.state) ? asked : 'all';
  const has = (candidate: Filter) => observations.some(({ state }) => matches(candidate, state));
  const wanted = filter === 'all' || filter === 'pending' || has(filter) ? filter : 'all';
  return wanted === 'all' && !has('all') && has('controlled') ? 'controlled' : wanted;
}

/** Lo que se hace al abrirla: lo mismo que pide su primer paso pendiente. */
function actionText(
  observation: MeasuredObservation,
  { canClassify, canAct }: { readonly canClassify: boolean; readonly canAct: boolean },
): string {
  if (canAct && observation.state === 'confirmed' && observation.lifecycle_state === 'open')
    return text('scr13_steps.to_action');
  if (!canClassify || observation.closed || observation.state === 'controlled')
    return text('scr13_day.list.see');
  return text(observation.state === 'pending' ? 'scr13_day.list.review' : 'scr13_day.list.adjust');
}

const CENTER_MARGIN = 34;

/** Lleva `row` al centro de su caja, sin mover la página. */
function center(box: HTMLElement, row: HTMLElement): void {
  const inner = row.getBoundingClientRect();
  const outer = box.getBoundingClientRect();
  if (inner.top >= outer.top + CENTER_MARGIN && inner.bottom <= outer.bottom) return;
  box.scrollTop += inner.top - outer.top - (box.clientHeight - inner.height) / 2;
}

export interface ObservationListProps {
  readonly zone: MeasuredZone;
  readonly day: MeasuredDay;
  readonly filter: Filter;
  readonly order: Order;
  readonly canClassify: boolean;
  readonly canAct: boolean;
  /** La observación que señala el gráfico. */
  readonly pointed: number | null;
  /** La observación de la que se vuelve. */
  readonly returned: number | null;
  readonly onFilter: (filter: Filter) => void;
  readonly onOrder: (order: Order) => void;
  readonly onPoint: (observation: number | null) => void;
  readonly onVisible: (span: Span | null) => void;
  /** La dirección de la observación, o `null` si la sesión no puede abrirla. */
  readonly pathTo: (observation: MeasuredObservation) => string | null;
  readonly onOpen: (observation: MeasuredObservation) => void;
}

export function ObservationList(props: ObservationListProps): ReactNode {
  const { zone, day, order, canClassify, canAct } = props;
  const { pointed, returned, onPoint, onVisible, onOpen } = props;
  const box = useRef<HTMLDivElement>(null);
  const filter = effectiveFilter(props.filter, day.observations, returned);
  const all: readonly Row[] = day.observations.map((observation, index) => ({
    index,
    observation,
  }));
  const rows = all.filter(({ observation }) => matches(filter, observation.state));
  // La cifra de cada observación es su tiempo en zona (R-EXP-8, D7); en una zona unipersonal no hay
  // ninguna (R-EXP-9): ni barra ni orden por largo.
  const single = zone.single_occupancy;
  const lengthOf = (observation: MeasuredObservation) => figureOf(observation, single).ms ?? 0;
  const longest = Math.max(1, ...rows.map(({ observation }) => lengthOf(observation)));
  const shown =
    order === 'hour'
      ? rows
      : [...rows].sort((a, b) => lengthOf(b.observation) - lengthOf(a.observation));

  const report = useCallback(() => {
    const element = box.current;
    if (element === null || order !== 'hour' || element.scrollHeight <= element.clientHeight + 2) {
      onVisible(null);
      return;
    }
    const frame = element.getBoundingClientRect();
    const seen = [...element.querySelectorAll<HTMLElement>('[data-at]')].filter((row) => {
      const at = row.getBoundingClientRect();
      return at.top >= frame.top + 10 && at.bottom <= frame.bottom + 6;
    });
    const first = seen[0]?.dataset.at;
    const last = seen.at(-1)?.dataset.at;
    onVisible(first === undefined || last === undefined ? null : [Number(first), Number(last)]);
  }, [order, onVisible]);

  useLayoutEffect(report, [report, filter, day]);

  const rowOf = (index: number) =>
    box.current?.querySelector<HTMLElement>(`[data-index="${String(index)}"]`) ?? null;

  useEffect(() => {
    const row = pointed === null ? null : rowOf(pointed);
    if (row !== null && box.current !== null) center(box.current, row);
  }, [pointed]);

  // Al volver de una observación, la lista la enseña y el foco queda en ella.
  useEffect(() => {
    const row = returned === null ? null : rowOf(returned);
    if (row === null || box.current === null) return;
    center(box.current, row);
    row.querySelector<HTMLElement>('a')?.focus({ preventScroll: true });
  }, [returned]);

  const { counts } = day;
  if (day.observations.length === 0) return <Moments zone={zone} day={day} />;

  const size = (candidate: Filter) =>
    all.filter(({ observation }) => matches(candidate, observation.state)).length;
  const row = (entry: Row) => (
    <ObservationRow
      key={entry.index}
      {...entry}
      time={clockAt(day.start, entry.observation.at, zone.timezone)}
      share={lengthOf(entry.observation) / longest}
      single={single}
      canClassify={canClassify}
      canAct={canAct}
      pointed={pointed === entry.index}
      returned={returned === entry.index}
      onPoint={onPoint}
      path={props.pathTo(entry.observation)}
      onOpen={onOpen}
    />
  );
  const grouped = order === 'hour' && day.bands.length > 0;
  return (
    <section className={styles.card} aria-labelledby="scr13-observations" data-part="observations">
      <div className={styles.head}>
        <div>
          <h2 id="scr13-observations">{text('scr13_day.list.title')}</h2>
          <p className={styles.muted}>
            {text(order === 'hour' ? 'scr13_day.list.by_hour' : 'scr13_day.list.by_length')}
          </p>
        </div>
        <div className={styles.progress} data-part="progress">
          <b>
            {counts.registered === 0
              ? text('scr13_day.say.none_to_review')
              : fill('scr13_day.list.reviewed', {
                  reviewed: counts.reviewed,
                  registered: counts.registered,
                })}
          </b>
          {counts.registered > 0 && (
            <span className={styles.meter} aria-hidden="true">
              <span style={{ width: `${String((counts.reviewed / counts.registered) * 100)}%` }} />
            </span>
          )}
        </div>
      </div>
      <div className={styles.tools}>
        <div className={styles.chips} role="group" aria-label={text('scr13_day.list.show')}>
          {FILTERS.filter(
            (candidate) => candidate === 'all' || candidate === 'pending' || size(candidate) > 0,
          ).map((candidate) => (
            <button
              key={candidate}
              type="button"
              aria-pressed={filter === candidate}
              data-filter={candidate}
              onClick={() => {
                props.onFilter(candidate);
              }}
            >
              {text(`scr13_day.list.filter.${candidate}`)} <b>{size(candidate)}</b>
            </button>
          ))}
        </div>
        {!zone.single_occupancy && (
          <div className={styles.segmented} role="group" aria-label={text('scr13_day.list.sort')}>
            {(['hour', 'longest'] as const).map((candidate) => (
              <button
                key={candidate}
                type="button"
                aria-pressed={order === candidate}
                data-order={candidate}
                onClick={() => {
                  props.onOrder(candidate);
                }}
              >
                {text(`scr13_day.list.order.${candidate}`)}
              </button>
            ))}
          </div>
        )}
      </div>
      {rows.length === 0 ? (
        <p data-part="none">
          {text(filter === 'pending' ? 'scr13_day.list.none_pending' : 'scr13_day.list.nothing')}
        </p>
      ) : (
        <ScrollBox
          label={text('scr13_day.list.label')}
          className={rows.length < 5 ? `${styles.list ?? ''} ${styles.short ?? ''}` : styles.list}
          boxRef={box}
          onScroll={report}
        >
          {grouped ? (
            day.bands.map((band) => {
              const own = shown.filter(
                ({ observation }) => observation.at >= band.from && observation.at < band.to,
              );
              if (own.length === 0) return null;
              const pending = own.filter(({ observation }) => observation.state === 'pending');
              const edge = (at: number) => edgeAt(day.start, at, day.minutes, zone.timezone);
              return (
                <section key={band.from} data-part="group">
                  <h3>
                    {edge(band.from)}–{edge(band.to)}
                    <span>
                      {counted('scr13_day.count.observations', own.length)}
                      {filter === 'all' &&
                        pending.length > 0 &&
                        ` · ${counted('scr13_day.count.pending', pending.length)}`}
                    </span>
                  </h3>
                  <ol>{own.map(row)}</ol>
                </section>
              );
            })
          ) : (
            <ol>{shown.map(row)}</ol>
          )}
        </ScrollBox>
      )}
    </section>
  );
}

function ObservationRow({
  index,
  observation,
  time,
  share,
  single,
  canClassify,
  canAct,
  pointed,
  returned,
  path,
  onPoint,
  onOpen,
}: Row & {
  readonly time: string;
  readonly share: number;
  readonly single: boolean;
  readonly canClassify: boolean;
  readonly canAct: boolean;
  readonly pointed: boolean;
  readonly returned: boolean;
  readonly path: string | null;
  readonly onPoint: (observation: number | null) => void;
  readonly onOpen: (observation: MeasuredObservation) => void;
}): ReactNode {
  const state = observation.closed ? text('scr13_day.state.closed') : stateName(observation.state);
  const figure = figureOf(observation, single);
  // Los espacios separan las columnas para quien las oye en vez de verlas.
  const content = (
    <>
      <span className={styles.time}>{time}</span>{' '}
      <span className={styles.length} aria-hidden="true">
        {share > 0 && (
          <span data-state={observation.state} style={{ width: `${String(share * 100)}%` }} />
        )}
      </span>
      <span className={styles.amount} data-part="observation_in_zone">
        {figure.value ?? ''}
        {figure.notes.map((note) => (
          <small key={note} data-part="observation_note">
            {' '}
            {note}
          </small>
        ))}
      </span>{' '}
      <span className={styles.state}>
        <StateIcon state={observation.state} />
        {state}
      </span>{' '}
      <span className={styles.action} data-strong={observation.state === 'pending' && canClassify}>
        {path !== null && (
          <>
            {actionText(observation, { canClassify, canAct })} <span aria-hidden="true">›</span>
          </>
        )}
      </span>
    </>
  );
  const point = {
    onPointerEnter: () => {
      onPoint(index);
    },
    onPointerLeave: () => {
      onPoint(null);
    },
  };
  return (
    <li
      className={styles.row}
      data-index={index}
      data-at={observation.at}
      data-state={observation.state}
      data-pointed={pointed}
      data-returned={returned}
    >
      {path === null ? (
        <div {...point}>{content}</div>
      ) : (
        <Link
          to={path}
          {...point}
          onFocus={() => {
            onPoint(index);
          }}
          onBlur={() => {
            onPoint(null);
          }}
          onClick={(event) => {
            // Abrir en otra pestaña sigue siendo del navegador.
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            onOpen(observation);
          }}
        >
          {content}
        </Link>
      )}
    </li>
  );
}

/** Los momentos medidos de una zona sin observaciones ese día. */
function Moments({
  zone,
  day,
}: {
  readonly zone: MeasuredZone;
  readonly day: MeasuredDay;
}): ReactNode {
  const moments: readonly MeasuredMoment[] = day.moments;
  if (moments.length === 0)
    return (
      <section className={styles.card} aria-labelledby="scr13-observations">
        <h2 id="scr13-observations">{text('scr13_day.list.title')}</h2>
        <p data-part="none">{text('scr13_day.list.none')}</p>
      </section>
    );
  const longest = Math.max(1, ...moments.map((moment) => moment.measured_ms));
  return (
    <section className={styles.card} aria-labelledby="scr13-observations" data-part="moments">
      <h2 id="scr13-observations">{text('scr13_day.list.moments_title')}</h2>
      <p className={styles.muted}>
        {text(
          day.active.length === 0
            ? 'scr13_day.list.moments_inactive'
            : 'scr13_day.list.moments_active',
        )}
      </p>
      <ScrollBox
        label={text('scr13_day.list.moments_label')}
        className={moments.length < 5 ? `${styles.list ?? ''} ${styles.short ?? ''}` : styles.list}
      >
        <ol>
          {moments.map((moment, index) => (
            <li className={styles.row} key={index}>
              <div>
                <span className={styles.time}>
                  {clockAt(day.start, moment.from, zone.timezone)}
                </span>
                <span className={styles.length} aria-hidden="true">
                  <span
                    data-state={moment.state}
                    style={{ width: `${String((moment.measured_ms / longest) * 100)}%` }}
                  />
                </span>
                <span className={styles.amount}>{duration(moment.measured_ms)}</span>
                <span className={styles.state}>
                  <StateIcon state={moment.state} />
                  {stateName(moment.state)}
                </span>
              </div>
            </li>
          ))}
        </ol>
      </ScrollBox>
    </section>
  );
}
