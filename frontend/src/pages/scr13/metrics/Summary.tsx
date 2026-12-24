/**
 * El Resumen: la entrada de Métricas (A-139). Las zonas de cada nodo juntas, porque miden la misma
 * máquina, y cada zona con su tarjeta. Un nodo sin datos ese día no desaparece: se dice al final.
 */
import type { ReactNode } from 'react';
import { Link } from 'react-router';

import type { MeasuredNode, MeasuredObservation } from '@/ports/scr13Measured';
import { isTrialDay, TrialMark } from '@/pages/shared/Trial';
import { ZoneNow, type ZonesNow } from '@/pages/shared/ZoneNow';
import { text } from '@/texts';
import { Card, firstPending, Say, statesOf } from './Day';
import { countsText, ZonesTable } from './Details';
import { counted, fill, percent, share } from './format';
import { duration } from '@/texts/duration';
import { Breakdown, Legend } from './marks';
import { nodeSpeech, silentSpeech, startingZone, type ZoneDay } from './phrases';
import { ZonesChart } from './ZonesChart';
import styles from './metrics.module.css';

export interface NodeDay {
  readonly node: MeasuredNode;
  /** El código del nodo, o `null` si la zona no tiene ninguno asignado. */
  readonly name: string | null;
  /** La planta, si hay zonas sin nodo en más de una. */
  readonly plant: string | null;
  readonly zones: readonly ZoneDay[];
}

/** Lo del coordinador SST en su inicio (A-141). */
interface Home {
  /** Lo que tiene pendiente, de todos los días. */
  readonly guide: string;
  /** El único botón principal, o `null` si no hay por dónde empezar. */
  readonly start: ReactNode;
  readonly tasks: ReactNode;
}

interface Actions {
  readonly home: Home | null;
  /** Si cada zona se está viendo ahora; `null` si no se enseña. */
  readonly now: ZonesNow | null | undefined;
  readonly today: string;
  readonly canClassify: boolean;
  readonly zonePath: (zoneId: string) => string;
  readonly pathTo: (zoneId: string, observation: MeasuredObservation) => string | null;
  readonly onZone: (zoneId: string) => void;
  readonly onOpen: (zoneId: string, observation: MeasuredObservation) => void;
}

const registers = ({ day }: ZoneDay) => day.active.length > 0 || day.observations.length > 0;

function nodeTitle(entry: NodeDay): string {
  if (entry.name !== null) return fill('scr13_day.node', { node: entry.name });
  return entry.plant === null
    ? text('scr13_day.no_node')
    : fill('scr13_day.no_node_in', { plant: entry.plant });
}

function ZoneCard({
  entry,
  heading: Heading,
  zonePath,
  now,
}: {
  readonly entry: ZoneDay;
  readonly now: Actions['now'];
  readonly heading: 'h2' | 'h3';
  readonly zonePath: (zoneId: string) => string;
}): ReactNode {
  const { zone, day, name } = entry;
  const { totals, counts } = day;
  const received = totals.minutes_received > 0;
  const summary = () => {
    if (!received) return text('scr13_day.card.zone_no_data');
    const controlled =
      counts.controlled > 0
        ? ` ${fill('scr13_day.card.also_controlled', { count: counts.controlled })}.`
        : '';
    if (counts.registered > 0)
      return `${counted('scr13_day.count.observations', counts.registered)}: ${countsText(counts)}.${controlled}`;
    return `${text(registers(entry) ? 'scr13_day.card.zone_none' : 'scr13_day.card.zone_inactive')}${controlled}`;
  };
  return (
    <section className={styles.card} aria-labelledby={`scr13-${zone.zone_id}`} data-part="zone">
      <div className={styles.zoneHead}>
        <div>
          <Heading id={`scr13-${zone.zone_id}`}>{name}</Heading>
          {isTrialDay(zone, day.day) && <TrialMark />}
          {zone.standard_es !== null && <p className={styles.muted}>{zone.standard_es}</p>}
          <ZoneNow zoneId={zone.zone_id} now={now} timeZone={zone.timezone} />
        </div>
        <Link
          className={styles.secondary}
          to={zonePath(zone.zone_id)}
          aria-label={fill('scr13_day.card.see_zone', { zone: name })}
        >
          {text('scr13_day.card.see')} ›
        </Link>
      </div>
      {received && (
        <>
          <dl className={styles.pair}>
            <div>
              <dt>{text('scr13_day.card.zone_ratio')}</dt>
              <dd>{percent(totals.exposure_ratio)}</dd>
            </div>
            <div>
              <dt>{text('scr13_day.card.zone_exposure')}</dt>
              <dd>{duration(totals.exposure_ms)}</dd>
            </div>
          </dl>
          <Breakdown totals={totals} />
        </>
      )}
      <p className={styles.zoneNote}>{summary()}</p>
    </section>
  );
}

function NodeSummary({
  entry,
  titled,
  all,
  leads,
  actions,
}: {
  readonly entry: NodeDay;
  /** El primero: con él va lo que el coordinador tiene pendiente. */
  readonly leads: boolean;
  /** ¿Son todas las zonas de la sesión? */
  readonly all: boolean;
  /** Con varios nodos, cada uno lleva su título. */
  readonly titled: boolean;
  readonly actions: Actions;
}): ReactNode {
  const { node, zones } = entry;
  const { today, zonePath, pathTo, onZone, onOpen, home, now } = actions;
  // En su inicio, el coordinador tiene un solo botón principal, el de lo pendiente de todos los días.
  const canClassify = actions.canClassify && home === null;
  const own = leads ? home : null;
  const { totals, counts } = node;
  // Las cifras son de las que mandaron datos; las demás se dicen aparte.
  const heard = zones.filter(({ day }) => day.totals.minutes_received > 0);
  const silent = zones.length - heard.length;
  const several = heard.length > 1;
  const apart = several && node.node_id === null;
  // Sin título de nodo, los de sus zonas suben un nivel.
  const Heading = titled ? 'h3' : 'h2';
  const only = heard[0]?.name ?? '';
  const place = !several
    ? only
    : titled && entry.name !== null
      ? fill('scr13_day.place.node', { node: entry.name })
      : fill(all && silent === 0 ? 'scr13_day.place.zones' : 'scr13_day.place.zones_with_data', {
          count: heard.length,
        });
  const speech = nodeSpeech(node, heard, place, today, canClassify);
  const start = canClassify ? startingZone(zones) : null;
  const first = start === null ? null : firstPending(start);
  const opens = zones.some(({ day }) => day.observations.some((o) => o.finding_state_id !== null));
  return (
    <section
      className={styles.node}
      aria-label={titled ? nodeTitle(entry) : text('scr13_day.all_zones')}
      data-part="node"
    >
      {titled && <h2 className={styles.nodeTitle}>{nodeTitle(entry)}</h2>}
      <Say
        speech={own === null ? speech : { said: speech.said, advice: own.guide }}
        action={own?.start}
        to={start === null || first === null ? null : pathTo(start.zone.zone_id, first)}
        pending={start?.day.counts.pending ?? 0}
        onReview={() => {
          if (start !== null && first !== null) onOpen(start.zone.zone_id, first);
        }}
      />
      <div className={styles.four}>
        <Card
          id="exposure"
          title={
            several
              ? fill('scr13_day.card.exposure_sum', { count: heard.length })
              : text('scr13_day.card.exposure')
          }
          value={duration(totals.exposure_ms)}
        >
          <Breakdown totals={totals} />
        </Card>
        <Card
          id="ratio"
          title={text('scr13_day.card.ratio')}
          value={
            several && totals.exposure_ratio !== null && totals.exposure_ms > 0
              ? fill('scr13_day.card.up_to', { percent: percent(totals.exposure_ratio) })
              : percent(totals.exposure_ratio)
          }
        >
          <p className={styles.muted}>
            {totals.exposure_ratio === null
              ? text(apart ? 'scr13_day.card.no_joint' : 'scr13_day.card.not_running')
              : `${fill('scr13_day.card.of_running', { running: duration(totals.running_ms) })}${
                  several ? ` ${text('scr13_day.card.overlap')}` : ''
                }`}
          </p>
        </Card>
        <Card
          id="observations"
          title={text('scr13_day.card.observations')}
          value={zones.some(registers) ? String(counts.registered) : '—'}
        >
          <p className={styles.muted}>
            {zones.some(registers)
              ? countsText(counts) || text('scr13_day.say.none_to_review')
              : text('scr13_day.card.zones_inactive')}
          </p>
          {counts.controlled > 0 && (
            <p className={styles.muted}>
              {fill('scr13_day.card.also_controlled', { count: counts.controlled })}
            </p>
          )}
        </Card>
        <Card
          id="minutes"
          title={text('scr13_day.card.minutes')}
          value={share(totals.minutes_received, totals.minutes_expected)}
        >
          <p className={styles.muted}>
            {text(
              totals.minutes_received < totals.minutes_expected
                ? 'scr13_day.card.unknown'
                : 'scr13_day.card.no_cuts',
            )}
          </p>
          {silent > 0 && (
            <p className={styles.muted} data-part="silent_zones">
              {counted('scr13_day.card.silent', silent)}
            </p>
          )}
        </Card>
      </div>
      <div className={styles.zoneCards}>
        {zones.map((zone) => (
          <ZoneCard
            key={zone.zone.zone_id}
            entry={zone}
            heading={Heading}
            zonePath={zonePath}
            now={now}
          />
        ))}
      </div>
      {own?.tasks}
      <section className={styles.card} data-part="zones_chart">
        <div className={styles.head}>
          <div>
            <Heading>{counted('scr13_day.chart.zones_title', zones.length)}</Heading>
            <p className={styles.muted}>{text('scr13_day.chart.zones_hint')}</p>
          </div>
          <Legend states={statesOf(zones)} />
        </div>
        <ZonesChart zones={zones} onZone={onZone} onOpen={opens ? onOpen : undefined} />
      </section>
      <ZonesTable zones={zones} />
    </section>
  );
}

export function Summary({
  nodes,
  ...actions
}: { readonly nodes: readonly NodeDay[] } & Actions): ReactNode {
  const measured = nodes.filter(({ zones }) =>
    zones.some(({ day }) => day.totals.minutes_received > 0),
  );
  const silent = nodes.filter((entry) => !measured.includes(entry));
  const { home, now } = actions;
  const quiet = silentSpeech(
    nodes.flatMap(({ zones }) => zones),
    actions.today,
  );
  return (
    <>
      {measured.length === 0 && (
        <>
          <Say
            speech={
              home === null
                ? quiet
                : { said: quiet.said, advice: `${quiet.advice ?? ''} ${home.guide}` }
            }
            action={home?.start}
          />
          {home?.tasks}
        </>
      )}
      {measured.map((entry, index) => (
        <NodeSummary
          key={entry.node.node_id ?? entry.node.zone_ids[0]}
          entry={entry}
          leads={index === 0}
          titled={measured.length > 1}
          all={silent.length === 0}
          actions={actions}
        />
      ))}
      {silent.length > 0 && (
        <section className={styles.card} aria-labelledby="scr13-silent" data-part="silent">
          <h2 id="scr13-silent">{text('scr13_day.empty.title')}</h2>
          <p className={styles.muted}>{text('scr13_day.empty.hint')}</p>
          <ul className={styles.silent}>
            {silent.flatMap((entry) =>
              entry.zones.map(({ zone, name }) => (
                <li key={zone.zone_id}>
                  <span>
                    {name}
                    <small>
                      {entry.name === null ? text('scr13_day.without_node') : nodeTitle(entry)}
                    </small>
                    <ZoneNow zoneId={zone.zone_id} now={now} timeZone={zone.timezone} />
                  </span>
                  <Link
                    className={styles.secondary}
                    to={actions.zonePath(zone.zone_id)}
                    aria-label={fill('scr13_day.card.see_zone', { zone: name })}
                  >
                    {text('scr13_day.card.see')} ›
                  </Link>
                </li>
              )),
            )}
          </ul>
        </section>
      )}
    </>
  );
}
