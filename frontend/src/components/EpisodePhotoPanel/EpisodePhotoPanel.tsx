/**
 * Panel de la foto del episodio (TASK-590; A-128 §6; UI-26; BR-APP-58), extraído de «Episodio de
 * la sombra» de SCR-06 (TASK-574): la foto a la izquierda y, a la derecha, la hora del cuadro, la
 * cámara, lo que el tramo fue, la familia, el estándar, la confianza máxima, el tramo, sus
 * duraciones, su inicio y su cierre, cuándo se recibió, el vencimiento y el estado de la foto.
 *
 * - **Dos duraciones** (O-76): el nodo suele cerrar el tramo tras una espera sin presencia, que
 *   queda en el cierre y en la duración total. Por eso va antes el tiempo con la condición cierta
 *   y la total dice qué puede incluir. Sin el dato de la condición (la sombra), solo la total.
 * - **Tiempo en zona** (A-153): en el hallazgo, con el episodio del detalle, «Entró», «Última vez
 *   vista» y «Tiempo en zona», marcadas «(episodio)» y antes del tramo: son del episodio entero,
 *   mientras que el tramo, su condición, su inicio y su cierre son de la foto que se ve. La
 *   condición del tramo queda como dato aparte y la total del tramo deja de mostrarse. Sin esos
 *   campos, lo de antes.
 * - **Nombres, no identificadores** (O-76): la cámara por su código y el estándar por su título con
 *   su versión; el identificador o la versión sola, solo si el catálogo no los da.
 * - `commissioning` (SCR-06): las 13 filas de siempre, con «Habría sido» y «Vencimiento».
 * - `finding` (la foto del hallazgo en SCR-08 y SCR-09): «Clasificado como»; hasta cuándo se conserva
 *   va aparte y a la vista (`PhotoKeeping`). Las horas vienen tal como las da el servidor,
 *   agregadas en una zona unipersonal (BR-LAZ-06); la pantalla decide cómo se pintan (`instant`).
 *
 * Nada se calcula aquí salvo la presentación: la duración llega ya hecha (en SCR-06, fin menos
 * inicio del tramo que dio el servidor; en el hallazgo, `episode_duration_ms` y
 * `condition_duration_ms`). Las filas llevan
 * `data-part` y `data-text-key` para comprobarlas sin comparar subcadenas.
 */
import type { ReactNode } from 'react';

import { formatDuration } from '@/texts/duration';
import { label } from '@/texts/labels';
import { text } from '@/texts';

import styles from './EpisodePhotoPanel.module.css';
import { LastSeenValue, TimeInZoneValue, type TimeInZone } from './TimeInZone';

const CONFIDENCE = new Intl.NumberFormat('es-CO', { maximumFractionDigits: 2 });

/** Lo que el panel muestra de una foto: lo común a `EpisodePhotoOut` y `FindingPhotoOut`. */
export interface PanelPhoto {
  readonly frame_at: string | null;
  readonly started_at: string;
  readonly ended_at: string;
  readonly received_at: string;
  /** Solo la de puesta en marcha; la del hallazgo dice hasta cuándo en `PhotoKeeping`. */
  readonly expires_at?: string;
  readonly camera_id: string | null;
  readonly camera_code: string | null;
  readonly classified_as: string;
  readonly family: string;
  readonly standard: { readonly version: number; readonly title_es: string | null };
  readonly max_confidence: number;
  readonly has_image: boolean;
  readonly image_absent_reason: string | null;
}

/** Cómo se pinta un instante del servidor (la zona de la planta y, si hace falta, la agregación). */
export type InstantView = (instant: string) => ReactNode;

/** La hora del cuadro; sin cuadro (foto sin imagen), el inicio del tramo y lo dice. */
export function FrameTime({
  frameAt,
  startedAt,
  instant,
}: {
  readonly frameAt: string | null;
  readonly startedAt: string;
  readonly instant: InstantView;
}) {
  if (frameAt !== null) return <>{instant(frameAt)}</>;
  return (
    <>
      {instant(startedAt)}{' '}
      <span data-part="segment_start">({text('episode_photo_panel.segment_start')})</span>
    </>
  );
}

export function familyOf(photo: { readonly family: string }): string {
  return label('predicate_family', photo.family);
}

/** «Condición 4 · … · Versión 1»; sin título, solo la versión. */
export function standardOf(photo: Pick<PanelPhoto, 'standard'>): string {
  const { title_es: title, version } = photo.standard;
  const shown = `${text('episode_photo_panel.standard_version')} ${String(version)}`;
  return title === null ? shown : `${title} · ${shown}`;
}

export function confidenceOf(photo: { readonly max_confidence: number }): string {
  return CONFIDENCE.format(photo.max_confidence);
}

/** El código del catálogo («CAM102»); si no se conoce, el identificador. */
export function cameraOf(photo: Pick<PanelPhoto, 'camera_id' | 'camera_code'>): string {
  return photo.camera_code ?? photo.camera_id ?? text('episode_photo_panel.no_camera');
}

/** Duración del tramo; sin dato o con marcas ilegibles o invertidas, «desconocido». */
export function durationText(ms: number | null): string {
  return (ms === null ? null : formatDuration(ms)) ?? text('common.unknown');
}

/** La duración con su aclaración; desconocida, sola. */
function ExplainedDuration({ ms, hint }: { readonly ms: number | null; readonly hint: string }) {
  if (ms === null || formatDuration(ms) === null) return <>{durationText(ms)}</>;
  return <Explained hint={hint}>{durationText(ms)}</Explained>;
}

/** Un valor con su aclaración breve: «31,5 s · puede incluir la espera…». */
function Explained({ hint, children }: { readonly hint: string; readonly children: ReactNode }) {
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

/** «Con foto» o «Sin foto: <motivo etiquetado>». */
export function PhotoState({
  hasImage,
  absentReason,
}: {
  readonly hasImage: boolean;
  readonly absentReason: string | null;
}) {
  if (hasImage) return <>{text('episode_photo_panel.with_photo')}</>;
  return (
    <>
      {text('episode_photo_panel.without_photo')}:{' '}
      <span data-part="absent_reason">{label('image_absent_reason', absentReason ?? '')}</span>
    </>
  );
}

type PanelMode = 'commissioning' | 'finding';

export interface EpisodePhotoPanelProps {
  readonly mode: PanelMode;
  readonly photo: PanelPhoto;
  /** El tramo tal como se muestra a la persona; `null` (sin fila) si la lectura no lo trae. */
  readonly segment: number | null;
  /** Del inicio al cierre del tramo, en milisegundos; `null` si no se conoce. */
  readonly durationMs: number | null;
  /** El tiempo del tramo con la condición cierta; `null` (sin fila) si no se conoce. */
  readonly conditionMs: number | null;
  /**
   * El tiempo en zona del episodio (A-153), del detalle del hallazgo; `null` o ausente (SCR-06, o
   * una respuesta anterior a A-153) deja las duraciones de antes.
   */
  readonly inZone?: TimeInZone | null;
  /**
   * Zona unipersonal (A-154, E6; R-EXP-9, D4): ninguna cifra por observación, ni las duraciones del
   * tramo. Solo en el hallazgo; SCR-06 no lo usa.
   */
  readonly single?: boolean;
  readonly instant: InstantView;
  /** Lo que va a la izquierda: la foto (UI-26) o el aviso que la sustituye. */
  readonly media: ReactNode;
  /** Lo que va debajo, a todo el ancho (los valores de proceso del episodio en SCR-06, TASK-596). */
  readonly below?: ReactNode;
  /** Los datos, al lado de la foto o plegados debajo de ella. */
  readonly facts?: 'beside' | 'folded';
}

interface Row {
  readonly part: string;
  readonly key: string;
  readonly value: ReactNode;
}

/** Entró, última vez vista y tiempo en zona del episodio entero (A-153), no del tramo. */
function inZoneRows(inZone: TimeInZone, instant: InstantView): Row[] {
  return [
    {
      part: 'entered_at',
      key: 'episode_photo_panel.entered_at',
      value: instant(inZone.enteredAt),
    },
    {
      part: 'last_seen_at',
      key: 'episode_photo_panel.last_seen_at',
      value: <LastSeenValue inZone={inZone}>{instant(inZone.lastSeenAt)}</LastSeenValue>,
    },
    {
      part: 'time_in_zone',
      key: 'episode_photo_panel.time_in_zone',
      value: <TimeInZoneValue inZone={inZone} />,
    },
  ];
}

/**
 * El tramo y sus duraciones. Con el tiempo en zona del episodio (A-153): primero entró, última vez
 * vista y tiempo en zona del episodio; después el tramo y su condición («este tramo»), como dato
 * aparte, y la total del tramo ya no se presenta (incluye la espera de cierre y su cierre ya está
 * en su fila). Sin él (SCR-06, o una respuesta anterior a A-153), lo de antes: la condición y la
 * total con lo que puede incluir.
 */
function segmentRows({
  segment,
  durationMs,
  conditionMs,
  inZone,
  single,
  instant,
}: Pick<EpisodePhotoPanelProps, 'segment' | 'durationMs' | 'conditionMs' | 'instant'> & {
  readonly inZone: TimeInZone | null;
  readonly single: boolean;
}): Row[] {
  if (single) {
    // Zona unipersonal (R-EXP-9, D4): el tramo sí, pero ninguna duración de la observación.
    const list: Row[] = [
      {
        part: 'single_occupancy',
        key: 'episode_photo_panel.single_occupancy',
        value: text('episode_photo_panel.single_occupancy_value'),
      },
    ];
    if (segment !== null)
      list.push({ part: 'segment', key: 'episode_photo_panel.segment', value: String(segment) });
    return list;
  }
  const list: Row[] = inZone === null ? [] : inZoneRows(inZone, instant);
  if (segment !== null) {
    list.push({
      part: 'segment',
      key: 'episode_photo_panel.segment',
      value: String(segment),
    });
  }
  if (conditionMs !== null) {
    list.push({
      part: 'condition_duration',
      key:
        inZone === null
          ? 'episode_photo_panel.condition_duration'
          : 'episode_photo_panel.condition_duration_segment',
      value: (
        <ExplainedDuration
          ms={conditionMs}
          hint={
            inZone === null
              ? 'episode_photo_panel.condition_duration_hint'
              : 'episode_photo_panel.condition_duration_secondary_hint'
          }
        />
      ),
    });
  }
  if (inZone === null) {
    list.push({
      part: 'duration',
      key: 'episode_photo_panel.duration',
      value: <ExplainedDuration ms={durationMs} hint="episode_photo_panel.duration_hint" />,
    });
  }
  return list;
}

function rows({
  mode,
  photo,
  segment,
  durationMs,
  conditionMs,
  inZone,
  single,
  instant,
}: EpisodePhotoPanelProps): Row[] {
  const list: Row[] = [
    {
      part: 'frame_at',
      key: 'episode_photo_panel.frame_at',
      value: <FrameTime frameAt={photo.frame_at} startedAt={photo.started_at} instant={instant} />,
    },
    { part: 'camera', key: 'episode_photo_panel.camera', value: cameraOf(photo) },
    mode === 'commissioning'
      ? {
          part: 'would_have_been',
          key: 'episode_photo_panel.would_have_been',
          value: label('record_kind', photo.classified_as),
        }
      : {
          part: 'classified_as',
          key: 'episode_photo_panel.classified_as',
          value: label('record_kind', photo.classified_as),
        },
    { part: 'family', key: 'episode_photo_panel.family', value: familyOf(photo) },
    { part: 'standard', key: 'episode_photo_panel.standard', value: standardOf(photo) },
    {
      part: 'max_confidence',
      key: 'episode_photo_panel.max_confidence',
      value: confidenceOf(photo),
    },
    ...segmentRows({
      segment,
      durationMs,
      conditionMs,
      inZone: inZone ?? null,
      single: single === true,
      instant,
    }),
    { part: 'started_at', key: 'episode_photo_panel.started_at', value: instant(photo.started_at) },
    {
      part: 'ended_at',
      key: 'episode_photo_panel.ended_at',
      value: (
        <Explained hint="episode_photo_panel.ended_at_hint">{instant(photo.ended_at)}</Explained>
      ),
    },
    {
      part: 'received_at',
      key: 'episode_photo_panel.received_at',
      value: instant(photo.received_at),
    },
  ];
  if (mode === 'commissioning') {
    list.push({
      part: 'expires_at',
      key: 'episode_photo_panel.expires_at',
      value: photo.expires_at === undefined ? text('common.unknown') : instant(photo.expires_at),
    });
  }
  list.push({
    part: 'photo',
    key: 'episode_photo_panel.photo',
    value: <PhotoState hasImage={photo.has_image} absentReason={photo.image_absent_reason} />,
  });
  return list;
}

export function EpisodePhotoPanel(props: EpisodePhotoPanelProps) {
  const facts = (
    <dl className={styles.facts}>
      {rows(props).map((row) => (
        <div key={row.part} className={styles.fact} data-part={`fact_${row.part}`}>
          <dt data-text-key={row.key}>{text(row.key)}</dt>
          <dd>{row.value}</dd>
        </div>
      ))}
    </dl>
  );
  if (props.facts === 'folded')
    return (
      <div className={styles.block} data-part="episode_photo_panel" data-mode={props.mode}>
        {props.media}
        <details data-part="photo_facts">
          <summary>{text('episode_photo_panel.facts')}</summary>
          {facts}
        </details>
      </div>
    );
  return (
    <div className={styles.layout} data-part="episode_photo_panel" data-mode={props.mode}>
      {props.media}
      {props.mode === 'commissioning' ? (
        // SCR-06: una región por pantalla, como antes de extraer el panel.
        <section className={styles.panel} aria-label={text('episode_photo_panel.facts')}>
          {facts}
        </section>
      ) : (
        // En el hallazgo hay un panel por tramo: un grupo, no una región repetida.
        <div className={styles.panel} role="group" aria-label={text('episode_photo_panel.facts')}>
          {facts}
        </div>
      )}
      {props.below !== undefined && props.below !== null && (
        <div className={styles.below} data-part="episode_photo_below">
          {props.below}
        </div>
      )}
    </div>
  );
}
