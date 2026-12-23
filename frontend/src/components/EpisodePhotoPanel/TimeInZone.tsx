/**
 * El tiempo en zona del episodio (A-153; BR-LAZ-118): de la primera a la última vez que se vio a
 * la persona en la zona, sin la espera de cierre del catálogo. Es la exposición del episodio; la
 * duración hasta el fin del tramo o del episodio incluye esa espera y ya no se presenta como
 * duración de lo que pasó en la zona.
 *
 * - **Lectura tolerante.** Un detalle anterior a A-153 no trae los cuatro campos del episodio
 *   (`entered_at`, `last_seen_at`, `time_in_zone_ms`, `time_in_zone_approximate`). Si falta
 *   cualquiera, o llega con otro tipo (también `continues_open`), `timeInZoneOf` da `null` y la
 *   pantalla muestra lo de antes: aquí nada se calcula ni se rellena.
 * - **Sigue abierto** (`continues_open`): el último tramo se cortó por el máximo y la persona sigue
 *   dentro. No hay espera ni fin: la cifra es «hasta ahora» y la última vez vista es lo último
 *   recibido.
 * - **Aproximado.** Cuando el servidor no pudo descontar con certeza la espera de cierre (la zona
 *   dejó de ser observable, no se pudo leer la cobertura, no regía catálogo o la espera supera al
 *   episodio), la cifra y la última vez vista van con «≈» y una aclaración en palabras, que es lo
 *   que lee un lector de pantalla (el símbolo va oculto para él). La aclaración no afirma la causa.
 */
import type { ReactNode } from 'react';

import { formatDuration } from '@/texts/duration';
import { text } from '@/texts';

/** El tiempo en zona tal como lo da el servidor, ya comprobado. */
export interface TimeInZone {
  readonly enteredAt: string;
  readonly lastSeenAt: string;
  readonly ms: number;
  readonly approximate: boolean;
  /** El episodio sigue abierto (`continues_open`): sin espera ni fin todavía. */
  readonly continues: boolean;
}

/** Los campos del episodio (A-153), o `null` si la respuesta no los trae todos. */
export function timeInZoneOf(episode: unknown): TimeInZone | null {
  if (typeof episode !== 'object' || episode === null) return null;
  const fields = episode as Readonly<Record<string, unknown>>;
  const enteredAt = fields.entered_at;
  const lastSeenAt = fields.last_seen_at;
  const ms = fields.time_in_zone_ms;
  const approximate = fields.time_in_zone_approximate;
  const continues = fields.continues_open;
  if (typeof enteredAt !== 'string' || typeof lastSeenAt !== 'string') return null;
  if (typeof ms !== 'number' || formatDuration(ms) === null) return null;
  if (typeof approximate !== 'boolean' || typeof continues !== 'boolean') return null;
  return { enteredAt, lastSeenAt, ms, approximate, continues };
}

/** Un valor con su aclaración breve: «12,5 s · dato aparte: …». */
export function Hinted({
  hint,
  children,
}: {
  readonly hint: string;
  readonly children: ReactNode;
}) {
  return (
    <>
      {children}
      {' · '}
      <span data-part="hint" data-text-key={hint}>
        {text(hint)}
      </span>
    </>
  );
}

function Mark({ shown }: { readonly shown: boolean }) {
  if (!shown) return null;
  return (
    <span aria-hidden="true" data-part="approximate_mark">
      {text('episode_photo_panel.approximate_mark')}{' '}
    </span>
  );
}

/**
 * «38 s · sin la espera de cierre»; sigue abierto, «38 s · hasta ahora: el episodio sigue»;
 * aproximado, «≈ 38 s · cifra aproximada: …». Lleva `data-approximate`, `data-continues` y la
 * clave de la aclaración para comprobarlo sin comparar subcadenas.
 */
export function TimeInZoneValue({ inZone }: { readonly inZone: TimeInZone }) {
  const hint = inZone.continues
    ? 'episode_photo_panel.time_in_zone_open'
    : inZone.approximate
      ? 'episode_photo_panel.time_in_zone_approximate'
      : 'episode_photo_panel.time_in_zone_hint';
  return (
    <span
      data-part="time_in_zone"
      data-approximate={inZone.approximate}
      data-continues={inZone.continues}
    >
      <Mark shown={inZone.approximate} />
      <Hinted hint={hint}>
        <span data-part="time_in_zone_value">{formatDuration(inZone.ms)}</span>
      </Hinted>
    </span>
  );
}

/**
 * La última vez vista (`instant`, ya pintado): aproximada, con «≈» y su aclaración (puede ser el
 * fin del episodio); sigue abierto, «lo último recibido»; si no, sola.
 */
export function LastSeenValue({
  inZone,
  children,
}: {
  readonly inZone: TimeInZone;
  readonly children: ReactNode;
}) {
  const hint = inZone.continues
    ? 'episode_photo_panel.last_seen_open'
    : inZone.approximate
      ? 'episode_photo_panel.last_seen_approximate'
      : null;
  return (
    <span data-part="last_seen" data-approximate={inZone.approximate}>
      <Mark shown={inZone.approximate} />
      {hint === null ? children : <Hinted hint={hint}>{children}</Hinted>}
    </span>
  );
}
