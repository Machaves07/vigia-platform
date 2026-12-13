/**
 * Minuto a minuto de una zona (TASK-625; V3.3): un día de la planta como máximo, con los valores
 * del proceso como línea, cada señal 0/1 como franja y la presencia (total, en marcha y por
 * condición) como barras por minuto. Lo que no llegó es hueco, nunca cero (BR-CTR-52). En una zona
 * unipersonal el rango se alinea a su ventana (BR-LAZ-06) y se dice por qué.
 */
import { formatInTimeZone } from 'date-fns-tz';
import { useState } from 'react';
import { ZoneOptions } from '@/components/AreaFilter/AreaFilter';
import { DateInput } from '@/components/DateFields/DateFields';
import { dateText } from '@/components/DateFields/parse';
import {
  processClock,
  processPort,
  readZoneFacts,
  type MinuteSeries,
  type ProcessPlant,
  type ZoneFacts,
} from '@/ports/scr13Process';
import { ScreenState } from '@/pages/shared/ScreenState';
import { validTimeZone } from '@/pages/shared/timeZone';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { text } from '@/texts';
import { fill, number, seconds } from './format';
import {
  BarFigure,
  LineFigure,
  Strip,
  StripLegend,
  stateText,
  type ChartPoint,
} from './MinuteCharts';
import { ProblemOr, type QueryState } from './Problem';
import {
  clock,
  gaps,
  localDay,
  requestRange,
  segments,
  signalCodes,
  signalState,
  slots as slotsOf,
  type Range,
  type Slot,
  type StripState,
} from './series';
import styles from './process.module.css';

const MINUTE_MS = 60_000;

export interface ScopeProps {
  readonly plants: readonly ProcessPlant[];
  readonly organizationId: string;
  readonly concession: string | null;
  readonly permissions: readonly string[];
}

/**
 * La marcha de una casilla. `running_ms` también queda corto cuando falta un trozo de lectura: si la
 * serie trae la señal de energía del catálogo, es ella la que dice si hubo un cambio. Con esa señal
 * sin ninguna lectura válida, un cero no es una parada: no se sabe.
 */
function runningState(slot: Slot, width: number, energyCode: string | null): StripState {
  if (slot.point === null) return slot.future ? 'future' : 'no_data';
  if (slot.point.running_ms >= width * MINUTE_MS) return 'asserted';
  const energy = slot.point.signals.some((signal) => signal.signal_code === energyCode);
  if (energyCode !== null && energy) return signalState(slot, energyCode, width);
  if (slot.point.running_ms > 0) return 'changing';
  return energyCode === null ? 'deasserted' : 'no_data';
}

/** La serie dibujada: valores, franjas, presencia y su tabla equivalente. */
function MinuteSeriesView({
  series,
  range,
  nowMs,
  timeZone,
  facts,
}: {
  readonly series: MinuteSeries;
  readonly range: Range;
  readonly nowMs: number;
  readonly timeZone: string;
  readonly facts: ZoneFacts | null;
}) {
  const [table, setTable] = useState(false);
  const width = series.aggregation_minutes;
  const list = slotsOf(series, range, nowMs);
  const holes = gaps(list, width);
  const x = (slot: Slot) => clock(slot.startMs, timeZone);
  const valueKeys = [
    ...new Set(series.points.flatMap((point) => Object.keys(point.values))),
  ].sort();
  const codes = signalCodes(series.points, facts?.guardCodes);
  const conditions = [
    ...new Set(series.points.flatMap((point) => point.conditions.map((c) => c.standard_id))),
  ].sort();
  const conditionName = (id: string) =>
    facts?.standards.get(id) ?? text('scr13_process.minute.condition_unnamed');
  const chartOf = (pick: (slot: Slot) => number | null | undefined): ChartPoint[] =>
    list.map((slot) => ({ x: x(slot), value: slot.point === null ? null : (pick(slot) ?? null) }));
  const threshold = facts?.runningThreshold ?? null;
  return (
    <div className={styles.section}>
      {series.minutes_received < series.minutes_expected && (
        <p className={styles.notice} data-part="partial">
          {fill('scr13_process.minute.partial', {
            received: series.minutes_received,
            expected: series.minutes_expected,
          })}
        </p>
      )}
      <section aria-label={text('scr13_process.minute.gaps')} data-part="gaps">
        <h3>{text('scr13_process.minute.gaps')}</h3>
        {holes.length === 0 ? (
          <p>{text('scr13_process.minute.no_gaps')}</p>
        ) : (
          <ul>
            {holes.map((gap) => (
              <li key={gap.fromMs} data-part="gap" data-minutes={gap.minutes}>
                {fill('scr13_process.minute.gap', {
                  from: clock(gap.fromMs, timeZone),
                  to: clock(gap.toMs, timeZone),
                  minutes: gap.minutes,
                })}
              </li>
            ))}
          </ul>
        )}
      </section>
      {threshold === null ? (
        <p>{text('scr13_process.minute.threshold_unknown')}</p>
      ) : (
        <p data-part="threshold">
          {fill('scr13_process.minute.threshold', { value: threshold.value, unit: threshold.unit })}
        </p>
      )}
      {valueKeys.map((key) => (
        <LineFigure
          key={key}
          title={key}
          data={chartOf((slot) => slot.point?.values[key])}
          threshold={
            threshold !== null && key === threshold.variable
              ? {
                  value: threshold.value,
                  label: fill('scr13_process.minute.threshold', {
                    value: threshold.value,
                    unit: threshold.unit,
                  }),
                }
              : null
          }
        />
      ))}
      <h3>{text('scr13_process.minute.strips')}</h3>
      <StripLegend />
      <Strip
        title={text('scr13_process.minute.running')}
        segments={segments(list, width, (slot) =>
          runningState(slot, width, facts?.energyCode ?? null),
        )}
        timeZone={timeZone}
      />
      {codes.map((code) => (
        <Strip
          key={code}
          title={code}
          segments={segments(list, width, (slot) => signalState(slot, code, width))}
          timeZone={timeZone}
        />
      ))}
      <BarFigure
        title={text('scr13_process.minute.presence')}
        data={chartOf((slot) => (slot.point === null ? null : slot.point.presence_ms / 1000))}
      />
      <BarFigure
        title={text('scr13_process.minute.presence_running')}
        data={chartOf((slot) =>
          slot.point === null ? null : slot.point.presence_running_ms / 1000,
        )}
      />
      {conditions.map((id) => (
        <BarFigure
          key={id}
          title={fill('scr13_process.minute.condition', { name: conditionName(id) })}
          data={chartOf((slot) => {
            const found = slot.point?.conditions.find((c) => c.standard_id === id);
            return found === undefined ? 0 : found.true_ms / 1000;
          })}
        />
      ))}
      <button
        type="button"
        aria-expanded={table}
        onClick={() => {
          setTable((open) => !open);
        }}
      >
        {text(table ? 'scr13_process.minute.hide_table' : 'scr13_process.minute.show_table')}
      </button>
      {table && (
        <table className={styles.table} data-part="minute_table">
          <caption>{text('scr13_process.minute.table')}</caption>
          <thead>
            <tr>
              <th scope="col">{text('scr13_process.minute.minute')}</th>
              {valueKeys.map((key) => (
                <th key={key} scope="col">
                  {key}
                </th>
              ))}
              <th scope="col">{text('scr13_process.minute.running')}</th>
              {codes.map((code) => (
                <th key={code} scope="col">
                  {code}
                </th>
              ))}
              <th scope="col">{text('scr13_process.minute.presence')}</th>
              <th scope="col">{text('scr13_process.minute.presence_running')}</th>
              {conditions.map((id) => (
                <th key={id} scope="col">
                  {fill('scr13_process.minute.condition', { name: conditionName(id) })}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {list
              .filter((slot) => !slot.future)
              .map((slot) => {
                const point = slot.point;
                const span = 3 + valueKeys.length + codes.length + conditions.length;
                return (
                  <tr key={slot.startMs} data-state={point === null ? 'no_data' : 'received'}>
                    <th scope="row">{x(slot)}</th>
                    {point === null ? (
                      <td colSpan={span}>{text('scr13_process.minute.no_data')}</td>
                    ) : (
                      <>
                        {valueKeys.map((key) => {
                          const value = point.values[key];
                          return (
                            <td key={key}>
                              {value === undefined
                                ? text('scr13_process.minute.no_data')
                                : number(value)}
                            </td>
                          );
                        })}
                        <td>
                          {runningState(slot, width, facts?.energyCode ?? null) === 'no_data'
                            ? text('scr13_process.minute.no_data')
                            : fill('scr13_process.minute.seconds', {
                                value: seconds(point.running_ms),
                              })}
                        </td>
                        {codes.map((code) => {
                          const signal = point.signals.find((s) => s.signal_code === code);
                          if (signal === undefined)
                            return <td key={code}>{text('scr13_process.minute.no_data')}</td>;
                          const state = signalState(slot, code, width);
                          return (
                            <td key={code}>
                              {fill('scr13_process.minute.signal_cell', {
                                value: stateText(state),
                                seconds: seconds(signal.asserted_ms),
                              })}
                              {signal.changes > 0 &&
                                ` ${fill('scr13_process.minute.changes', { count: signal.changes })}`}
                            </td>
                          );
                        })}
                        <td>{seconds(point.presence_ms)}</td>
                        <td>{seconds(point.presence_running_ms)}</td>
                        {conditions.map((id) => {
                          const found = point.conditions.find((c) => c.standard_id === id);
                          return <td key={id}>{seconds(found?.true_ms ?? 0)}</td>;
                        })}
                      </>
                    )}
                  </tr>
                );
              })}
          </tbody>
        </table>
      )}
    </div>
  );
}

interface Applied {
  readonly zoneId: string;
  readonly day: string;
  readonly revision: number;
}

function Results({
  applied,
  plant,
  zoneName,
  scope,
}: {
  readonly applied: Applied;
  readonly plant: ProcessPlant;
  readonly zoneName: string;
  readonly scope: ScopeProps;
}) {
  const canCatalog = scope.permissions.includes('catalog.read');
  const facts = useScreenQuery({
    key: screenKey({
      screen: 'scr13',
      operation: 'GET /zones/{zone_id}/catalog',
      scope: scope.organizationId,
      concession: scope.concession,
      params: { zone_id: [applied.zoneId], use: 'process' },
    }),
    policy: policyFor('GET /zones/{zone_id}/catalog'),
    enabled: canCatalog,
    read: ({ signal }) => readZoneFacts([applied.zoneId], signal),
  });
  const zoneFacts = facts.data?.get(applied.zoneId) ?? null;
  const ready = !canCatalog || facts.data !== undefined || facts.error !== null;
  const day = localDay(applied.day, plant.timezone);
  const range = requestRange(
    day,
    zoneFacts?.singleOccupancy === true ? zoneFacts.windowMinutes : null,
  );
  const from = new Date(range.fromMs).toISOString();
  const to = new Date(range.toMs).toISOString();
  const minutes = useScreenQuery({
    key: screenKey({
      screen: 'scr13',
      operation: 'GET /zones/{zone_id}/minutes',
      scope: scope.organizationId,
      concession: scope.concession,
      params: { zone_id: applied.zoneId, from, to, revision: applied.revision },
    }),
    policy: policyFor('GET /zones/{zone_id}/minutes'),
    enabled: ready,
    read: async ({ signal }) => {
      const data = await processPort.minutes.read(
        { path: { zone_id: applied.zoneId }, query: { from, to } },
        signal,
      );
      if (data.zone_id !== applied.zoneId) throw new Error('Serie de otra zona.');
      if (!Number.isInteger(data.aggregation_minutes) || data.aggregation_minutes <= 0)
        throw new Error('Serie con una ventana no válida.');
      if (
        data.points.some((point) => {
          const at = Date.parse(point.minute);
          return !(at >= range.fromMs && at < range.toMs);
        })
      )
        throw new Error('Serie fuera del rango pedido.');
      return data;
    },
  });
  const query: QueryState = ready ? minutes : { ...minutes, status: 'pending', isFetching: true };
  const aligned = range.fromMs !== day.fromMs || range.toMs !== day.toMs;
  const stamp = (ms: number) => formatInTimeZone(ms, plant.timezone, 'dd/MM/yyyy HH:mm');
  return (
    <ProblemOr query={query} route="minutes">
      {minutes.data !== undefined && (
        <>
          <p role="status" data-part="minute_status">
            {fill('scr13_process.minute.status', {
              zone: zoneName,
              day: dateText(applied.day),
              received: minutes.data.minutes_received,
              expected: minutes.data.minutes_expected,
            })}
          </p>
          {minutes.data.single_occupancy && (
            <p className={styles.notice} data-part="single_occupancy">
              {fill('scr13_process.minute.single', {
                minutes: minutes.data.aggregation_minutes,
              })}
            </p>
          )}
          {aligned && (
            <p data-part="aligned">
              {fill('scr13_process.minute.aligned', {
                from: stamp(range.fromMs),
                to: stamp(range.toMs),
              })}
            </p>
          )}
          <MinuteSeriesView
            series={minutes.data}
            range={range}
            nowMs={processClock().now()}
            timeZone={plant.timezone}
            facts={zoneFacts}
          />
        </>
      )}
    </ProblemOr>
  );
}

export function MinuteView(scope: ScopeProps) {
  const { plants } = scope;
  const [zoneId, setZoneId] = useState('');
  const firstZone = plants.find((plant) => plant.zones.length > 0);
  const firstZoneTz = firstZone?.timezone;
  const defaultZone = validTimeZone(firstZoneTz) ? firstZoneTz : 'UTC';
  const today = formatInTimeZone(processClock().now(), defaultZone, 'yyyy-MM-dd');
  const [day, setDay] = useState(today);
  const [applied, setApplied] = useState<Applied | null>(null);
  const plant = plants.find((entry) =>
    entry.zones.some((zone) => zone.zone_id === applied?.zoneId),
  );
  const zoneName =
    plant?.zones.find((zone) => zone.zone_id === applied?.zoneId)?.name ??
    text('scr13_process.zone');
  return (
    <section className={styles.section} aria-labelledby="scr13-process-minute">
      <h2 id="scr13-process-minute">{text('scr13_process.minute.title')}</h2>
      <form
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (zoneId === '' || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return;
          setApplied({ zoneId, day, revision: (applied?.revision ?? 0) + 1 });
        }}
      >
        <label>
          {text('scr13_process.zone')}
          <select
            name="minute_zone"
            required
            value={zoneId}
            onChange={(event) => {
              setZoneId(event.target.value);
              setApplied(null);
            }}
          >
            <option value="">{text('scr13_process.choose_zone')}</option>
            <ZoneOptions plants={plants} />
          </select>
        </label>
        <label>
          {text('scr13_process.day')}
          <DateInput
            name="minute_day"
            required
            value={day}
            onChange={(value) => {
              setDay(value);
              setApplied(null);
            }}
          />
        </label>
        <button type="submit">{text('scr13_process.minute.consult')}</button>
      </form>
      {applied === null || plant === undefined ? (
        <p>{text('scr13_process.minute.not_requested')}</p>
      ) : !validTimeZone(plant.timezone) ? (
        <ScreenState state="error" />
      ) : (
        <Results
          key={`${applied.zoneId}:${applied.day}:${String(applied.revision)}`}
          applied={applied}
          plant={plant}
          zoneName={zoneName}
          scope={scope}
        />
      )}
    </section>
  );
}
