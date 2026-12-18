/** RV-19: campos expresos; nunca cuerpos, imágenes ni objetos abiertos del aviso. */
import type { MouseEvent } from 'react';
import { Link } from 'react-router';
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { doorTo, type Door } from '@/pages/shared/observationDoor';
import type { NoticePlace, Origin } from '@/pages/shared/observationOrigin';
import type { Notification } from '@/ports/scr15Notifications';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import styles from './scr15.module.css';

/** Adónde lleva un aviso, con lo que necesita la pantalla para abrir justo eso. */
export interface NotificationDestination {
  readonly to: string;
  readonly state?: { readonly detection: string } | { readonly origin: Origin } | Door['state'];
}

/**
 * Solo destinos internos conocidos; un kind nuevo no se interpreta como URL. `steps`: la sesión abre
 * la observación en sus cuatro pasos (el coordinador SST, A-141) y vuelve a `place`.
 */
export function notificationDestination(
  item: Notification,
  steps = false,
  place?: NoticePlace,
): NotificationDestination | null {
  const to = path(item);
  const { observation, deep_link_ref: link } = item;
  const from: Origin = { from: 'notices', ...(place === undefined ? {} : { notice: place }) };
  if (
    steps &&
    (link.kind === 'finding' || link.kind === 'queue_item') &&
    (observation?.subject_kind === 'finding' || observation?.subject_kind === 'detection')
  )
    return doorTo(
      {
        id: observation.finding_state_id,
        zoneId: observation.zone_id,
        day: observation.day,
        // Una dudosa no está en el día medido: se abre con su detalle (7E).
        ...(observation.subject_kind === 'detection' ? { doubtful: true } : {}),
      },
      from,
    );
  if (link.kind === 'queue_item') return { to: '/review-queue', state: { detection: link.id } };
  if (to === null) return null;
  // Sin saber dónde está, la dirección lo resuelve al abrirse, y sabe de dónde se vino.
  return steps && link.kind === 'finding' ? { to, state: { origin: from } } : { to };
}

function path(item: Notification): string | null {
  const id = encodeURIComponent(item.deep_link_ref.id);
  switch (item.deep_link_ref.kind) {
    case 'finding':
      return item.event_name === 'action_assigned' || item.event_name === 'action_evidence_added'
        ? `/findings/${id}/loop`
        : `/findings/${id}`;
    // U-04 solo facilita el paquete, no su zona ni su periodo: se abre el selector mensual, sin un
    // identificador en la dirección que nadie leería.
    case 'package':
      return '/zones/monthly';
    case 'export':
      return `/exports?export_id=${id}`;
    case 'zone':
      // No hay destino común a todos los destinatarios; SCR-16 exige otro permiso.
      return null;
    case 'node':
      return `/fleet/nodes/${id}`;
    case 'organization':
      return '/admin/organization';
    default:
      return null;
  }
}

/**
 * Un aviso en pocas líneas (VIG-366): sin la fila «Zona no facilitada» (el aviso no la trae) y la
 * hora en la zona de la planta del alcance, no en UTC.
 */
export function NotificationView({
  item,
  timeZone,
  destination = notificationDestination(item),
  onOpen,
}: {
  readonly item: Notification;
  readonly timeZone: string;
  readonly destination?: NotificationDestination | null;
  readonly onOpen?: (event: MouseEvent<HTMLAnchorElement>) => void;
}) {
  return (
    <dl className={styles.facts}>
      <dt>{text('scr15.type')}</dt>
      <dd>{item.title_es}</dd>
      <dt>{text('scr15.level')}</dt>
      <dd>{label('notification_urgency', item.urgency)}</dd>
      <dt>{text('scr15.moment')}</dt>
      <dd>
        <TimestampWithOffset instant={item.created_at} timeZone={timeZone} />
      </dd>
      <dt>{text('scr15.status')}</dt>
      <dd>{text(item.read_at === null ? 'scr15.unread' : 'scr15.read')}</dd>
      <dt>{text('scr15.origin')}</dt>
      <dd>
        {destination === null ? (
          text(
            item.deep_link_ref.kind === 'unavailable'
              ? 'scr15.observation_unavailable'
              : 'scr15.origin_unavailable',
          )
        ) : (
          <Link
            to={destination.to}
            {...(destination.state === undefined ? {} : { state: destination.state })}
            data-part="open"
            onClick={onOpen}
          >
            {text('scr15.open_origin')}
          </Link>
        )}
      </dd>
    </dl>
  );
}
