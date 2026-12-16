/**
 * SCR-12 `month` · «Reunión del mes» del coordinador SST (R-16): lo que hay que llevar a la reunión,
 * en una página. Lo primero, los confirmados sin acción.
 *
 * - **Las cifras son del servidor.** La exposición y los confirmados son los de «Mes»; lo que espera
 *   algo, lo de «Pendientes», repartido por zona. Aquí solo se suman enteros entre zonas.
 * - **Un mes sellado enseña lo sellado.** Lo que el informe no guardó se dice: no se rellena con lo
 *   que se calcularía hoy. Lo pendiente es siempre de hoy, y se dice.
 * - Solo se ofrecen los meses con datos (`monthsOf`) y las zonas en uso (`meetingZones`).
 * - El PDF es la impresión del navegador, con su hoja de estilo.
 */
import { formatInTimeZone } from 'date-fns-tz';
import { useEffect, useState, type ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router';

import { conjunction, counted, fill } from '@/pages/scr13/metrics/format';
import coordinator from '@/pages/shared/coordinator.module.css';
import { ScreenState } from '@/pages/shared/ScreenState';
import { validTimeZone } from '@/pages/shared/timeZone';
import { Title } from '@/pages/shared/Title';
import { useClosedInMonth, useMonthExposure, useOpenActions } from '@/pages/shared/useMonth';
import { usePendingWork } from '@/pages/shared/usePendingWork';
import { useZoneStanding } from '@/pages/shared/useZoneStanding';
import shared from '@/pages/shared/zone.module.css';
import { monthlyClock, monthlyPort, type SealedMonth } from '@/ports/scr12Monthly';
import { text } from '@/texts';

import { MonthlyRefresh, MonthlyResult, useMonthlyContext, useMonthlyRead } from '../common';
import { Commitments, OpenCommitments } from './Commitments';
import styles from './month.module.css';
import { meetingZones, monthAt, monthsOf, shiftMonth, waitingIn, type Month } from './months';
import { capital, monthName, monthOnly } from './names';
import { Corrected, Happened, OpenActions, Sealed, TopTask } from './sections';

const REVIEWS = 'GET /accreditation/monthly-reviews';

/** El informe de una zona que hoy no entra en la reunión: no se esconde. */
function OtherReports({
  rows,
  nameOf,
}: {
  readonly rows: readonly SealedMonth[];
  readonly nameOf: (id: string) => string;
}): ReactNode {
  if (rows.length === 0) return null;
  return (
    <details className={`${shared.fold ?? ''} ${styles.noPrint ?? ''}`} data-part="other_reports">
      <summary>{counted('scr12_month.others', rows.length)}</summary>
      <ul className={shared.plain}>
        {rows.map((row) => (
          <li key={row.package_id}>
            <Link to={`/zones/${row.zone_id}/monthly/${row.period}`}>
              {fill('scr12_month.other', {
                zone: nameOf(row.zone_id),
                month: monthName(row.period),
              })}
            </Link>
          </li>
        ))}
      </ul>
    </details>
  );
}

/** ¿Se está imprimiendo? Entonces lo plegado también sale. */
function usePrinting(): boolean {
  const [printing, setPrinting] = useState(false);
  useEffect(() => {
    const open = () => {
      setPrinting(true);
    };
    const close = () => {
      setPrinting(false);
    };
    window.addEventListener('beforeprint', open);
    window.addEventListener('afterprint', close);
    return () => {
      window.removeEventListener('beforeprint', open);
      window.removeEventListener('afterprint', close);
    };
  }, []);
  return printing;
}

export default function Page(): ReactNode {
  const context = useMonthlyContext();
  const [params, setParams] = useSearchParams();
  const printing = usePrinting();
  const hierarchy = useMonthlyRead(context, 'GET /hierarchy', {}, (signal) =>
    monthlyPort.hierarchy.read({}, signal),
  );
  const reviews = useMonthlyRead(context, REVIEWS, {}, (signal) =>
    monthlyPort.reviews.read({}, signal),
  );
  const standings = useZoneStanding();
  const pending = usePendingWork();

  const all = (hierarchy.data?.plants ?? []).flatMap((plant) =>
    plant.zones.map((zone) => ({ ...zone, timeZone: plant.timezone })),
  );
  const nameOf = (id: string) =>
    all.find((zone) => zone.zone_id === id)?.name ?? text('common.unknown');
  // Si falla volver a leer, vale lo que ya se sabía.
  const known = standings.data;
  const asking = standings.allowed && known === undefined && standings.error === null;
  const zones = meetingZones(all, known?.zones ?? null);
  const zoneIds = zones.map((zone) => zone.zone_id);
  const plantTime = zones[0]?.timeZone;
  const timeZone = validTimeZone(plantTime) ? plantTime : 'UTC';
  const now = monthlyClock().now();
  const today = formatInTimeZone(now, timeZone, 'yyyy-MM-dd');
  const current = today.slice(0, 7);

  const sealed = reviews.data?.filter((row) => zoneIds.includes(row.zone_id)) ?? [];
  const others = reviews.data?.filter((row) => !zoneIds.includes(row.zone_id)) ?? [];
  // El mes que acaba de terminar, mientras no tenga informe: es el de la próxima reunión.
  const ended = shiftMonth(current, -1);
  const unsealed =
    !asking &&
    reviews.data !== undefined &&
    zones.length > 0 &&
    !sealed.some((row) => row.period === ended);
  const before = useMonthExposure(ended, unsealed);
  const months = monthsOf(
    current,
    sealed,
    before.data?.zones.some(
      (zone) => zoneIds.includes(zone.zone_id) && zone.totals.minutes_received > 0,
    ) ?? false,
  );
  const month: Month | undefined = monthAt(params.get('m'), months);
  const rows = sealed.filter((row) => row.period === month?.period);
  const live = month !== undefined && month.kind !== 'sealed' && !asking && zones.length > 0;
  const exposure = useMonthExposure(month?.period ?? current, live);
  const closed = useClosedInMonth(month?.period ?? current, live);
  const actions = useOpenActions(asking ? [] : zoneIds);
  const reads = [reviews, pending, actions, ...(live ? [exposure, closed] : [])];
  // De cuándo son las cifras: de la lectura más vieja, no de la hora de ahora, que sigue corriendo.
  const readAt = Math.min(now, ...reads.flatMap(({ fetchedAt: at }) => (at === null ? [] : [at])));
  const waiting = pending.work === undefined ? undefined : waitingIn(pending.work, zoneIds);
  const nameOfMonth = (each: Month) =>
    each.kind === 'current'
      ? fill('scr12_month.option.current', { month: capital(monthName(each.period)) })
      : capital(monthName(each.period));

  const bar = (shown: Month) => (
    <div className={styles.bar}>
      <label className={styles.noPrint}>
        {text('scr12_month.month')}
        <select
          value={shown.period}
          onChange={(event) => {
            setParams({ m: event.target.value });
          }}
        >
          {months.map((each) => (
            <option key={each.period} value={each.period}>
              {nameOfMonth(each)}
            </option>
          ))}
        </select>
      </label>
      <p data-part="basis">
        <b>{nameOfMonth(shown)}.</b>{' '}
        {fill(`scr12_month.basis.${shown.kind}`, {
          day: formatInTimeZone(readAt, timeZone, 'dd/MM/yyyy'),
          time: formatInTimeZone(readAt, timeZone, 'HH:mm'),
          next: monthOnly(shiftMonth(shown.period, 1)),
        })}
      </p>
      <button
        type="button"
        className={`${coordinator.primary ?? ''} ${styles.noPrint ?? ''}`}
        data-part="print"
        onClick={() => {
          window.print();
        }}
      >
        {text('scr12_month.print')}
      </button>
    </div>
  );

  let body: ReactNode = null;
  if (asking || before.isFetching) body = <ScreenState state="loading" />;
  else if (zones.length === 0 || month === undefined)
    body = (
      <p className={shared.card} data-part="no_zones">
        {text('scr12_month.no_zones')}
      </p>
    );
  else
    body = (
      <>
        {bar(month)}
        <TopTask
          pending={pending}
          waiting={waiting}
          zones={zones}
          sealed={month.kind === 'sealed'}
        />
        {month.kind === 'sealed' ? (
          <Sealed month={month.period} rows={rows} zones={zones} />
        ) : (
          <>
            <Happened
              month={month}
              zones={zones}
              waiting={waiting}
              today={today}
              printing={printing}
              exposure={exposure}
              closed={closed}
            />
            <Corrected closed={closed} zones={zones} />
          </>
        )}
        <OpenActions actions={actions} zones={zones} now={now} />
        {month.kind === 'sealed' ? (
          <Commitments
            key={month.period}
            context={context}
            rows={rows}
            nameOf={nameOf}
            month={month.period}
            onSaved={() => {
              void reviews.refresh();
            }}
          />
        ) : (
          <OpenCommitments rows={sealed} />
        )}
      </>
    );

  return (
    <main className={`${coordinator.page ?? ''} ${styles.page ?? ''}`}>
      <header>
        <Title>{text('scr12_month.title')}</Title>
        {zones.length > 0 && !asking && (
          <p className={coordinator.lead} data-part="zones">
            {fill(known === undefined ? 'scr12_month.zones_unknown' : 'scr12_month.zones', {
              zones: conjunction(zones.map((zone) => zone.name)),
            })}
          </p>
        )}
        <Link className={`${shared.back ?? ''} ${styles.noPrint ?? ''}`} to="/reports">
          {text('scr12_month.back')}
        </Link>
      </header>
      <MonthlyResult query={hierarchy}>
        <MonthlyResult query={reviews}>
          {body}
          <OtherReports rows={others} nameOf={nameOf} />
          <div className={styles.noPrint}>
            <MonthlyRefresh
              query={{
                fetchedAt: reviews.fetchedAt === null ? null : readAt,
                isFetching: reads.some(({ isFetching }) => isFetching),
                refresh: async () => {
                  await Promise.all(reads.map(({ refresh }) => refresh()));
                },
              }}
            />
          </div>
        </MonthlyResult>
      </MonthlyResult>
    </main>
  );
}
