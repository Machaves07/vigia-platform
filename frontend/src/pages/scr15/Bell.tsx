/**
 * Campana real de UI-02; el sondeo lo gobierna state.query, incluida la puerta D-4.
 *
 * Sistema visual v1 (VIG-364): un control de 44 px (48 en tableta) con la insignia de no leídas a
 * su lado, separada del nombre. «Actualizar» solo aparece cuando el recuento no está disponible:
 * el sondeo periódico sigue igual y la cabecera cabe en una fila.
 *
 * Al coordinador SST solo le cuenta lo que le pide algo (A-141): los cambios técnicos siguen en la
 * lista completa, pero no en su número. Si además tiene otro rol, cuenta todo menos lo que hizo él
 * mismo: también son los suyos.
 */
import { Link } from 'react-router';
import { onlyCoordinator } from '@/pages/shared/coordinator';
import { readNotificationPages } from '@/ports/scr15Notifications';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import { NotificationsRefresh, useNotificationsContext, useNotificationsRead } from './shared';
import styles from './Bell.module.css';

export function Bell({ coordinator = false }: { readonly coordinator?: boolean }) {
  const name = text(coordinator ? 'coordinator.notices' : 'navigation.bell');
  const { principal } = useUiSession();
  const asks = onlyCoordinator(principal);
  const { concession } = useNotificationsContext();
  const query = useNotificationsRead(
    'GET /notifications',
    { status: 'unread', all_pages: true, ...(asks ? { asks } : {}) },
    (signal) => readNotificationPages(Infinity, signal, { unread: true, asks }),
    true,
  );
  const items = query.error === null ? query.data?.items : undefined;
  const count = coordinator ? items?.filter(({ own }) => !own).length : items?.length;
  if (concession !== null) return <span>{text('scr15.own_without_concession')}</span>;
  if (coordinator && count !== undefined)
    return (
      <Link className={styles.bellLink} to="/notifications" data-part="notices">
        {name}
        <span role="status" aria-live="polite" aria-atomic="true" data-unread={String(count)}>
          {count > 0 && (
            <>
              <span className={styles.bellCount} aria-hidden="true">
                {count}
              </span>
              <span className={styles.hidden}>
                : {count}{' '}
                {text(asks ? 'coordinator.notices.count' : 'coordinator.notices.count_all')}
              </span>
            </>
          )}
        </span>
      </Link>
    );
  return (
    <div className={styles.bell}>
      <Link className={styles.bellLink} to="/notifications" aria-label={name}>
        {name}
      </Link>
      <span
        className={count === undefined ? styles.bellUnavailable : styles.bellBadge}
        role="status"
        aria-live="polite"
        aria-atomic="true"
        data-unread={count === undefined ? undefined : String(count)}
      >
        {count === undefined
          ? text('scr15.count_unavailable')
          : `${text('scr15.unread')}: ${String(count)}`}
      </span>
      {count === undefined && query.error !== null ? <NotificationsRefresh query={query} /> : null}
    </div>
  );
}
