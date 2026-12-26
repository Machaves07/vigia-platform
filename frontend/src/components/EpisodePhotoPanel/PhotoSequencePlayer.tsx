/**
 * Reproductor de la secuencia de fotos del hallazgo (TASK-624; V3.4; A-128 §6; UI-26; BR-APP-58;
 * BR-LAZ-06), con el aspecto de SCR-06: la foto a la izquierda, con «Imagen difuminada
 * automáticamente», y los datos del tramo a la derecha.
 *
 * - **Una lectura por tramo.** La secuencia de un registro (tramo) llega entera en **una**
 *   petición (`GET …/photos/sequence?record_id=`, hasta 21 fotos, cada una con su imagen): una
 *   entrada de auditoría por petición, sin reintentos ni caché (`UNCACHED_READS`). Un tramo se pide
 *   al llegar a él, nunca antes; el doble montaje de `StrictMode` no repite la petición. Volver a
 *   pedirla tras un fallo es un gesto («Volver a pedir las fotos»).
 * - **Orden** (O-77): el de la respuesta, cronológico por la hora del cuadro tal como se presenta;
 *   la foto de mayor confianza va en su sitio, con su papel. Aquí no se reordena: con las horas
 *   agregadas de una zona unipersonal solo el servidor sabe desempatar sin decir de más.
 * - **Reproducción.** Una foto por segundo del reloj inyectado, sin bucle: se detiene en la última
 *   foto del último tramo y pasa de un tramo al siguiente en orden. Empieza reproduciendo, salvo
 *   con `prefers-reduced-motion`, que empieza en pausa. Una foto sin imagen (retirada, sin cuadro
 *   o sin integridad) muestra su aviso en su posición y la reproducción la salta.
 * - **Paso a paso y teclado.** «Foto anterior» y «Foto siguiente» recorren todas las posiciones,
 *   también las que no tienen imagen; en el reproductor, espacio reproduce o pausa y las flechas
 *   izquierda y derecha retroceden y avanzan. La posición («Tramo t de T · Foto n de N», la hora
 *   de la foto y su papel) se anuncia en una región `aria-live` educada mientras se navega o está
 *   en pausa, y en silencio (`off`) mientras se reproduce, para no anunciar una foto por segundo.
 * - **Tramo que ya no está.** Si la secuencia de un tramo responde `not_found`, su aviso queda en
 *   su posición y la reproducción sigue con el siguiente tramo.
 * - **Horas.** Las de cada foto, como las entrega el servidor: en una zona unipersonal llegan
 *   agregadas a la ventana de la zona y se marcan así (BR-LAZ-06).
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent, ReactNode } from 'react';

import { BlurredEpisodePhoto } from '@/components/BlurredEpisodePhoto/BlurredEpisodePhoto';
import { NoticeStack } from '@/components/NoticeStack/NoticeStack';
import type { Notice } from '@/components/NoticeStack/notice';
import { plantTime } from '@/components/TimestampWithOffset/format';
import {
  readFindingPhotoSequence,
  type FindingPhoto as Photo,
  type SequencePhoto,
} from '@/ports/findingPhotos';
import { isPortError } from '@/ports/shared';
import type { Clock, TimerHandle } from '@/state/clock';
import { text } from '@/texts';

import { Enlargeable } from './Enlargeable';
import { EpisodePhotoPanel, type InstantView } from './EpisodePhotoPanel';
import styles from './EpisodePhotoPanel.module.css';
import type { TimeInZone } from './TimeInZone';

/** Un ritmo de una foto por segundo (cada foto del nodo está ~3 s después de la anterior). */
const FRAME_MS = 1_000;
const JPEG = 'image/jpeg';
const REDUCED_MOTION = '(prefers-reduced-motion: reduce)';

/** Un tramo del episodio (un registro): sus fotos (metadatos) y su número en la pantalla. */
export interface SequenceSegment {
  readonly recordId: string;
  /** El tramo como se numera en la pantalla («Registro 2» → 2); `null` si no se conoce. */
  readonly segment: number | null;
  readonly photos: readonly Photo[];
}

type Load =
  | { readonly kind: 'loading' }
  | {
      readonly kind: 'ready';
      readonly photos: readonly SequencePhoto[];
      readonly aggregated: boolean;
    }
  | { readonly kind: 'gone' }
  | { readonly kind: 'failed' };

const LOADING: Load = { kind: 'loading' };
const GONE: Load = { kind: 'gone' };
const NO_PHOTOS: readonly SequencePhoto[] = [];

export interface PhotoSequencePlayerProps {
  readonly findingStateId: string;
  /** Los tramos del episodio, en orden de tramo. */
  readonly segments: readonly SequenceSegment[];
  readonly timeZone: string;
  /** Horas agregadas (zona unipersonal) según el detalle; la secuencia lo confirma. */
  readonly aggregated: boolean;
  readonly clock: Clock;
  readonly instant: InstantView;
  /** Los datos de la foto, a su lado (por omisión) o plegados debajo. */
  readonly facts?: 'beside' | 'folded';
  /**
   * `stage` (A-141): la foto primero, 16:9 a todo el ancho y ampliable, y debajo la tira de la
   * secuencia; por omisión, los botones encima.
   */
  readonly layout?: 'controls' | 'stage';
  /** El tiempo en zona del episodio (A-153); `null` o ausente deja las duraciones de antes. */
  readonly inZone?: TimeInZone | null;
}

function reducedMotion(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia(REDUCED_MOTION).matches;
}

function isNotFound(error: unknown): boolean {
  return (
    isPortError(error) && error.failure.kind === 'http' && error.failure.error.code === 'not_found'
  );
}

function aborted(error: unknown): boolean {
  return isPortError(error) && error.failure.kind === 'aborted';
}

/** La imagen se puede mostrar: llegó y pasó la comprobación de integridad. */
function showable(photo: SequencePhoto): boolean {
  return photo.image_base64 !== null && !photo.integrity_failed;
}

/** El JPEG de la secuencia; `null` si el base64 no se puede leer (UI-26 lo muestra como fallo). */
function jpegOf(base64: string): Blob | null {
  let binary: string;
  try {
    binary = atob(base64);
  } catch {
    return null;
  }
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
  return new Blob([bytes], { type: JPEG });
}

/** «hh:mm:ss» de la hora de la foto en la zona de la planta, o `null` si no se puede dar. */
function clockTime(instant: string, timeZone: string): string | null {
  const value = plantTime(instant, timeZone);
  return value === null ? null : value.local.slice(-8);
}

function noticeOf(error: unknown, id: string): Notice {
  if (isPortError(error) && error.failure.kind === 'http')
    return { id, error: error.failure.error };
  return { id, error: { code: 'temporarily_unavailable', status: 0 } };
}

function Message({ textKey }: { readonly textKey: string }) {
  return (
    <p className={styles.message} data-part="photo_notice" data-text-key={textKey}>
      {text(textKey)}
    </p>
  );
}

export function PhotoSequencePlayer({
  findingStateId,
  segments,
  timeZone,
  aggregated,
  clock,
  instant,
  facts = 'beside',
  layout = 'controls',
  inZone = null,
}: PhotoSequencePlayerProps) {
  const [segmentIndex, setSegmentIndex] = useState(0);
  const [photoIndex, setPhotoIndex] = useState(0);
  const [playing, setPlaying] = useState(() => !reducedMotion());
  const [loads, setLoads] = useState<Readonly<Record<string, Load>>>({});
  const [attempts, setAttempts] = useState<Readonly<Record<string, number>>>({});
  const [notices, setNotices] = useState<readonly Notice[]>([]);
  /** Peticiones hechas (`recordId#intento`): una por tramo y apertura, también en StrictMode. */
  const requestedRef = useRef(new Set<string>());
  const controllersRef = useRef(new Set<AbortController>());
  const liveRef = useRef(true);
  const counter = useRef(0);

  const segment = segments[Math.min(segmentIndex, segments.length - 1)];
  const recordId = segment?.recordId ?? null;
  const attempt = recordId === null ? 0 : (attempts[recordId] ?? 0);
  const load: Load = recordId === null ? GONE : (loads[recordId] ?? LOADING);

  // Pide la secuencia del tramo al llegar a él: una vez por intento.
  useEffect(() => {
    liveRef.current = true;
    const controllers = controllersRef.current;
    if (recordId === null) return undefined;
    const key = `${recordId}#${String(attempt)}`;
    if (!requestedRef.current.has(key)) {
      requestedRef.current.add(key);
      const controller = new AbortController();
      controllers.add(controller);
      readFindingPhotoSequence(findingStateId, recordId, controller.signal).then(
        (sequence) => {
          controllers.delete(controller);
          if (!liveRef.current) return;
          setLoads((previous) => ({
            ...previous,
            [recordId]: {
              kind: 'ready',
              photos: sequence.photos,
              aggregated: sequence.time_aggregated,
            },
          }));
        },
        (error: unknown) => {
          controllers.delete(controller);
          if (!liveRef.current || aborted(error)) return;
          if (isNotFound(error)) {
            setLoads((previous) => ({ ...previous, [recordId]: { kind: 'gone' } }));
            return;
          }
          counter.current += 1;
          const notice = noticeOf(error, `photo-sequence-${String(counter.current)}`);
          setNotices((previous) => [...previous, notice]);
          setLoads((previous) => ({ ...previous, [recordId]: { kind: 'failed' } }));
          setPlaying(false);
        },
      );
    }
    return () => {
      liveRef.current = false;
      // StrictMode vuelve a montar en el acto: solo un desmontaje real cancela lo que está en vuelo.
      queueMicrotask(() => {
        if (liveRef.current) return;
        for (const controller of controllers) controller.abort();
      });
    };
  }, [findingStateId, recordId, attempt]);

  const photos = useMemo(() => (load.kind === 'ready' ? load.photos : NO_PHOTOS), [load]);
  const current = photos[Math.min(photoIndex, Math.max(photos.length - 1, 0))];
  const lastSegment = segmentIndex >= segments.length - 1;

  /** La siguiente posición con imagen: en este tramo o, si no queda, el principio del siguiente. */
  const advance = useCallback(() => {
    const next = photos.findIndex((photo, index) => index > photoIndex && showable(photo));
    if (next >= 0) {
      setPhotoIndex(next);
      return;
    }
    if (!lastSegment) {
      setSegmentIndex((value) => value + 1);
      setPhotoIndex(0);
      return;
    }
    setPlaying(false);
  }, [photos, photoIndex, lastSegment]);

  const advanceRef = useRef(advance);
  useLayoutEffect(() => {
    advanceRef.current = advance;
  });

  // Una foto por segundo mientras se reproduce y el tramo está listo; una posición sin imagen se
  // salta en el acto (también la primera de un tramo al llegar a él).
  // Un tramo que ya no está (not_found) también se salta en el acto: la reproducción no se detiene.
  const skip = load.kind === 'gone' || (current !== undefined && !showable(current));
  useEffect(() => {
    if (!playing || (load.kind !== 'ready' && load.kind !== 'gone')) return undefined;
    const handle: TimerHandle = clock.setTimeout(
      () => {
        advanceRef.current();
      },
      skip ? 0 : FRAME_MS,
    );
    return () => {
      clock.clearTimeout(handle);
    };
  }, [playing, load.kind, segmentIndex, photoIndex, skip, clock]);

  const step = useCallback(
    (delta: -1 | 1) => {
      setPlaying(false);
      const target = photoIndex + delta;
      if (target >= 0 && target < photos.length) {
        setPhotoIndex(target);
        return;
      }
      if (delta === 1 && !lastSegment) {
        setSegmentIndex((value) => value + 1);
        setPhotoIndex(0);
        return;
      }
      if (delta === -1 && segmentIndex > 0) {
        const previous = segments[segmentIndex - 1];
        const loaded = previous === undefined ? undefined : loads[previous.recordId];
        setSegmentIndex((value) => value - 1);
        setPhotoIndex(loaded?.kind === 'ready' ? Math.max(loaded.photos.length - 1, 0) : 0);
      }
    },
    [photoIndex, photos.length, lastSegment, segmentIndex, segments, loads],
  );

  const togglePlay = useCallback(() => {
    if (playing) {
      setPlaying(false);
      return;
    }
    // Reproducir desde la última foto del último tramo vuelve a empezar ese tramo.
    if (lastSegment && photoIndex >= photos.length - 1) setPhotoIndex(0);
    setPlaying(true);
  }, [playing, lastSegment, photoIndex, photos.length]);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const onButton = event.target instanceof HTMLButtonElement;
    if (event.key === ' ' && !onButton) {
      event.preventDefault();
      togglePlay();
    } else if (event.key === 'ArrowRight') {
      event.preventDefault();
      step(1);
    } else if (event.key === 'ArrowLeft') {
      event.preventDefault();
      step(-1);
    }
  };

  // Las imágenes de la secuencia ya llegaron: UI-26 las «pide» a este mapa, sin otra petición.
  const blobs = useMemo(
    () =>
      new Map(
        photos.flatMap((photo) => {
          const blob = photo.image_base64 === null ? null : jpegOf(photo.image_base64);
          return blob === null ? [] : [[photo.photo_id, blob] as const];
        }),
      ),
    [photos],
  );
  const requestImage = useCallback(
    (photoId: string): Promise<Blob> => {
      const blob = blobs.get(photoId);
      return blob === undefined
        ? Promise.reject(new TypeError('Foto sin imagen.'))
        : Promise.resolve(blob);
    },
    [blobs],
  );

  if (segment === undefined) return null;
  const metadata =
    (current === undefined
      ? undefined
      : segment.photos.find((photo) => photo.photo_id === current.photo_id)) ?? segment.photos[0];
  const timesAggregated = load.kind === 'ready' ? load.aggregated : aggregated;
  const frameAt = current?.frame_at ?? null;
  // Una hora aproximada va sin segundos.
  const exact = frameAt === null ? null : clockTime(frameAt, timeZone);
  const at = exact !== null && timesAggregated ? exact.slice(0, 5) : exact;
  const of = text('episode_photo_panel.finding.of');
  const role =
    current?.photo_role === 'peak'
      ? 'episode_photo_panel.finding.role_peak'
      : 'episode_photo_panel.finding.role_burst';

  let frame: ReactNode;
  if (load.kind === 'loading') {
    frame = (
      <p
        className={styles.message}
        role="status"
        data-text-key="episode_photo_panel.sequence.loading"
      >
        {text('episode_photo_panel.sequence.loading')}
      </p>
    );
  } else if (load.kind === 'failed') {
    frame = (
      <div className={styles.placeholder} data-part="photo_placeholder">
        <button
          type="button"
          className={styles.button}
          data-part="request_sequence_again"
          onClick={() => {
            if (recordId === null) return;
            setAttempts((previous) => ({ ...previous, [recordId]: (previous[recordId] ?? 0) + 1 }));
            setLoads((previous) => ({ ...previous, [recordId]: { kind: 'loading' } }));
          }}
        >
          {text('episode_photo_panel.sequence.request_again')}
        </button>
      </div>
    );
  } else if (load.kind === 'gone' || current === undefined) {
    frame = <Message textKey="episode_photo_panel.finding.gone" />;
  } else if (current.integrity_failed) {
    frame = <Message textKey="episode_photo_panel.sequence.integrity_failed" />;
  } else if (current.image_base64 === null && current.image_absent_reason === null) {
    frame = <Message textKey="episode_photo_panel.finding.gone" />;
  } else {
    frame = (
      <BlurredEpisodePhoto
        key={current.photo_id}
        photoId={current.photo_id}
        hasImage={current.image_base64 !== null}
        absentReason={current.image_absent_reason}
        alt={text(
          current.photo_role === 'peak'
            ? 'episode_photo_panel.finding.alt_peak'
            : 'episode_photo_panel.finding.alt_burst',
        )}
        notice="finding"
        requestImage={requestImage}
      />
    );
  }

  const ready = load.kind === 'ready' && photos.length > 0;
  const atStart = segmentIndex === 0 && photoIndex === 0;
  const atEnd = lastSegment && photoIndex >= photos.length - 1;
  const controls = (
    <div
      className={styles.player}
      role="toolbar"
      aria-label={text('episode_photo_panel.finding.navigation')}
      aria-keyshortcuts="Space ArrowLeft ArrowRight"
      tabIndex={0}
      onKeyDown={onKeyDown}
      data-part="sequence_player"
    >
      <div className={styles.navigation} data-part="photo_navigation">
        <button
          type="button"
          className={styles.button}
          data-part="previous_photo"
          disabled={atStart}
          onClick={() => {
            step(-1);
          }}
        >
          {text('episode_photo_panel.finding.previous')}
        </button>
        <button
          type="button"
          className={styles.button}
          data-part="play_pause"
          data-playing={playing ? 'true' : 'false'}
          disabled={!ready}
          onClick={togglePlay}
        >
          {text(
            playing ? 'episode_photo_panel.sequence.pause' : 'episode_photo_panel.sequence.play',
          )}
        </button>
        <button
          type="button"
          className={styles.button}
          data-part="next_photo"
          disabled={atEnd && load.kind !== 'loading'}
          onClick={() => {
            step(1);
          }}
        >
          {text('episode_photo_panel.finding.next')}
        </button>
      </div>
      <p
        className={styles.position}
        aria-live={playing ? 'off' : 'polite'}
        data-part="photo_position"
      >
        {segments.length > 1 && (
          <>
            <span data-part="segment_count">
              {`${text('episode_photo_panel.sequence.segment')} ${String(segmentIndex + 1)} ${of} ${String(
                segments.length,
              )}`}
            </span>
            {' · '}
          </>
        )}
        {ready && current !== undefined && (
          <>
            <span data-part="photo_count">
              {`${text('episode_photo_panel.finding.position')} ${String(
                Math.min(photoIndex, photos.length - 1) + 1,
              )} ${of} ${String(photos.length)}`}
            </span>
            {at !== null && (
              <>
                {' · '}
                <span data-part="photo_time">{at}</span>
                {timesAggregated && (
                  <>
                    {' '}
                    <span
                      data-part="photo_time_aggregated"
                      data-text-key="episode_photo_panel.aggregated"
                    >
                      ({text('episode_photo_panel.aggregated')})
                    </span>
                  </>
                )}
              </>
            )}
            {' · '}
            <span data-part="photo_role" data-text-key={role}>
              {text(role)}
            </span>
          </>
        )}
      </p>
    </div>
  );

  return metadata === undefined ? null : (
    <EpisodePhotoPanel
      mode="finding"
      facts={facts}
      photo={metadata}
      segment={segment.segment}
      durationMs={metadata.episode_duration_ms}
      conditionMs={metadata.condition_duration_ms}
      inZone={inZone}
      single={timesAggregated}
      instant={instant}
      media={
        <div className={styles.media} data-part="photo_media">
          {layout === 'stage' ? (
            <Enlargeable
              onEnlarge={() => {
                setPlaying(false);
              }}
            >
              {frame}
            </Enlargeable>
          ) : null}
          {controls}
          {layout === 'stage' ? null : frame}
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
