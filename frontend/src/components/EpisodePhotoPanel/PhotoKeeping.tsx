/**
 * Hasta cuándo se conservan las fotos de un hallazgo, y que se borraron (R-3, A-148).
 *
 * El día y el porqué los da el servidor con cada lectura (`kept_until`, `kept_rule`): salen de en qué
 * va el caso, así que cambian al responder. Aquí no se calcula ningún plazo.
 */
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import type { FindingPhoto } from '@/ports/findingPhotos';
import { text } from '@/texts';

import styles from './EpisodePhotoPanel.module.css';

const RULES: ReadonlySet<string> = new Set([
  'confirmed',
  'while_open',
  'unanswered',
  'not_confirmed',
  'unknown',
]);

const DAY = new Intl.DateTimeFormat('es-CO', { dateStyle: 'long', timeZone: 'UTC' });

/** `2031-12-17` → «17 de diciembre de 2031»; `null` si no es un día. */
function dayText(day: string): string | null {
  const at = /^\d{4}-\d{2}-\d{2}$/.test(day) ? Date.parse(`${day}T00:00:00Z`) : Number.NaN;
  return Number.isFinite(at) ? DAY.format(at) : null;
}

export function PhotoKeeping({
  photo,
}: {
  readonly photo: Pick<FindingPhoto, 'kept_until' | 'kept_rule'>;
}) {
  // Una regla que esta consola no conoce (o que falta) se dice como «no se sabe»: nunca se calla.
  const rule = RULES.has(photo.kept_rule) ? photo.kept_rule : 'unknown';
  // Un día que no se puede leer se dice sin fecha: nunca una fecha inventada.
  const until = photo.kept_until === null ? null : dayText(photo.kept_until);
  return (
    <div className={styles.keeping} data-part="photo_keeping" data-rule={rule}>
      <p>
        {until === null || rule === 'unknown'
          ? text(`episode_photo_panel.keeping.${rule === 'while_open' ? 'while_open' : 'undated'}`)
          : text('episode_photo_panel.keeping.until').replace('{day}', until)}
      </p>
      <p className={styles.keeping_why}>
        {text(`episode_photo_panel.keeping.why.${rule}`)}{' '}
        {text('episode_photo_panel.keeping.rest_stays')}
      </p>
    </div>
  );
}

/**
 * Ya no hay fotos porque cumplieron su plazo. La fecha es la de la constancia del borrado; mientras
 * no la hay, se dice que se borrarán, nunca «se borraron hoy».
 */
export function PhotosGone({
  deletedAt,
  timeZone,
}: {
  readonly deletedAt: string | null;
  readonly timeZone: string;
}) {
  if (deletedAt === null)
    return (
      <div className={styles.keeping} data-part="photos_gone" data-state="due">
        <p>{text('episode_photo_panel.gone.due')}</p>
        <p className={styles.keeping_why}>{text('episode_photo_panel.keeping.rest_stays')}</p>
      </div>
    );
  return (
    <div className={styles.keeping} data-part="photos_gone" data-state="deleted">
      <p>
        {text('episode_photo_panel.gone.when')}{' '}
        <TimestampWithOffset instant={deletedAt} timeZone={timeZone} dateOnly />
      </p>
      <p className={styles.keeping_why}>
        {text('episode_photo_panel.gone.why')} {text('episode_photo_panel.keeping.rest_stays')}
      </p>
    </div>
  );
}
