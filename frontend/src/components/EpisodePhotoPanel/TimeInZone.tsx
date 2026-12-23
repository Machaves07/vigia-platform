/**
 * El tiempo en zona del episodio (A-153; BR-LAZ-118): de la primera a la última vez que se vio a
 * la persona en la zona, sin la espera de cierre del catálogo. Es la exposición del episodio; la
 * duración hasta el cierre del tramo o del episodio incluye esa espera y ya no se presenta como
 * duración de lo que pasó en la zona.
 *
 * - **Lectura tolerante.** Un detalle anterior a A-153 no trae los cuatro campos del episodio
 *   (`entered_at`, `last_seen_at`, `time_in_zone_ms`, `time_in_zone_approximate`). Si falta
 *   cualquiera, o llega con otro tipo, `timeInZoneOf` da `null` y la pantalla muestra lo de antes:
 *   aquí nada se calcula ni se rellena.
 * - **Aproximado.** Si la zona dejó de ser observable al cierre, el servidor no resta la espera y
 *   lo marca: la cifra va con «≈» y una aclaración en palabras, que es lo que lee un lector de
 *   pantalla (el símbolo va oculto para él).
 */
import { formatDuration } from '@/texts/duration';
import { text } from '@/texts';

/** El tiempo en zona tal como lo da el servidor, ya comprobado. */
export interface TimeInZone {
  readonly enteredAt: string;
  readonly lastSeenAt: string;
  readonly ms: number;
  readonly approximate: boolean;
}

/** Los cuatro campos del episodio (A-153), o `null` si la respuesta no los trae todos. */
export function timeInZoneOf(episode: unknown): TimeInZone | null {
  if (typeof episode !== 'object' || episode === null) return null;
  const fields = episode as Readonly<Record<string, unknown>>;
  const enteredAt = fields.entered_at;
  const lastSeenAt = fields.last_seen_at;
  const ms = fields.time_in_zone_ms;
  const approximate = fields.time_in_zone_approximate;
  if (typeof enteredAt !== 'string' || typeof lastSeenAt !== 'string') return null;
  if (typeof ms !== 'number' || formatDuration(ms) === null) return null;
  if (typeof approximate !== 'boolean') return null;
  return { enteredAt, lastSeenAt, ms, approximate };
}

/**
 * «38 s · sin la espera antes de cerrar»; aproximado, «≈ 38 s · cifra aproximada: …». Lleva
 * `data-approximate` y la clave de la aclaración para comprobarlo sin comparar subcadenas.
 */
export function TimeInZoneValue({ inZone }: { readonly inZone: TimeInZone }) {
  const hint = inZone.approximate
    ? 'episode_photo_panel.time_in_zone_approximate'
    : 'episode_photo_panel.time_in_zone_hint';
  return (
    <span data-part="time_in_zone" data-approximate={inZone.approximate}>
      {inZone.approximate && (
        <span aria-hidden="true" data-part="approximate_mark">
          {text('episode_photo_panel.approximate_mark')}{' '}
        </span>
      )}
      <span data-part="time_in_zone_value">{formatDuration(inZone.ms)}</span>
      {' · '}
      <span data-part="hint" data-text-key={hint}>
        {text(hint)}
      </span>
    </span>
  );
}
