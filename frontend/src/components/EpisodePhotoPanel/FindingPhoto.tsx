/**
 * La foto del hallazgo con el aspecto de SCR-06 (TASK-590 y TASK-624; A-128 §1, §3 y §6; UI-26;
 * BR-APP-58), en la clasificación (SCR-09), el detalle (SCR-08) y la ficha de vida.
 *
 * - **Cuándo se pide.** Cada petición deja una entrada de auditoría: con `request="on_mount"` (la
 *   clasificación y el registro ancla del detalle) se pide al montar, una vez por apertura (el
 *   doble montaje de `StrictMode` no la repite); con `request="on_gesture"` (los demás tramos del
 *   detalle), solo con «Ver foto» o «Ver fotos»; con `folded` (la ficha), el panel entero espera
 *   al gesto.
 * - **El orden** de las fotos es el que da el servidor (cronológico, O-77): aquí no se reordena.
 *   La portada es la de mayor confianza por su papel (`photo_role`), no por su posición.
 * - **Una foto** (el registro solo trae la `0`): la imagen sola, con `readFindingPhotoImage`, como
 *   en TASK-590.
 * - **Más de una** (la `0` y la ráfaga, hasta 21 por registro, o varios tramos del episodio con
 *   `episode`): el reproductor (`PhotoSequencePlayer`) pide la secuencia entera de cada tramo en
 *   **una** lectura al llegar a él, y nunca cada imagen por separado.
 * - **Avisos en el bloque de la foto** (el resto del hallazgo sigue en pantalla): sin fotos, sin
 *   `evidence.read` (sin pedir nada), `not_found` («La foto ya no está disponible»; a diferencia de
 *   SCR-06, no saca de la pantalla) y lo transitorio en la pila de UI-19, con el gesto de volver a
 *   pedir.
 */
import { useCallback, useEffect, useRef, useState } from 'react';

import { BlurredEpisodePhoto } from '@/components/BlurredEpisodePhoto/BlurredEpisodePhoto';
import { NoticeStack } from '@/components/NoticeStack/NoticeStack';
import type { Notice } from '@/components/NoticeStack/notice';
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { readFindingPhotoImage, type FindingPhoto as Photo } from '@/ports/findingPhotos';
import { isPortError } from '@/ports/shared';
import type { Clock } from '@/state/clock';
import { text } from '@/texts';

import { Enlargeable } from './Enlargeable';
import { EpisodePhotoPanel } from './EpisodePhotoPanel';
import styles from './EpisodePhotoPanel.module.css';
import { PhotoKeeping, PhotosGone } from './PhotoKeeping';
import { PhotoSequencePlayer, type SequenceSegment } from './PhotoSequencePlayer';
import type { TimeInZone } from './TimeInZone';

export interface FindingPhotoProps {
  readonly findingStateId: string;
  /** El registro (tramo) cuyas fotos se muestran. */
  readonly recordId: string;
  /** Las fotos del registro (`RecordOut.photos` o `TimelineMilestoneOut.photos`). */
  readonly photos: readonly Photo[];
  /** El tramo como se numera en la pantalla («Registro 2» → 2); `null` si no se conoce. */
  readonly segment: number | null;
  /**
   * Todos los tramos del episodio, en orden de tramo (la clasificación): con más de uno, el
   * reproductor los recorre en orden, una lectura por tramo. Sin él, solo este registro.
   */
  readonly episode?: readonly SequenceSegment[];
  /** La sesión tiene `evidence.read`: sin él, el aviso del rol y ninguna petición. */
  readonly canView: boolean;
  /** `on_mount`: se pide al montar; `on_gesture`: solo con «Ver foto» o «Ver fotos». */
  readonly request: 'on_mount' | 'on_gesture';
  /** El panel entero plegado hasta el gesto (la ficha de vida). */
  readonly folded?: boolean;
  /** Las que hubo y se borraron al cumplir su plazo, si ya no queda ninguna. */
  readonly gone?: { readonly deleted_at: string | null } | null;
  readonly timeZone: string;
  /** Horas agregadas por el servidor (zona unipersonal). */
  readonly aggregated: boolean;
  readonly clock: Clock;
  readonly headingLevel: 2 | 3 | 4;
  /** Los datos de la foto, a su lado (por omisión) o plegados debajo. */
  readonly facts?: 'beside' | 'folded';
  /**
   * `stage` (A-141): la foto primero, 16:9 a todo el ancho y ampliable, y debajo la tira de la
   * secuencia; por omisión, los botones encima.
   */
  readonly layout?: 'controls' | 'stage';
  /**
   * El tiempo en zona del episodio (A-153), del detalle del hallazgo: el panel muestra «Entró»,
   * «Última vez vista» y «Tiempo en zona». `null` o ausente deja las duraciones de antes.
   */
  readonly inZone?: TimeInZone | null;
}

function isNotFound(error: unknown): boolean {
  return (
    isPortError(error) && error.failure.kind === 'http' && error.failure.error.code === 'not_found'
  );
}

/** El aviso de UI-19 de un fallo de la imagen; `null` si se canceló (cambio de pantalla). */
function noticeOf(error: unknown, id: string): Notice | null {
  if (isPortError(error)) {
    if (error.failure.kind === 'aborted') return null;
    if (error.failure.kind === 'http') return { id, error: error.failure.error };
  }
  return { id, error: { code: 'temporarily_unavailable', status: 0 } };
}

function Heading({ level, children }: { readonly level: 2 | 3 | 4; readonly children: string }) {
  if (level === 2) return <h2 className={styles.title}>{children}</h2>;
  if (level === 3) return <h3 className={styles.title}>{children}</h3>;
  return <h4 className={styles.title}>{children}</h4>;
}

function Message({ textKey }: { readonly textKey: string }) {
  return (
    <p className={styles.message} data-part="photo_notice" data-text-key={textKey}>
      {text(textKey)}
    </p>
  );
}

/** La portada: la foto de mayor confianza, esté donde esté; si no llegó, la primera. */
function coverOf(photos: readonly Photo[]): Photo | undefined {
  return photos.find((photo) => photo.photo_role === 'peak') ?? photos[0];
}

export function FindingPhoto({
  findingStateId,
  recordId,
  photos,
  segment,
  episode,
  canView,
  request,
  folded = false,
  gone = null,
  timeZone,
  aggregated,
  clock,
  headingLevel,
  facts = 'beside',
  layout = 'controls',
  inZone = null,
}: FindingPhotoProps) {
  const [opened, setOpened] = useState(request === 'on_mount' && !folded);
  const [unfolded, setUnfolded] = useState(!folded);
  const [missing, setMissing] = useState<ReadonlySet<string>>(() => new Set());
  const [notices, setNotices] = useState<readonly Notice[]>([]);
  const counter = useRef(0);
  const mediaRef = useRef<HTMLDivElement>(null);
  const focusMedia = useRef(false);

  useEffect(() => {
    if (!opened || !focusMedia.current) return;
    focusMedia.current = false;
    mediaRef.current?.focus();
  }, [opened]);

  const requestImage = useCallback(
    (photoId: string, signal: AbortSignal) =>
      readFindingPhotoImage(findingStateId, photoId, signal),
    [findingStateId],
  );

  const segments: readonly SequenceSegment[] =
    episode !== undefined && episode.length > 1 ? episode : [{ recordId, segment, photos }];
  const sequence = segments.reduce((total, item) => total + item.photos.length, 0) > 1;
  const shown = segments.find((item) => item.photos.length > 0);
  const current = shown === undefined ? undefined : coverOf(shown.photos);
  const photoId = current?.photo_id ?? null;

  // UI-26 guarda la última versión en una referencia y descarta lo que llega de una foto que ya no
  // se ve: no hace falta memorizarla.
  const onImageError = (error: unknown) => {
    if (isNotFound(error)) {
      if (photoId !== null) setMissing((previous) => new Set(previous).add(photoId));
      return;
    }
    counter.current += 1;
    const notice = noticeOf(error, `finding-photo-${String(counter.current)}`);
    if (notice !== null) setNotices((previous) => [...previous, notice]);
  };

  const title = text('episode_photo_panel.finding.title');
  if (current === undefined || shown === undefined) {
    return (
      <div className={styles.block} data-part="finding_photo">
        <Heading level={headingLevel}>{title}</Heading>
        {gone === null ? (
          <Message textKey="episode_photo_panel.finding.none" />
        ) : (
          <PhotosGone deletedAt={gone.deleted_at} timeZone={timeZone} />
        )}
      </div>
    );
  }

  const showKey = sequence
    ? 'episode_photo_panel.sequence.show'
    : 'episode_photo_panel.finding.show';
  const hideKey = sequence
    ? 'episode_photo_panel.sequence.hide'
    : 'episode_photo_panel.finding.hide';

  // Plegada (la ficha): el mismo botón abre y repliega, así que el foco no se pierde al pulsarlo.
  // Replegada, el panel queda montado y oculto: volver a abrirla no pide nada otra vez.
  const toggle = folded && (
    <p>
      <button
        type="button"
        className={styles.button}
        data-part="show_photo"
        aria-expanded={unfolded}
        onClick={() => {
          setUnfolded((previous) => !previous);
          setOpened(true);
        }}
      >
        {text(unfolded ? hideKey : showKey)}
      </button>
    </p>
  );

  if (!unfolded && !opened) {
    return (
      <div className={styles.block} data-part="finding_photo">
        <Heading level={headingLevel}>{title}</Heading>
        {toggle}
      </div>
    );
  }

  const instant = (value: string) => (
    <>
      <TimestampWithOffset instant={value} timeZone={timeZone} minutes={aggregated} />
      {aggregated && (
        <>
          {' '}
          <span data-part="aggregated" data-text-key="episode_photo_panel.aggregated">
            ({text('episode_photo_panel.aggregated')})
          </span>
        </>
      )}
    </>
  );

  const placeholder = (
    <div className={styles.placeholder} data-part="photo_placeholder">
      <button
        type="button"
        className={styles.button}
        data-part="show_photo"
        onClick={() => {
          // El botón desaparece con la foto: el foco pasa a la zona de la foto, no al documento.
          focusMedia.current = true;
          setOpened(true);
        }}
      >
        {text(showKey)}
      </button>
    </div>
  );

  let panel;
  if (sequence && canView && opened) {
    panel = (
      <div ref={mediaRef} tabIndex={-1} data-part="sequence_media">
        <PhotoSequencePlayer
          findingStateId={findingStateId}
          segments={segments}
          timeZone={timeZone}
          aggregated={aggregated}
          clock={clock}
          instant={instant}
          facts={facts}
          layout={layout}
          inZone={inZone}
        />
      </div>
    );
  } else {
    const image = !canView ? (
      <Message textKey="episode_photo_panel.finding.no_permission" />
    ) : missing.has(current.photo_id) ? (
      <Message textKey="episode_photo_panel.finding.gone" />
    ) : (sequence || current.has_image) && !opened ? (
      placeholder
    ) : (
      <BlurredEpisodePhoto
        photoId={current.photo_id}
        hasImage={current.has_image}
        absentReason={current.image_absent_reason}
        alt={text(
          current.photo_role === 'peak'
            ? 'episode_photo_panel.finding.alt_peak'
            : 'episode_photo_panel.finding.alt_burst',
        )}
        notice="finding"
        requestImage={requestImage}
        onImageError={onImageError}
      />
    );
    panel = (
      <EpisodePhotoPanel
        mode="finding"
        facts={facts}
        photo={current}
        segment={shown.segment}
        durationMs={current.episode_duration_ms}
        conditionMs={current.condition_duration_ms}
        inZone={inZone}
        single={aggregated}
        instant={instant}
        media={
          <div className={styles.media} ref={mediaRef} tabIndex={-1} data-part="photo_media">
            {layout === 'stage' &&
            canView &&
            current.has_image &&
            !missing.has(current.photo_id) ? (
              <Enlargeable>{image}</Enlargeable>
            ) : (
              image
            )}
            {notices.length > 0 && (
              <NoticeStack
                notices={notices}
                clock={clock}
                onDismiss={(id) => {
                  setNotices((previous) => previous.filter((notice) => notice.id !== id));
                }}
              />
            )}
          </div>
        }
      />
    );
  }

  return (
    <div className={styles.block} data-part="finding_photo" data-layout={layout}>
      {layout === 'controls' && <Heading level={headingLevel}>{title}</Heading>}
      {toggle}
      {folded ? (
        <div hidden={!unfolded} data-part="photo_fold">
          {panel}
          <PhotoKeeping photo={current} />
        </div>
      ) : (
        <>
          {panel}
          <PhotoKeeping photo={current} />
        </>
      )}
    </div>
  );
}
