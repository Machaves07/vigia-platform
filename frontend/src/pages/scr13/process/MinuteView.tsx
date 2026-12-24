/**
 * Minuto a minuto de una zona en un día (TASK-625; V3.3), dentro del Día de Métricas: los valores
 * del proceso como línea, cada señal 0/1 como franja y la presencia (total, en marcha y por
 * condición) como barras por minuto. Lo que no llegó es hueco, nunca cero (BR-CTR-52). En una zona
 * unipersonal el rango se alinea a su ventana (BR-LAZ-06) y se dice por qué.
 */
import { formatInTimeZone } from 'date-fns-tz';
import { useState } from 'react';
import { dateText } from '@/components/DateFields/parse';
import { signalName } from '@/pages/scr13/shared/signalName';
import {
  processClock,
  processPort,
  readZoneFacts,
  type MinuteSeries,
  type ZoneFacts,
} from '@/ports/scr13Process';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { ScrollBox } from '@/pages/scr13/shared/ScrollBox';
import { text } from '@/texts';
import { fill, number } from './format';
import { duration } from '@/texts/duration';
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

/** El valor de una barra: el eje de las figuras va en segundos, rotulado «(segundos)». */
function chartSeconds(ms: number): number {
  // eslint-disable-next-line no-restricted-syntax -- A-154: escala numérica del eje de la figura, rotulada «(segundos)»; la tabla usa duration()
  return ms / 1000;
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
  descriptions,
}: {
  readonly series: MinuteSeries;
  readonly range: Range;
  readonly nowMs: number;
  readonly timeZone: string;
  readonly facts: ZoneFacts | null;
  readonly descriptions: ReadonlyMap<string, string>;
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
  // El nombre del catálogo manda y el código va como detalle; sin descripción, el código.
  const nameOf = (code: string) =>
    signalName(facts?.descriptions.get(code) ?? descriptions.get(code) ?? null, code);
  const heading = (code: string) => (
    <>
      {nameOf(code)}
      {nameOf(code) !== code && (
        <>
          {' '}
          <small>{code}</small>
        </>
      )}
    </>
  );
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
          title={nameOf(key)}
          code={key}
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
          title={nameOf(code)}
          code={code}
          segments={segments(list, width, (slot) => signalState(slot, code, width))}
          timeZone={timeZone}
        />
      ))}
      <BarFigure
        title={text('scr13_process.minute.presence')}
        data={chartOf((slot) =>
          slot.point === null ? null : chartSeconds(slot.point.presence_ms),
        )}
      />
      <BarFigure
        title={text('scr13_process.minute.presence_running')}
        data={chartOf((slot) =>
          slot.point === null ? null : chartSeconds(slot.point.presence_running_ms),
        )}
      />
      {conditions.map((id) => (
        <BarFigure
          key={id}
          title={fill('scr13_process.minute.condition', { name: conditionName(id) })}
          data={chartOf((slot) => {
            const found = slot.point?.conditions.find((c) => c.standard_id === id);
            return found === undefined ? 0 : chartSeconds(found.true_ms);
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
        <ScrollBox label={text('scr13_process.minute.table')} className={styles.scroll}>
          <table className={styles.table} data-part="minute_table">
            <caption>{text('scr13_process.minute.table')}</caption>
            <thead>
              <tr>
                <th scope="col">{text('scr13_process.minute.minute')}</th>
                {valueKeys.map((key) => (
                  <th key={key} scope="col">
                    {heading(key)}
                  </th>
                ))}
                <th scope="col">{text('scr13_process.minute.running')}</th>
                {codes.map((code) => (
                  <th key={code} scope="col">
                    {heading(code)}
                  </th>
                ))}
                <th scope="col">{text('scr13_process.minute.presence_column')}</th>
                <th scope="col">{text('scr13_process.minute.presence_running_column')}</th>
                {conditions.map((id) => (
                  <th key={id} scope="col">
                    {fill('scr13_process.minute.condition_column', { name: conditionName(id) })}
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
                              : duration(point.running_ms)}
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
                                  seconds: duration(signal.asserted_ms),
                                })}
                                {signal.changes > 0 &&
                                  ` ${fill('scr13_process.minute.changes', { count: signal.changes })}`}
                              </td>
                            );
                          })}
                          <td>{duration(point.presence_ms)}</td>
                          <td>{duration(point.presence_running_ms)}</td>
                          {conditions.map((id) => {
                            const found = point.conditions.find((c) => c.standard_id === id);
                            return <td key={id}>{duration(found?.true_ms ?? 0)}</td>;
                          })}
                        </>
                      )}
                    </tr>
                  );
                })}
            </tbody>
          </table>
        </ScrollBox>
      )}
    </div>
  );
}

export interface MinuteViewProps {
  readonly zoneId: string;
  readonly zoneName: string;
  /** El día local `aaaa-mm-dd`. */
  readonly day: string;
  readonly timeZone: string;
  /** El ancho de las ventanas si la zona sale agregada (BR-LAZ-06); `null` si va por minuto. */
  readonly windowMinutes: number | null;
  /** Código → descripción de las señales que ya trae el día, si la sesión no lee el catálogo. */
  readonly descriptions: ReadonlyMap<string, string>;
  readonly organizationId: string;
  readonly concession: string | null;
  readonly permissions: readonly string[];
}

/** El minuto a minuto de una zona en un día. Pide sus datos al montarse. */
export function MinuteView({
  zoneId,
  zoneName,
  day: localDate,
  timeZone,
  windowMinutes,
  descriptions,
  organizationId,
  concession,
  permissions,
}: MinuteViewProps) {
  const canCatalog = permissions.includes('catalog.read');
  const facts = useScreenQuery({
    key: screenKey({
      screen: 'scr13',
      operation: 'GET /zones/{zone_id}/catalog',
      scope: organizationId,
      concession,
      params: { zone_id: [zoneId], use: 'process' },
    }),
    policy: policyFor('GET /zones/{zone_id}/catalog'),
    enabled: canCatalog,
    read: ({ signal }) => readZoneFacts([zoneId], signal),
  });
  const zoneFacts = facts.data?.get(zoneId) ?? null;
  const ready = !canCatalog || facts.data !== undefined || facts.error !== null;
  const day = localDay(localDate, timeZone);
  const range = requestRange(day, windowMinutes);
  const from = new Date(range.fromMs).toISOString();
  const to = new Date(range.toMs).toISOString();
  const minutes = useScreenQuery({
    key: screenKey({
      screen: 'scr13',
      operation: 'GET /zones/{zone_id}/minutes',
      scope: organizationId,
      concession,
      params: { zone_id: zoneId, from, to },
    }),
    policy: policyFor('GET /zones/{zone_id}/minutes'),
    // Quien lo monta es el gesto que lo pide: pesa unos megabytes por día.
    enabled: ready,
    read: async ({ signal }) => {
      const data = await processPort.minutes.read(
        { path: { zone_id: zoneId }, query: { from, to } },
        signal,
      );
      if (data.zone_id !== zoneId) throw new Error('Serie de otra zona.');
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
  const stamp = (ms: number) => formatInTimeZone(ms, timeZone, 'dd/MM/yyyy HH:mm');
  return (
    <ProblemOr query={query} route="minutes">
      {minutes.data !== undefined && (
        <>
          <p role="status" data-part="minute_status">
            {fill('scr13_process.minute.status', {
              zone: zoneName,
              day: dateText(localDate),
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
            timeZone={timeZone}
            facts={zoneFacts}
            descriptions={descriptions}
          />
        </>
      )}
    </ProblemOr>
  );
}
