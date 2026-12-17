/**
 * «Avisos» del coordinador SST (entrega 7, 7A): lo que le pide algo y lo que solo le cuenta, cada cosa
 * en una frase. Toda la fila abre su destino y lo deja leído; los repetidos van en una fila que enseña
 * cada uno al abrirla (`notices.ts`).
 *
 * Los sin leer de «Te piden algo» son los que cuenta la campana. Lo que hizo la propia persona va
 * aparte y plegado: no se borra, pero no le pide nada.
 */
import { formatInTimeZone } from 'date-fns-tz';
import {
  lazy,
  Suspense,
  useEffect,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
} from 'react';
import { Link, useLocation, useNavigate } from 'react-router';

import { guardChunkLoad } from '@/app/chunkLoadGuard';
import { usePlantTimeZone } from '@/app/AppShell';
import { PAGE_SIZE, Pager } from '@/components/Pager/Pager';
import { counted, fill } from '@/pages/scr13/metrics/format';
import { readNotice } from '@/pages/shared/observationOrigin';
import { ScreenState } from '@/pages/shared/ScreenState';
import {
  notificationsClock,
  notificationsPort,
  readNotificationPages,
  type Notification,
} from '@/ports/scr15Notifications';
import { useScreenMutation } from '@/state/query';
import { text } from '@/texts';

import { notificationDestination, type NotificationDestination } from '../NotificationView';
import {
  NotificationsRefresh,
  NotificationsResult,
  useNotificationsContext,
  useNotificationsRead,
} from '../shared';
import {
  groupMeaning,
  groupSentence,
  meaning,
  sections,
  sentence,
  unreadOf,
  type Notice,
  type Row,
} from './notices';
import styles from './notices.module.css';

const JustRegistered = lazy(() =>
  guardChunkLoad(() => import('@/pages/scr13/metrics/JustRegistered')),
);

/** Lo que las filas necesitan de la pantalla. */
interface View {
  readonly today: string;
  /** El aviso del que se vuelve. */
  readonly back: string | null;
  readonly busy: boolean;
  readonly destination: (item: Notification) => NotificationDestination | null;
  readonly open: (
    event: MouseEvent<HTMLAnchorElement>,
    item: Notification,
    destination: NotificationDestination,
  ) => void;
  readonly read: (items: readonly Notification[]) => void;
}

/** Las dos líneas de una fila. */
function Words({ title, children }: { readonly title: string; readonly children: ReactNode }) {
  return (
    <span className={styles.words}>
      <b>{title}</b>
      <small>{children}</small>
    </span>
  );
}

function One({
  notice,
  view,
  inGroup = false,
}: {
  readonly notice: Notice;
  readonly view: View;
  readonly inGroup?: boolean;
}) {
  const { item } = notice;
  const unread = item.read_at === null;
  const destination = view.destination(item);
  const words = (
    <Words title={sentence(notice, view.today, inGroup)}>
      {[meaning(notice), ...(unread ? [] : [text('scr15_notices.read')])].join('. ')}
    </Words>
  );
  return (
    <li data-notice={item.notification_id} data-read={!unread}>
      {destination !== null ? (
        <Link
          className={styles.row}
          to={destination.to}
          {...(destination.state === undefined ? {} : { state: destination.state })}
          data-part="open"
          onClick={(event) => {
            view.open(event, item, destination);
          }}
        >
          {words}
          <span className={styles.arrow} aria-hidden="true">
            ›
          </span>
        </Link>
      ) : unread ? (
        // No hay adónde ir: tocarlo solo lo deja leído.
        <button
          type="button"
          className={styles.row}
          data-part="open"
          disabled={view.busy}
          onClick={() => {
            view.read([item]);
          }}
        >
          {words}
        </button>
      ) : (
        <div className={styles.row}>{words}</div>
      )}
    </li>
  );
}

function Many({ row, view }: { readonly row: Row; readonly view: View }) {
  const [open, setOpen] = useState(() =>
    row.notices.some(({ item }) => item.notification_id === view.back),
  );
  const unread = unreadOf([row]).map(({ item }) => item);
  const size = row.notices.length;
  return (
    <li data-group={size} data-read={unread.length === 0}>
      <button
        type="button"
        className={styles.row}
        aria-expanded={open}
        data-part="group"
        onClick={() => {
          setOpen(!open);
        }}
      >
        <Words title={groupSentence(row, view.today)}>
          {[
            groupMeaning(row),
            ...(unread.length === 0
              ? [text('scr15_notices.read')]
              : unread.length < size
                ? [fill('scr15_notices.unread', { count: unread.length })]
                : []),
          ].join('. ')}
        </Words>
        <span className={styles.arrow} aria-hidden="true">
          ›
        </span>
      </button>
      {open && (
        <>
          <ul className={styles.inside}>
            {row.notices.map((notice) => (
              <One key={notice.item.notification_id} notice={notice} view={view} inGroup />
            ))}
          </ul>
          {unread.length > 1 && (
            <button
              type="button"
              className={styles.all}
              disabled={view.busy}
              onClick={() => {
                view.read(unread);
              }}
            >
              {fill('scr15_notices.read_all', { count: unread.length })}
            </button>
          )}
        </>
      )}
    </li>
  );
}

/** Las filas de una parte, de 20 en 20: un grupo cuenta como una fila y nunca se parte. */
function Rows({
  rows,
  title,
  view,
}: {
  readonly rows: readonly Row[];
  readonly title: string;
  readonly view: View;
}) {
  const [page, setPage] = useState(() =>
    Math.max(
      0,
      Math.floor(
        rows.findIndex(({ notices }) =>
          notices.some(({ item }) => item.notification_id === view.back),
        ) / PAGE_SIZE,
      ),
    ),
  );
  const current = Math.min(page, Math.max(0, Math.ceil(rows.length / PAGE_SIZE) - 1));
  return (
    <>
      <ul className={styles.rows} aria-label={title}>
        {rows
          .slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE)
          .map((row) =>
            row.notices.length === 1 ? (
              <One key={row.key} notice={row.notices[0]} view={view} />
            ) : (
              <Many key={row.key} row={row} view={view} />
            ),
          )}
      </ul>
      <Pager
        page={current}
        total={rows.length}
        onPage={setPage}
        label={fill('scr15_notices.pages', { title })}
      />
    </>
  );
}

function Parts({
  items,
  timeZone,
  kept,
  view,
}: {
  readonly items: readonly Notification[];
  readonly timeZone: string;
  readonly kept: ReadonlySet<string>;
  readonly view: View;
}) {
  const { asks, know, own } = sections(items, timeZone, kept);
  const whole = useRef<HTMLDivElement>(null);
  // Al volver de un aviso, el foco en él, una sola vez: cada parte se abre ya por su página.
  useEffect(() => {
    if (view.back === null) return;
    whole.current
      ?.querySelector<HTMLElement>(`[data-notice="${CSS.escape(view.back)}"] [data-part="open"]`)
      ?.focus();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- solo al entrar
  }, []);
  const waiting = unreadOf(asks).length;
  const ownCount = own.reduce((sum, { notices }) => sum + notices.length, 0);
  const ownTitle = counted('scr15_notices.own', ownCount);
  const part = (name: 'asks' | 'know', rows: readonly Row[], aside: ReactNode = null) => {
    const title = text(`scr15_notices.${name}`);
    return (
      <section aria-label={title} data-part={name}>
        <h2>
          {title}
          {aside}
        </h2>
        {rows.length === 0 ? (
          <p className={styles.none}>{text(`scr15_notices.none_${name}`)}</p>
        ) : (
          <Rows rows={rows} title={title} view={view} />
        )}
      </section>
    );
  };
  return (
    <div ref={whole} className={styles.parts}>
      {part(
        'asks',
        asks,
        waiting > 0 && (
          <span className={styles.count} data-waiting={waiting}>
            {fill('scr15_notices.unread', { count: waiting })}
          </span>
        ),
      )}
      {part('know', know)}
      {own.length > 0 && (
        <details
          data-part="own"
          open={items.some((item) => item.own && item.notification_id === view.back)}
        >
          <summary>{ownTitle}</summary>
          <Rows rows={own} title={ownTitle} view={view} />
        </details>
      )}
      <p className={styles.foot}>{text('scr15_notices.foot')}</p>
    </div>
  );
}

export function Notices({ steps }: { readonly steps: boolean }): ReactNode {
  const navigate = useNavigate();
  const location = useLocation();
  const [back] = useState(() => readNotice(location.state));
  /** Los leídos en esta visita: se quedan en su sitio. */
  const [kept, setKept] = useState<ReadonlySet<string>>(
    () => new Set(back === null ? [] : [back.id]),
  );
  const [marking, setMarking] = useState(false);
  const [failed, setFailed] = useState(false);
  const timeZone = usePlantTimeZone();
  const { scope, concession } = useNotificationsContext();
  const query = useNotificationsRead('GET /notifications', { all_pages: true }, (signal) =>
    readNotificationPages(Infinity, signal, { longest: true }),
  );
  const mutation = useScreenMutation({
    // Uno a uno, en orden: si alguno falla, los demás quedan sin leer y se dice. La lista se vuelve a
    // pedir una sola vez, al final.
    write: async (ids: readonly string[]) => {
      for (const id of ids)
        await notificationsPort.markRead.write({ path: { notification_id: id } });
    },
    invalidates: { screen: 'scr15', resources: ['notifications'] },
  });
  const keep = (items: readonly Notification[]) => {
    setKept(new Set([...kept, ...items.map((item) => item.notification_id)]));
  };
  const read = async (items: readonly Notification[]) => {
    setMarking(true);
    setFailed(false);
    keep(items);
    try {
      await mutation.run(items.map((item) => item.notification_id));
    } catch {
      setFailed(true);
    } finally {
      setMarking(false);
    }
  };
  const place = (item: Notification) => ({ id: item.notification_id, pages: 1 });
  const view: View = {
    today: formatInTimeZone(notificationsClock().now(), timeZone, 'yyyy-MM-dd'),
    back: back?.id ?? null,
    busy: marking,
    destination: (item) =>
      item.deep_link_ref.kind === 'zone'
        ? { to: `/zones?${new URLSearchParams({ z: item.deep_link_ref.id }).toString()}` }
        : notificationDestination(item, steps, place(item)),
    open: (event, item, destination) => {
      // Si falla, sigue sin leer: no es motivo para no abrirlo.
      if (item.read_at === null) {
        keep([item]);
        void mutation.run([item.notification_id]).catch(() => undefined);
      }
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      // Esta entrada del historial se queda con el aviso: «atrás» también vuelve a él.
      void navigate('/notifications', { replace: true, state: { notice: place(item) } });
      void navigate(
        destination.to,
        destination.state === undefined ? {} : { state: destination.state },
      );
    },
    read: (items) => void read(items),
  };
  return (
    <main className={styles.page}>
      <header>
        <h1 tabIndex={-1}>{text('coordinator.notices')}</h1>
        <p className={styles.lead}>{text('scr15_notices.lead')}</p>
      </header>
      {steps && (
        <Suspense fallback={null}>
          <JustRegistered
            origin={{ from: 'notices', ...(back === null ? {} : { notice: back }) }}
            timeZoneOf={() => timeZone}
            scope={scope}
            concession={concession}
          />
        </Suspense>
      )}
      {failed && <p role="alert">{text('scr15_notices.mark_failed')}</p>}
      <NotificationsResult query={query}>
        {query.data === undefined ? null : query.data.items.length === 0 ? (
          <ScreenState state="empty" message={text('scr15_notices.none_asks')} />
        ) : (
          <Parts items={query.data.items} timeZone={timeZone} kept={kept} view={view} />
        )}
      </NotificationsResult>
      <footer className={styles.tools}>
        <Link to="/notifications/preferences">{text('scr15.preferences')}</Link>
        <NotificationsRefresh query={query} />
      </footer>
    </main>
  );
}
