/** El día de una zona (A-139): la frase, las cifras, el gráfico con su lista y lo que hay que saber. */
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router';

import { Angelia } from '@/components/Angelia/Angelia';
import type { MeasuredObservation, MinuteState } from '@/ports/scr13Measured';
import { text } from '@/texts';
import { DayChart, type Span } from './DayChart';
import { countsText, DayTables, missing, Notes } from './Details';
import { figureOf } from '@/pages/shared/inZone';
import { duration } from '@/texts/duration';
import { clockAt, counted, fill, share } from './format';
import { InZoneCard, RatioCard } from './InZoneCards';
import { InZoneHours } from './InZoneHours';
import type { Filter, Order, Place } from './location';
import { Legend, stateName, STATES } from './marks';
import { Minutes, type MinutesProps } from './Minutes';
import { ObservationList } from './ObservationList';
import { zoneSpeech, type Speech, type ZoneDay } from './phrases';
import styles from './metrics.module.css';

const MINUTE = 60_000;

/** AngeLIA dice lo importante, aconseja y ofrece un solo botón. */
export function Say({
  speech,
  to,
  pending,
  onReview,
  action,
}: {
  readonly speech: Speech;
  /** Otro botón principal en lugar del de revisar (el inicio del coordinador). */
  readonly action?: ReactNode;
  /** La primera por revisar, si la hay y la sesión puede clasificar. */
  readonly to?: string | null;
  readonly pending?: number;
  readonly onReview?: () => void;
}): ReactNode {
  return (
    <div
      className={styles.say}
      role="group"
      aria-label={text('scr13_day.say.label')}
      data-part="say"
    >
      <Angelia gesture="observes" />
      <p>
        <span>{speech.said}</span>
        {speech.advice !== null && <small>{speech.advice}</small>}
      </p>
      {action}
      {to != null && pending !== undefined && pending > 0 && (
        <Link
          className={styles.primary}
          to={to}
          data-part="review"
          onClick={(event) => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            onReview?.();
          }}
        >
          {counted('scr13_day.review', pending)} ›
        </Link>
      )}
    </div>
  );
}

export function Card({
  id,
  title,
  value,
  children,
}: {
  readonly id: string;
  readonly title: string;
  readonly value: string;
  readonly children?: ReactNode;
}): ReactNode {
  return (
    <div className={styles.card} role="group" aria-label={title} data-card={id}>
      <p className={styles.cardTitle}>{title}</p>
      <p className={styles.value}>{value}</p>
      {children}
    </div>
  );
}

/** La primera observación por revisar, en orden de hora. */
export function firstPending({ day }: ZoneDay): MeasuredObservation | null {
  return day.observations.find((each) => each.state === 'pending') ?? null;
}

/** La observación más larga por su tiempo en zona; en una zona unipersonal, ninguna (R-EXP-9). */
function longestObservation(entry: ZoneDay): MeasuredObservation | undefined {
  if (entry.zone.single_occupancy) return undefined;
  return entry.day.observations.reduce<MeasuredObservation | undefined>((best, each) => {
    const ms = each.time_in_zone_ms ?? null;
    if (ms === null) return best;
    return best === undefined || ms > (best.time_in_zone_ms ?? 0) ? each : best;
  }, undefined);
}

function Cards({ entry }: { readonly entry: ZoneDay }): ReactNode {
  const { zone, day } = entry;
  const { totals, counts } = day;
  const received = totals.minutes_received > 0;
  const registers = day.observations.length > 0 || (received && day.active.length > 0);
  const longest = longestObservation(entry);
  const cuts = missing(totals);
  return (
    <div className={styles.five}>
      <InZoneCard inZone={day.in_zone} seenMs={totals.seen_running_ms} silent={!received} />
      <RatioCard inZone={day.in_zone} silent={!received} />
      <Card
        id="observations"
        title={text('scr13_day.card.observations')}
        value={registers ? String(counts.registered) : '—'}
      >
        <p className={styles.muted}>
          {registers
            ? countsText(counts) || text('scr13_day.say.none_to_review')
            : text(received ? 'scr13_day.card.inactive' : 'scr13_day.no_data')}
        </p>
        {counts.controlled > 0 && (
          <p className={styles.muted}>
            {fill('scr13_day.card.also_controlled', { count: counts.controlled })}
          </p>
        )}
      </Card>
      <Card
        id="longest"
        title={text('scr13_day.card.longest')}
        value={longest === undefined ? '—' : (figureOf(longest, false).value ?? '—')}
      >
        <p className={styles.muted}>
          {longest === undefined
            ? zone.single_occupancy
              ? text('common.in_zone.single')
              : text(received ? 'scr13_day.card.no_longest' : 'scr13_day.no_data')
            : fill('scr13_day.card.longest_at', {
                time: clockAt(day.start, longest.at, zone.timezone),
                state: stateName(longest.state).toLocaleLowerCase('es-CO'),
              })}
        </p>
      </Card>
      <Card
        id="minutes"
        title={text('scr13_day.card.minutes')}
        value={share(totals.minutes_received, totals.minutes_expected)}
      >
        <p className={styles.muted}>
          {cuts === 0
            ? text(
                totals.minutes_expected === 0
                  ? 'scr13_day.card.not_expected'
                  : 'scr13_day.card.no_cuts',
              )
            : day.gaps.length === 0
              ? fill('scr13_day.card.missing', { missing: duration(cuts * MINUTE) })
              : counted('scr13_day.card.cuts', day.gaps.length, {
                  missing: duration(cuts * MINUTE),
                })}
        </p>
      </Card>
    </div>
  );
}

/** Los estados que dibuja el gráfico del día. */
export function statesOf(entries: readonly ZoneDay[]): readonly MinuteState[] {
  const found = new Set(
    entries.flatMap(({ day }) => [
      ...day.presence.map((point) => point.state),
      ...day.observations.map((each) => each.state),
    ]),
  );
  return STATES.filter((state) => found.has(state));
}

export function Day({
  entry,
  today,
  place,
  canClassify,
  session,
  pathTo,
  onFilter,
  onOrder,
  onOpen,
}: {
  readonly entry: ZoneDay;
  readonly today: string;
  readonly place: Place;
  readonly canClassify: boolean;
  readonly session: Omit<MinutesProps, 'entry'>;
  readonly onFilter: (filter: Filter) => void;
  readonly onOrder: (order: Order) => void;
  /** La dirección de una observación, o `null` si la sesión no puede abrirla. */
  readonly pathTo: (observation: MeasuredObservation) => string | null;
  readonly onOpen: (observation: MeasuredObservation) => void;
}): ReactNode {
  const { zone, day } = entry;
  const [fromChart, setFromChart] = useState<number | null>(null);
  const [fromList, setFromList] = useState<number | null>(null);
  const [visible, setVisible] = useState<Span | null>(null);
  const showVisible = useCallback((next: Span | null) => {
    setVisible((last) => (last?.[0] === next?.[0] && last?.[1] === next?.[1] ? last : next));
  }, []);
  const graph = useRef<HTMLElement>(null);
  const index = day.observations.findIndex(
    (each) => each.finding_state_id !== null && each.finding_state_id === place.observation,
  );
  const returned = index === -1 ? null : index;
  // Al volver de una observación, el gráfico y su lista quedan juntos a la vista.
  useEffect(() => {
    if (returned !== null) graph.current?.scrollIntoView({ block: 'start' });
  }, [returned]);
  const opens = day.observations.some((each) => each.finding_state_id !== null);
  const first = canClassify ? firstPending(entry) : null;
  // Sin ninguna por revisar, lo que sigue son las confirmadas que aún no tienen acción.
  const bare = day.observations.filter(
    (each) =>
      each.finding_state_id !== null &&
      each.state === 'confirmed' &&
      each.lifecycle_state === 'open',
  );
  const toAct =
    first === null && session.permissions.includes('actions.manage') ? (bare[0] ?? null) : null;
  const actPath = toAct === null ? null : pathTo(toAct);
  return (
    <>
      <Say
        speech={zoneSpeech(entry, today, canClassify)}
        to={first === null ? null : pathTo(first)}
        pending={day.counts.pending}
        action={
          toAct === null || actPath === null ? null : (
            <Link
              className={styles.primary}
              to={actPath}
              data-part="act"
              onClick={(event) => {
                if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                event.preventDefault();
                onOpen(toAct);
              }}
            >
              {counted('scr13_steps.day.action', bare.length)} ›
            </Link>
          )
        }
        onReview={() => {
          if (first !== null) onOpen(first);
        }}
      />
      <Cards entry={entry} />
      <InZoneHours entry={entry} />
      <section
        className={styles.card}
        aria-labelledby="scr13-chart"
        ref={graph}
        data-part="day_chart"
      >
        <div className={styles.head}>
          <div>
            <h2 id="scr13-chart">{text('scr13_day.chart.title')}</h2>
            {opens && <p className={styles.muted}>{text('scr13_day.chart.hint')}</p>}
          </div>
          <Legend states={statesOf([entry])} />
        </div>
        <DayChart
          zone={zone}
          day={day}
          marked={fromList ?? returned}
          visible={visible}
          onPoint={setFromChart}
          onOpen={opens ? onOpen : undefined}
        />
      </section>
      <ObservationList
        zone={zone}
        day={day}
        filter={place.filter}
        order={place.order}
        canClassify={canClassify}
        canAct={session.permissions.includes('actions.manage')}
        pointed={fromChart}
        returned={returned}
        onFilter={onFilter}
        onOrder={onOrder}
        onPoint={setFromList}
        onVisible={showVisible}
        pathTo={pathTo}
        onOpen={onOpen}
      />
      <Notes entry={entry} />
      <Minutes entry={entry} {...session} />
      <DayTables entry={entry} />
    </>
  );
}
