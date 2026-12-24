/**
 * SCR-12 `month` · «Reunión del mes» del coordinador SST (R-16): lo que hay que llevar a la reunión,
 * en una página. Lo primero, los confirmados sin acción.
 *
 * - **Las cifras son del servidor.** Lo visto en marcha (A-139; no es la exposición, A-154) y los
 *   confirmados son los de «Mes»; lo que espera algo, lo de «Pendientes», repartido por zona. Aquí
 *   solo se suman enteros entre zonas.
 * - **Un mes sellado enseña lo sellado.** Lo que el informe no guardó se dice: no se rellena con lo
 *   que se calcularía hoy. Lo pendiente es siempre de hoy, y se dice.
 * - Solo se ofrecen los meses con datos (`monthsOf`) y las zonas en uso (`meetingZones`).
 * - El PDF es la impresión del navegador, con su hoja de estilo.
 */
import { formatInTimeZone } from 'date-fns-tz';
import { useEffect, useState, type ReactNode } from 'react';
import { flushSync } from 'react-dom';
import { Link, useSearchParams } from 'react-router';

import { conjunction, counted, fill, longDay } from '@/pages/scr13/metrics/format';
import coordinator from '@/pages/shared/coordinator.module.css';
import { ScreenState } from '@/pages/shared/ScreenState';
import { validTimeZone } from '@/pages/shared/timeZone';
import { Title } from '@/pages/shared/Title';
import { trialOfAll } from '@/pages/shared/Trial';
import {
  SUMMARY_ZONES,
  useClosedInMonth,
  useMonthExposure,
  useOpenActions,
} from '@/pages/shared/useMonth';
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

/**
 * ¿Se está imprimiendo? Entonces lo plegado también sale. El navegador compone el papel en cuanto
 * acaba `beforeprint`: sin `flushSync`, React pintaría después y las franjas no saldrían.
 */
function usePrinting(): boolean {
  const [printing, setPrinting] = useState(false);
  useEffect(() => {
    const open = () => {
      flushSync(() => {
        setPrinting(true);
      });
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

/** Con datos previos, un fallo al volver a leer no quita la pantalla. */
const kept = (query: {
  readonly data: unknown;
  readonly status: string;
  readonly error: Error | null;
}) => (query.data === undefined ? query : { status: 'success', error: null });

/** Ya se sabe, no se pudo leer o la sesión no lo pide: no hay nada más que esperar. */
const arrived = (query: {
  readonly data: unknown;
  readonly error: Error | null;
  readonly isFetching: boolean;
}) => query.data !== undefined || query.error !== null || !query.isFetching;

/** Lo más que espera lo de abajo a lo de arriba. Una lectura puede tardar casi un minuto en rendirse. */
const MOST_WAIT_MS = 10_000;

/** ¿Se lleva esperando demasiado en ese mes? Entonces se enseña lo que ya está. */
function useTooLong(period: string, waits: boolean): boolean {
  const [late, setLate] = useState<string | null>(null);
  const clock = monthlyClock();
  useEffect(() => {
    if (!waits) return undefined;
    const handle = clock.setTimeout(() => {
      setLate(period);
    }, MOST_WAIT_MS);
    return () => {
      clock.clearTimeout(handle);
    };
  }, [clock, period, waits]);
  return late === period;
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
  // Si caben todas, es la misma lectura que «Mes»; si no, solo las de la reunión (O-101).
  const measuredIds = all.length <= SUMMARY_ZONES ? null : zoneIds;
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
  const before = useMonthExposure(ended, measuredIds, unsealed);
  const endedHasData =
    before.data?.zones.some(
      (zone) => zoneIds.includes(zone.zone_id) && zone.totals.minutes_received > 0,
    ) ?? false;
  // Sin `metrics.read` no se pide: no hay nada que volver a leer.
  const askedBefore =
    unsealed && (before.data !== undefined || before.error !== null || before.isFetching);
  // No se sabe si ese mes tiene datos: no sale en la lista, y se dice.
  const endedUnknown =
    askedBefore &&
    !endedHasData &&
    (before.data === undefined || (before.data.unread?.length ?? 0) > 0);
  const months = monthsOf(current, sealed, endedHasData);
  /** El mes que terminó es del ensayo: no tiene informe ni lo va a tener (A-152). */
  const trial = trialOfAll(
    before.data?.zones.filter((zone) => zoneIds.includes(zone.zone_id)) ?? [],
    `${ended}-31`,
  );
  const month: Month | undefined = monthAt(params.get('m'), months);
  const rows = sealed.filter((row) => row.period === month?.period);
  const live = month !== undefined && month.kind !== 'sealed' && !asking && zones.length > 0;
  const exposure = useMonthExposure(month?.period ?? current, measuredIds, live);
  const closed = useClosedInMonth(month?.period ?? current, zoneIds, live);
  const actions = useOpenActions(asking ? [] : zoneIds);
  const reads = [reviews, pending, actions, ...(live ? [exposure, closed] : [])];
  /** Lo que repite «Actualizar»: también si el mes que terminó tiene datos. */
  const again = [...reads, ...(askedBefore ? [before] : [])];
  // De cuándo son las cifras: de la lectura más vieja, no de la hora de ahora, que sigue corriendo.
  const readAt = Math.min(now, ...reads.flatMap(({ fetchedAt: at }) => (at === null ? [] : [at])));
  const waiting = pending.data === undefined ? undefined : waitingIn(pending.data, zoneIds);
  // Si falla volver a leer, se queda lo que había y se dice de cuándo es.
  const stale = [hierarchy, standings, ...reads].some(
    ({ data, error }) => data !== undefined && error !== null,
  );
  // Lo de abajo sale cuando lo de arriba ya está: al llegar no mueve lo que se toca o se escribe.
  const steps = [...(live ? [exposure, closed] : []), actions];
  const pace = steps.findIndex((each) => !arrived(each));
  const reached = pace === -1 ? steps.length : pace;
  // Lo primero de la reunión va arriba del todo: se espera a saberlo para no empujar lo demás.
  const opening = (before.data === undefined && before.isFetching) || !arrived(pending);
  const late = useTooLong(
    month?.period ?? '',
    !asking &&
      reviews.data !== undefined &&
      zones.length > 0 &&
      (opening || reached < steps.length),
  );
  const loading = asking || (opening && !late);
  // Una vez abierta no vuelve a «cargando»: se perdería lo que se esté escribiendo.
  const [opened, setOpened] = useState(false);
  if (!opened && !loading && month !== undefined && zones.length > 0) setOpened(true);
  const [placed, setPlaced] = useState({ period: '', count: 0 });
  // Lo que ya salió no se quita si una lectura vuelve a empezar: se perdería lo escrito.
  const shown = late ? steps.length : reached;
  const count = placed.period === month?.period ? Math.max(placed.count, shown) : shown;
  const changed = placed.period !== month?.period || placed.count !== count;
  if ((opened || !loading) && zones.length > 0 && month !== undefined && changed)
    setPlaced({ period: month.period, count });
  const ready = count >= steps.length;
  const [draft, setDraft] = useState(false);
  const [next, setNext] = useState<string | null>(null);
  const goTo = (period: string) => {
    setNext(null);
    setParams({ m: period });
  };
  const nameOfMonth = (each: Month) =>
    each.kind === 'current' || (each.kind === 'ended' && trial !== null)
      ? fill(`scr12_month.option.${each.kind === 'current' ? 'current' : 'trial'}`, {
          month: capital(monthName(each.period)),
        })
      : capital(monthName(each.period));

  const bar = (shown: Month) => (
    <div className={styles.bar}>
      <label className={styles.noPrint}>
        {text('scr12_month.month')}
        <select
          value={shown.period}
          onChange={(event) => {
            if (draft) setNext(event.target.value);
            else goTo(event.target.value);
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
        {fill(
          `scr12_month.basis.${shown.kind === 'ended' && trial !== null ? 'trial' : shown.kind}`,
          {
            since: trial === null ? '' : longDay(trial),
            day: formatInTimeZone(readAt, timeZone, 'dd/MM/yyyy'),
            time: formatInTimeZone(readAt, timeZone, 'HH:mm'),
            next: monthOnly(shiftMonth(shown.period, 1)),
          },
        )}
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
  if (loading && !opened) body = <ScreenState state="loading" />;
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
        {next !== null && (
          <div className={shared.alerts} role="alert" data-part="unsaved">
            <p>{fill('scr12_month.unsaved', { month: monthName(next) })}</p>
            <p className={styles.answers}>
              <button
                type="button"
                onClick={() => {
                  setNext(null);
                }}
              >
                {text('scr12_month.unsaved.stay')}
              </button>
              <button
                type="button"
                onClick={() => {
                  goTo(next);
                }}
              >
                {text('scr12_month.unsaved.leave')}
              </button>
            </p>
          </div>
        )}
        {endedUnknown && (
          <p
            className={`${shared.alerts ?? ''} ${styles.noPrint ?? ''}`}
            role="status"
            data-part="ended_unknown"
          >
            {fill('scr12_month.ended_unknown', { month: monthName(ended) })}
          </p>
        )}
        {stale && (
          <p className={shared.alerts} role="status" data-part="stale">
            {fill('scr12_month.stale', {
              day: formatInTimeZone(readAt, timeZone, 'dd/MM/yyyy'),
              time: formatInTimeZone(readAt, timeZone, 'HH:mm'),
            })}
          </p>
        )}
        <TopTask
          pending={pending}
          waiting={waiting}
          zones={zones}
          nameOf={nameOf}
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
            <Corrected closed={closed} zones={zones} period={month.period} waits={count < 1} />
          </>
        )}
        <OpenActions actions={actions} zones={zones} now={now} waits={count < steps.length - 1} />
        {month.kind === 'sealed' ? (
          <Commitments
            key={month.period}
            context={context}
            rows={rows}
            nameOf={nameOf}
            waits={!ready}
            month={month.period}
            onDraft={setDraft}
            onSaved={() => {
              void reviews.refresh();
            }}
          />
        ) : (
          <OpenCommitments rows={sealed} waits={!ready} />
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
      <MonthlyResult query={kept(hierarchy)}>
        <MonthlyResult query={kept(reviews)}>
          {body}
          <OtherReports rows={others} nameOf={nameOf} />
          <div className={styles.noPrint}>
            <MonthlyRefresh
              query={{
                fetchedAt: reviews.fetchedAt === null ? null : readAt,
                isFetching: again.some(({ isFetching }) => isFetching),
                refresh: async () => {
                  await Promise.all(again.map(({ refresh }) => refresh()));
                },
              }}
            />
          </div>
        </MonthlyResult>
      </MonthlyResult>
    </main>
  );
}
