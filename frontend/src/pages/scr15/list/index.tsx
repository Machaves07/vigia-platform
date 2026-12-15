/**
 * IF-22: paginación por clave y lectura individual; no hay operación por lote.
 *
 * VIG-366: de 20 en 20 («1–20 de 37», Anterior y Siguiente; en la última página, Siguiente pide la
 * página siguiente al servidor) y «Marcar todas como leídas», que marca una a una las sin leer ya
 * cargadas con la misma lectura individual (no existe la operación por lote).
 *
 * Abrir un aviso lo marca leído, y al volver la lista está como estaba, con el foco en ese (A-141).
 */
import { lazy, Suspense, useEffect, useRef, useState, type MouseEvent } from 'react';
import { Link, useLocation, useNavigate } from 'react-router';
import { usePlantTimeZone } from '@/app/AppShell';
import { PAGE_SIZE, Pager, usePaged } from '@/components/Pager/Pager';
import { isCoordinator, onlyCoordinator } from '@/pages/shared/coordinator';
import { readNotice } from '@/pages/shared/observationOrigin';
import { ScreenState } from '@/pages/shared/ScreenState';
import {
  notificationsPort,
  readNotificationPages,
  type Notification,
} from '@/ports/scr15Notifications';
import { useScreenMutation } from '@/state/query';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import {
  notificationDestination,
  NotificationView,
  type NotificationDestination,
} from '../NotificationView';
import {
  NotificationsRefresh,
  NotificationsResult,
  useNotificationsContext,
  useNotificationsRead,
} from '../shared';
import styles from '../scr15.module.css';

const JustRegistered = lazy(() => import('@/pages/scr13/metrics/JustRegistered'));

function List({
  coordinator,
  steps,
  only,
}: {
  readonly coordinator: boolean;
  /** Abre las observaciones en sus cuatro pasos. */
  readonly steps: boolean;
  /** Sin ningún otro rol. */
  readonly only: boolean;
}) {
  // Quien solo es coordinador ve primero lo que le pide algo; lo demás está en «Todos». Con otro rol
  // más abre en «Todos»: hay avisos que le piden algo por ese otro.
  const navigate = useNavigate();
  const location = useLocation();
  /** El aviso del que se vuelve. */
  const [back] = useState(() => readNotice(location.state));
  const [asks, setAsks] = useState(back?.asks ?? only);
  const [pages, setPages] = useState(back?.pages ?? 1);
  const [markingAll, setMarkingAll] = useState(false);
  const [markAllFailed, setMarkAllFailed] = useState(false);
  const timeZone = usePlantTimeZone();
  const { scope, concession } = useNotificationsContext();
  const query = useNotificationsRead(
    'GET /notifications',
    { pages, ...(asks ? { asks } : {}) },
    (signal) => readNotificationPages(pages, signal, false, asks),
  );
  const mutation = useScreenMutation({
    write: (id: string) => notificationsPort.markRead.write({ path: { notification_id: id } }),
    invalidates: { screen: 'scr15', resources: ['notifications'] },
  });
  const data = query.error === null ? query.data : undefined;
  const items = data?.items ?? [];
  const paged = usePaged(items);
  // Al volver de un aviso, la página que lo tiene y el foco en él, una sola vez.
  const at = back === null ? -1 : items.findIndex((item) => item.notification_id === back.id);
  const opened = useRef<HTMLLIElement>(null);
  const returned = useRef(false);
  const { page, setPage } = paged;
  useEffect(() => {
    if (at < 0 || returned.current) return;
    const its = Math.floor(at / PAGE_SIZE);
    if (page !== its) {
      setPage(its);
      return;
    }
    returned.current = true;
    opened.current?.querySelector('a')?.focus();
  }, [at, page, setPage]);
  const unread = items.filter((item) => item.read_at === null);
  const busy = markingAll || mutation.status === 'pending';
  const markAll = async () => {
    setMarkingAll(true);
    setMarkAllFailed(false);
    try {
      // Una a una, en orden: si una falla, las demás quedan sin leer y se dice.
      for (const item of unread) await mutation.run(item.notification_id);
    } catch {
      setMarkAllFailed(true);
    } finally {
      setMarkingAll(false);
    }
  };
  const open = (
    event: MouseEvent<HTMLAnchorElement>,
    item: Notification,
    destination: NotificationDestination,
  ) => {
    // Si falla, sigue sin leer: no es motivo para no abrirlo.
    if (item.read_at === null) void mutation.run(item.notification_id).catch(() => undefined);
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    // Esta entrada del historial se queda con el aviso: «atrás» también vuelve a él.
    void navigate('/notifications', {
      replace: true,
      state: { notice: { id: item.notification_id, asks, pages } },
    });
    void navigate(
      destination.to,
      destination.state === undefined ? {} : { state: destination.state },
    );
  };
  return (
    <main className={styles.page}>
      <h1>{text('scr15.title')}</h1>
      <Link to="/notifications/preferences">{text('scr15.preferences')}</Link>
      <NotificationsRefresh query={query} />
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
      {coordinator && (
        <div className={styles.which} role="group" aria-label={text('scr15.which')}>
          {([true, false] as const).map((choice) => (
            <button
              key={String(choice)}
              type="button"
              aria-pressed={asks === choice}
              data-asks={choice}
              onClick={() => {
                setAsks(choice);
                setPages(1);
              }}
            >
              {text(choice ? 'scr15.which.asks' : 'scr15.which.all')}
            </button>
          ))}
        </div>
      )}
      {mutation.error !== null && !markAllFailed && <ScreenState state="error" />}
      {markAllFailed && <p role="alert">{text('scr15.mark_all_partial')}</p>}
      <NotificationsResult query={query}>
        {items.length === 0 ? (
          <ScreenState state="empty" message={text(asks ? 'scr15.empty_asks' : 'scr15.empty')} />
        ) : (
          <>
            {unread.length > 0 && (
              <button
                type="button"
                disabled={busy}
                aria-busy={markingAll}
                onClick={() => {
                  void markAll();
                }}
              >
                {`${text('scr15.mark_all_read')} (${String(unread.length)})`}
              </button>
            )}
            <ul className={styles.list} aria-label={text('scr15.title')}>
              {paged.visible.map((item) => {
                const destination = notificationDestination(item, steps, {
                  id: item.notification_id,
                  asks,
                  pages,
                });
                return (
                  <li
                    key={item.notification_id}
                    ref={item.notification_id === back?.id ? opened : null}
                    data-notice={item.notification_id}
                    data-read={item.read_at !== null}
                  >
                    <NotificationView
                      item={item}
                      timeZone={timeZone}
                      destination={destination}
                      onOpen={(event) => {
                        if (destination !== null) open(event, item, destination);
                      }}
                    />
                    {item.read_at === null && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => {
                          void mutation.run(item.notification_id).catch(() => undefined);
                        }}
                      >
                        {text('scr15.mark_read')}
                      </button>
                    )}
                  </li>
                );
              })}
            </ul>
            <Pager
              page={paged.page}
              total={items.length}
              onPage={paged.setPage}
              more={data?.next_after != null}
              loading={query.isFetching}
              onLoadMore={() => {
                setPages((n) => n + 1);
              }}
              label={text('scr15.pages')}
            />
          </>
        )}
      </NotificationsResult>
    </main>
  );
}

export default function Page() {
  const context = useNotificationsContext();
  const { principal } = useUiSession();
  return (
    <List
      key={`${context.scope}:${context.concession ?? ''}`}
      coordinator={isCoordinator(principal)}
      steps={
        isCoordinator(principal) &&
        (principal?.effective_permissions.includes('metrics.read') ?? false)
      }
      only={onlyCoordinator(principal)}
    />
  );
}
