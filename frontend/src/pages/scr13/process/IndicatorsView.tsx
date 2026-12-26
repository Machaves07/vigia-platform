/**
 * Indicadores por turno, día y mes (TASK-625; V3.3 y V3.10) de la organización, una planta, un
 * área (con el `AreaFilter` de TASK-622) o una zona, con el desglose del nivel inferior que da el
 * servidor. La tabla muestra los valores de la API sin recalcularlos (solo los pinta el único
 * formateador de duraciones); una disponibilidad `null` es «sin marcha en el periodo», nunca 0 %.
 * Los turnos son franjas horarias, nunca un nombre (BR-LAZ-122); en una zona unipersonal no se
 * ofrece agrupar por turno.
 *
 * **La exposición** (A-154, E7) es `in_zone`: el tiempo en zona de la serie única, la misma del
 * indicador mensual y de Métricas. Lo que suma (`counted_ms`), con lo por revisar dicho aparte; el
 * riesgo controlado en su columna, que nunca suma (D3); «No calculable» sin señal dura (nunca 0,
 * D11), «Sin dato» si faltó un insumo, «en curso, hasta ahora» (D9) y «suma de las zonas»
 * (R-EXP-10). Al lado, con su nombre, la presencia en marcha con todo lo visto (A-139), que es otra
 * cifra. El gráfico es la exposición; los periodos sin cifra no salen en él y se dice.
 */
import { formatInTimeZone } from 'date-fns-tz';
import { useState } from 'react';
import {
  AreaFilter,
  ZoneOptions,
  zonesOfArea,
  type AreaPlant,
} from '@/components/AreaFilter/AreaFilter';
import { DateInput } from '@/components/DateFields/DateFields';
import { dateText, monthText } from '@/components/DateFields/parse';
import { MetricsChart } from '@/components/MetricsChart/MetricsChart';
import { longDay } from '@/pages/shared/longDay';
import { validTimeZone } from '@/pages/shared/timeZone';
import { TrialNote, trialUntil } from '@/pages/shared/Trial';
import { useZoneStanding } from '@/pages/shared/useZoneStanding';
import {
  processClock,
  processPort,
  readZoneFacts,
  type GroupBy,
  type IndicatorGroup,
  type IndicatorLevel,
  type Indicators,
  type ProcessPlant,
  type Totals,
  type ZoneFacts,
} from '@/ports/scr13Process';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { ScrollBox } from '@/pages/scr13/shared/ScrollBox';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { fill, number, percent } from './format';
import { duration } from '@/texts/duration';
import { InZoneCell } from './InZoneCell';
import { ProblemOr } from './Problem';
import { signalCodes } from './series';
import styles from './process.module.css';

const LEVELS: readonly IndicatorLevel[] = ['organization', 'plant', 'area', 'zone'];
const GROUPS: readonly GroupBy[] = ['shift', 'day', 'month'];
/** Franja horaria «06:00-14:00»: lo único que se muestra de un turno. */
const SHIFT_LABEL = /^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const MONTH = /^\d{4}-\d{2}$/;

interface ScopeProps {
  readonly plants: readonly ProcessPlant[];
  readonly organizationId: string;
  readonly concession: string | null;
  readonly permissions: readonly string[];
}

export interface IndicatorsProps extends ScopeProps {
  /** La zona con la que se llega (de la dirección de Métricas), ya elegida; `null`, ninguna. */
  readonly initialZone: string | null;
  /** La organización de la jerarquía autorizada (la del cliente bajo concesión). */
  readonly organizationTarget: string;
  readonly organizationName: string;
}

interface Applied {
  readonly level: IndicatorLevel;
  readonly id: string;
  readonly groupBy: GroupBy;
  readonly from: string;
  readonly to: string;
  readonly revision: number;
}

/**
 * Nombres de la jerarquía por identificador (organización, plantas, áreas y zonas). `areas` es
 * opcional en la respuesta (`default: []`): una planta sin la lista no tiene áreas, no es un fallo.
 */
function namesOf(plants: readonly AreaPlant[], organizationId: string, organizationName: string) {
  const names = new Map<string, string>([[organizationId, organizationName]]);
  const several = plants.length > 1;
  for (const plant of plants) {
    names.set(plant.plant_id, plant.name);
    for (const area of plant.areas ?? [])
      names.set(area.area_id, several ? `${plant.name} · ${area.name}` : area.name);
    for (const zone of plant.zones) names.set(zone.zone_id, zone.name);
  }
  return names;
}

function groupLabel(group: IndicatorGroup, groupBy: GroupBy): string {
  if (groupBy === 'month') return MONTH.test(group.period) ? monthText(group.period) : '';
  const day = DAY.test(group.period) ? dateText(group.period) : '';
  if (groupBy === 'day') return day;
  const band =
    group.shift_label !== null && SHIFT_LABEL.test(group.shift_label)
      ? group.shift_label
      : text('scr13_process.indicators.shift_invalid');
  return `${day} · ${band}`;
}

function TotalsCells({
  totals,
  codes,
  conditions,
}: {
  readonly totals: Totals;
  readonly codes: readonly string[];
  readonly conditions: readonly string[];
}) {
  const partial = totals.minutes_received < totals.minutes_expected;
  return (
    <>
      <td>
        {fill('scr13_process.indicators.minutes_value', {
          received: totals.minutes_received,
          expected: totals.minutes_expected,
        })}
        {partial && (
          <p data-part="partial">
            {fill('scr13_process.indicators.partial', {
              received: totals.minutes_received,
              expected: totals.minutes_expected,
            })}
          </p>
        )}
      </td>
      <InZoneCell figures={totals.in_zone} />
      <td data-part="controlled">
        {totals.in_zone.controlled_ms === null
          ? text('common.duration_unavailable')
          : duration(totals.in_zone.controlled_ms)}
      </td>
      <td data-part="seen_running">{duration(totals.seen_running_ms)}</td>
      {codes.map((code) => {
        const signal = totals.signals.find((entry) => entry.signal_code === code);
        return (
          <td key={code} data-part="availability" data-signal={code}>
            {signal === undefined
              ? text('scr13_process.indicators.not_applicable')
              : signal.availability === null
                ? text('scr13_process.indicators.no_running')
                : percent(signal.availability)}
          </td>
        );
      })}
      {codes.map((code) => {
        const signal = totals.signals.find((entry) => entry.signal_code === code);
        return (
          <td key={code} data-part="deasserts" data-signal={code}>
            {signal === undefined
              ? text('scr13_process.indicators.not_applicable')
              : number(signal.deasserts_while_running)}
          </td>
        );
      })}
      {conditions.map((id) => {
        const condition = totals.conditions.find((entry) => entry.standard_id === id);
        return (
          <td key={id} data-part="entries" data-standard={id}>
            {condition === undefined
              ? text('scr13_process.indicators.not_applicable')
              : number(condition.entries)}
          </td>
        );
      })}
    </>
  );
}

function IndicatorsTable({
  data,
  names,
  facts,
}: {
  readonly data: Indicators;
  readonly names: ReadonlyMap<string, string>;
  readonly facts: ReadonlyMap<string, ZoneFacts>;
}) {
  const guards = new Set([...facts.values()].flatMap((fact) => [...fact.guardCodes]));
  const all = data.groups.flatMap((group) => [group.totals, ...group.parts.map((p) => p.totals)]);
  const codes = signalCodes(all, guards);
  const conditions = [
    ...new Set(all.flatMap((t) => t.conditions.map((c) => c.standard_id))),
  ].sort();
  const standards = new Map([...facts.values()].flatMap((fact) => [...fact.standards]));
  const conditionName = (id: string) =>
    standards.get(id) ?? text('scr13_process.minute.condition_unnamed');
  const name = (id: string) => names.get(id) ?? text('scr13_process.unknown_part');
  const total = name(data.id);
  // El gráfico es la exposición (A-154, E7): un periodo sin cifra no sale, nunca como 0.
  const bars = data.groups.flatMap((group) => {
    const period = groupLabel(group, data.group_by);
    return [
      { zone: total, period, counted: group.totals.in_zone.counted_ms },
      ...group.parts.map((part) => ({
        zone: name(part.id),
        period,
        counted: part.totals.in_zone.counted_ms,
      })),
    ];
  });
  const points = bars.flatMap(({ zone, period, counted }) =>
    counted === null ? [] : [{ zone, period, value: chartMinutes(counted) }],
  );
  const omitted = points.length < bars.length;
  return (
    <>
      <ScrollBox
        label={fill('scr13_process.indicators.table', { name: total })}
        className={styles.scroll}
      >
        <table className={styles.table} data-part="indicators">
          <caption>{fill('scr13_process.indicators.table', { name: total })}</caption>
          <thead>
            <tr>
              <th scope="col">{text('scr13_process.indicators.period')}</th>
              <th scope="col">{text('scr13_process.indicators.part')}</th>
              <th scope="col">{text('scr13_process.indicators.minutes')}</th>
              <th scope="col">{text('scr13_process.indicators.in_zone')}</th>
              <th scope="col">{text('scr13_process.indicators.controlled')}</th>
              <th scope="col">{text('scr13_process.indicators.seen_running')}</th>
              {codes.map((code) => (
                <th key={code} scope="col">
                  {fill('scr13_process.indicators.availability', { code })}
                </th>
              ))}
              {codes.map((code) => (
                <th key={code} scope="col">
                  {fill('scr13_process.indicators.deasserts', { code })}
                </th>
              ))}
              {conditions.map((id) => (
                <th key={id} scope="col">
                  {fill('scr13_process.indicators.entries', { name: conditionName(id) })}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.groups.map((group) => {
              const period = groupLabel(group, data.group_by);
              const key = `${group.period}:${group.shift_label ?? ''}`;
              return [
                <tr key={key} data-part="group" data-period={group.period}>
                  <th scope="row">{period}</th>
                  <td>{text('scr13_process.indicators.total')}</td>
                  <TotalsCells totals={group.totals} codes={codes} conditions={conditions} />
                </tr>,
                ...group.parts.map((part) => (
                  <tr
                    key={`${key}:${part.id}`}
                    data-part="part"
                    data-level={part.level}
                    data-id={part.id}
                  >
                    <th scope="row">{period}</th>
                    <td>{name(part.id)}</td>
                    <TotalsCells totals={part.totals} codes={codes} conditions={conditions} />
                  </tr>
                )),
              ];
            })}
          </tbody>
        </table>
      </ScrollBox>
      <MetricsChart
        title={text('scr13_process.indicators.chart')}
        valueLabel={text('scr13_process.indicators.chart_value')}
        series={{
          visualization: 'bars_by_zone_and_period',
          dimensions: ['zone', 'period'],
          points,
        }}
      />
      {omitted && <p data-part="chart_omitted">{text('scr13_process.indicators.chart_omitted')}</p>}
    </>
  );
}

/** El valor de una barra: el eje del gráfico va en minutos, rotulado «min» (`indicators.chart_value`). */
function chartMinutes(ms: number): number {
  // eslint-disable-next-line no-restricted-syntax -- A-154: escala numérica del eje del gráfico, rotulada «min»; la tabla usa duration()
  return ms / 60_000;
}

function sameRequest(data: Indicators, applied: Applied): boolean {
  const pattern = applied.groupBy === 'month' ? MONTH : DAY;
  return (
    data.level === applied.level &&
    data.id === applied.id &&
    data.group_by === applied.groupBy &&
    data.first_day === applied.from &&
    data.last_day === applied.to &&
    data.groups.every(
      (group) =>
        pattern.test(group.period) &&
        (applied.groupBy === 'shift') === (group.shift_label !== null),
    )
  );
}

function Results({
  applied,
  names,
  facts,
  scope,
  zones,
}: {
  readonly applied: Applied;
  /** Las zonas de lo pedido. */
  readonly zones: readonly string[];
  readonly names: ReadonlyMap<string, string>;
  readonly facts: ReadonlyMap<string, ZoneFacts>;
  readonly scope: ScopeProps;
}) {
  const indicators = useScreenQuery({
    key: screenKey({
      screen: 'scr13',
      operation: 'GET /indicators/shifts',
      scope: scope.organizationId,
      concession: scope.concession,
      params: { ...applied },
    }),
    policy: policyFor('GET /indicators/shifts'),
    enabled: true,
    read: async ({ signal }) => {
      const data = await processPort.indicators.read(
        {
          query: {
            level: applied.level,
            id: applied.id,
            group_by: applied.groupBy,
            from: applied.from,
            to: applied.to,
          },
        },
        signal,
      );
      if (!sameRequest(data, applied)) throw new Error('Indicadores fuera de lo pedido.');
      return data;
    },
  });
  const data = indicators.data;
  // El servidor dice la fecha si corta el periodo; si es entero anterior no corta nada, y se marca
  // con lo que dice cada zona (A-152).
  const standings = useZoneStanding().data?.zones;
  const asked =
    standings === undefined ? [] : standings.filter((zone) => zones.includes(zone.zone_id));
  const crossing = data?.counts_from ?? null;
  const since = crossing ?? trialUntil(asked, applied.to);
  const together = asked.every((zone) => zone.counts_from === since);
  return (
    <ProblemOr query={indicators} route="indicators">
      {data !== undefined && (
        <>
          <p role="status" data-part="indicators_status">
            {fill('scr13_process.indicators.status', {
              name: names.get(data.id) ?? text('scr13_process.unknown_part'),
              count: data.groups.length,
            })}
          </p>
          {since !== null &&
            (crossing === null && together ? (
              <TrialNote since={since} />
            ) : (
              <p role="note" data-part="trial_crossing">
                {fill(together ? 'common.trial_crossing' : 'common.trial_some', {
                  day: longDay(since),
                })}
              </p>
            ))}
          {data.day_basis === 'calendar' && <p>{text('scr13_process.indicators.calendar')}</p>}
          {data.day_basis === 'mixed' && <p>{text('scr13_process.indicators.mixed')}</p>}
          {data.group_by === 'month' && data.day_basis !== 'calendar' && (
            <p data-part="month_shifts">{text('scr13_process.indicators.month_shifts')}</p>
          )}
          {data.groups.length === 0 ? (
            <p>{text('scr13_process.indicators.none')}</p>
          ) : (
            <IndicatorsTable data={data} names={names} facts={facts} />
          )}
        </>
      )}
    </ProblemOr>
  );
}

export function IndicatorsView(props: IndicatorsProps) {
  const { plants, organizationId, organizationTarget, organizationName, initialZone } = props;
  const first = plants[0]?.timezone;
  // Solo para las fechas por defecto: el servidor cuenta los días en la hora de cada planta.
  const timeZone = validTimeZone(first) ? first : 'UTC';
  const nowMs = processClock().now();
  const shiftDay = (days: number) =>
    formatInTimeZone(nowMs - days * 86_400_000, timeZone, 'yyyy-MM-dd');
  const [level, setLevel] = useState<IndicatorLevel>(initialZone === null ? 'area' : 'zone');
  const [plantId, setPlantId] = useState(plants.length === 1 ? (plants[0]?.plant_id ?? '') : '');
  const [areaId, setAreaId] = useState('');
  const [zoneId, setZoneId] = useState(initialZone ?? '');
  const [from, setFrom] = useState(() => shiftDay(7));
  const [to, setTo] = useState(() => shiftDay(1));
  const [groupBy, setGroupBy] = useState<GroupBy>('day');
  const [applied, setApplied] = useState<Applied | null>(null);
  const [rangeError, setRangeError] = useState(false);
  const names = namesOf(plants, organizationTarget, organizationName);
  const target =
    level === 'organization'
      ? organizationTarget
      : level === 'plant'
        ? plantId
        : level === 'area'
          ? areaId
          : zoneId;
  const zones =
    level === 'organization'
      ? plants.flatMap((plant) => plant.zones.map((zone) => zone.zone_id))
      : level === 'plant'
        ? (plants.find((plant) => plant.plant_id === plantId)?.zones.map((z) => z.zone_id) ?? [])
        : level === 'area'
          ? zonesOfArea(plants, areaId)
          : zoneId === ''
            ? []
            : [zoneId];
  const canCatalog = props.permissions.includes('catalog.read');
  const factsQuery = useScreenQuery({
    key: screenKey({
      screen: 'scr13',
      operation: 'GET /zones/{zone_id}/catalog',
      scope: organizationId,
      concession: props.concession,
      params: { zone_id: [...zones].sort(), use: 'process' },
    }),
    policy: policyFor('GET /zones/{zone_id}/catalog'),
    enabled: canCatalog && zones.length > 0,
    read: ({ signal }) => readZoneFacts(zones, signal),
  });
  const facts = factsQuery.data ?? new Map<string, ZoneFacts>();
  const single = zones.some((zone) => facts.get(zone)?.singleOccupancy === true);
  // «Turno» solo con la marca unipersonal ya leída (sin catalog.read decide el servidor, con su 400).
  const pendingFacts =
    canCatalog && zones.length > 0 && factsQuery.data === undefined && factsQuery.error === null;
  const shiftOffered = !single && !pendingFacts;
  const shownGroup: GroupBy = !shiftOffered && groupBy === 'shift' ? 'day' : groupBy;
  const change = () => {
    setApplied(null);
  };
  return (
    <section className={styles.section} aria-labelledby="scr13-process-indicators">
      <h2 id="scr13-process-indicators">{text('scr13_process.indicators.title')}</h2>
      <p>{text('scr13_process.names_note')}</p>
      <form
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          if (target === '' || !DAY.test(from) || !DAY.test(to)) return;
          if (to < from) {
            setRangeError(true);
            return;
          }
          setRangeError(false);
          setApplied({
            level,
            id: target,
            groupBy: shownGroup,
            from,
            to,
            revision: (applied?.revision ?? 0) + 1,
          });
        }}
      >
        <label>
          {text('scr13_process.indicators.level')}
          <select
            name="level"
            value={level}
            onChange={(event) => {
              setLevel(event.target.value as IndicatorLevel);
              change();
            }}
          >
            {LEVELS.map((entry) => (
              <option key={entry} value={entry}>
                {label('indicator_level', entry)}
              </option>
            ))}
          </select>
        </label>
        {level === 'plant' && (
          <label>
            {text('scr13_process.indicators.plant')}
            <select
              name="plant"
              required
              value={plantId}
              onChange={(event) => {
                setPlantId(event.target.value);
                change();
              }}
            >
              <option value="">{text('scr13_process.indicators.choose_plant')}</option>
              {plants.map((plant) => (
                <option key={plant.plant_id} value={plant.plant_id}>
                  {plant.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {level === 'area' && (
          <AreaFilter
            plants={plants}
            value={areaId}
            onChange={(value) => {
              setAreaId(value);
              change();
            }}
          />
        )}
        {level === 'zone' && (
          <label>
            {text('scr13_process.zone')}
            <select
              name="indicator_zone"
              required
              value={zoneId}
              onChange={(event) => {
                setZoneId(event.target.value);
                change();
              }}
            >
              <option value="">{text('scr13_process.choose_zone')}</option>
              <ZoneOptions plants={plants} />
            </select>
          </label>
        )}
        <label>
          {text('scr13_process.from')}
          <DateInput
            name="from"
            required
            value={from}
            onChange={(value) => {
              setFrom(value);
              change();
            }}
          />
        </label>
        <label>
          {text('scr13_process.to')}
          <DateInput
            name="to"
            required
            value={to}
            onChange={(value) => {
              setTo(value);
              change();
            }}
          />
        </label>
        <label>
          {text('scr13_process.indicators.group_by')}
          <select
            name="group_by"
            value={shownGroup}
            onChange={(event) => {
              setGroupBy(event.target.value as GroupBy);
              change();
            }}
          >
            {GROUPS.filter((entry) => shiftOffered || entry !== 'shift').map((entry) => (
              <option key={entry} value={entry}>
                {label('group_by', entry)}
              </option>
            ))}
          </select>
        </label>
        <button type="submit">{text('scr13_process.indicators.consult')}</button>
      </form>
      {level === 'area' && areaId === '' && <p>{text('scr13_process.indicators.choose_area')}</p>}
      {single && (
        <>
          <p className={styles.notice} data-part="shift_hidden">
            {text('scr13_process.indicators.shift_hidden')}
          </p>
          <p>{text('scr13_process.indicators.closed_only')}</p>
        </>
      )}
      {rangeError && (
        <p role="alert" data-part="range_invalid">
          {text('scr13_process.indicators.range_invalid')}
        </p>
      )}
      {applied === null ? (
        <p>{text('scr13_process.indicators.not_requested')}</p>
      ) : (
        <Results
          key={`${applied.level}:${applied.id}:${String(applied.revision)}`}
          applied={applied}
          names={names}
          facts={facts}
          scope={props}
          zones={zones}
        />
      )}
    </section>
  );
}
