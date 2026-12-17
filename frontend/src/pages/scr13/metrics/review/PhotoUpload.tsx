/**
 * Las fotos de un registro de la acción: la evidencia de lo que se hizo, o la de su control temporal
 * (A-143). La subida es directa y hay que declarar que en ella no se reconoce a nadie.
 *
 * Una foto elegida es del borrador hasta que se quita: mientras no sea un adjunto no se registra nada,
 * para que nadie crea que fue una que no fue.
 */
import { useState, type ReactNode } from 'react';

import { DirectUploadField } from '@/components/DirectUploadField/DirectUploadField';
import type { Notice } from '@/components/NoticeStack/notice';
import { text } from '@/texts';
import { fill } from '../format';
import type { PhotoDraft } from '../work';
import styles from './review.module.css';

const photoIn =
  (state: 'uploading' | 'failed') =>
  ({ photo }: PhotoDraft): PhotoDraft['photo'] =>
    photo === null ? null : { ...photo, state };
const uploading = photoIn('uploading');
const failedPhoto = photoIn('failed');

export function PhotoUpload({
  actionId,
  label,
  draft,
  most,
  locked,
  showErrors,
  notice,
  onPick,
  onRemove,
  onFollow,
}: {
  readonly actionId: string;
  readonly label: string;
  readonly draft: PhotoDraft;
  /** Cuántas caben. */
  readonly most: number;
  readonly locked: boolean;
  readonly showErrors: boolean;
  readonly notice: Notice | undefined;
  /** Elegida o quitada antes de ser un adjunto. */
  readonly onPick: (photo: PhotoDraft['photo']) => void;
  /** Quitada cuando ya lo era. */
  readonly onRemove: (attachmentId: string) => void;
  /** Lo que pasa con ella, a partir de lo que hay ahora; `null` no cambia nada. */
  readonly onFollow: (change: (now: PhotoDraft) => Partial<PhotoDraft> | null) => void;
}): ReactNode {
  /** Quitar la elegida es volver a empezar el campo. */
  const [emptied, setEmptied] = useState(0);
  /** La elección que hizo este campo: de una anterior, el archivo ya no está aquí. */
  const [picked, setPicked] = useState<string | null>(null);
  const { photo } = draft;
  /** Lo que pasa con una foto solo cuenta mientras siga siendo la elegida. */
  const follow =
    (token: string | undefined) =>
    (next: (now: PhotoDraft) => Partial<PhotoDraft>): void => {
      onFollow((now) => (token !== undefined && now.photo?.token === token ? next(now) : null));
    };
  return (
    <>
      {draft.attachments.length > 0 && (
        <ul className={styles.files} data-part="attachments">
          {draft.attachments.map((item) => (
            <li key={item.attachment_id}>
              <span aria-hidden="true">✓</span> {item.filename}{' '}
              <button
                type="button"
                className={styles.link}
                onClick={() => {
                  onRemove(item.attachment_id);
                }}
              >
                {text('scr13_steps.evidence.remove_photo')}
              </button>
            </li>
          ))}
        </ul>
      )}
      {draft.attachments.length < most && (
        <div className={styles.photo}>
          {/* Volver con una subida en marcha: el archivo ya no está en el campo. */}
          {(photo === null || photo.token === picked || photo.state !== 'uploading') && (
            <DirectUploadField
              key={`${String(draft.attachments.length)}:${String(emptied)}`}
              label={label}
              target={{ unit: 'loop_attachment', actionId }}
              uploadOnDeclare
              disabled={locked}
              notice={notice}
              onPicked={(name) => {
                const token = crypto.randomUUID();
                setPicked(name === null ? null : token);
                onPick(name === null ? null : { token, name, state: 'chosen' });
              }}
              onStart={() => {
                follow(photo?.token)((now) => ({ photo: uploading(now) }));
              }}
              onFailure={() => {
                follow(photo?.token)((now) => ({ photo: failedPhoto(now) }));
              }}
              onUploaded={(result) => {
                if (result.unit !== 'loop_attachment') return;
                follow(photo?.token)((now) => ({
                  attachments: [...now.attachments, result.attachment],
                  photo: null,
                }));
              }}
            />
          )}
          {photo !== null && (
            <>
              {photo.state === 'uploading' ? (
                <p role="status" className={styles.due} data-part="uploading">
                  {fill('scr13_steps.evidence.uploading', { name: photo.name })}
                </p>
              ) : (
                (showErrors || photo.token !== picked) && (
                  <p role="alert" className={styles.error} data-part="undeclared_photo">
                    {fill(
                      `scr13_steps.evidence.${photo.token === picked ? (photo.state === 'failed' ? 'not_uploaded' : 'undeclared') : 'lost_photo'}`,
                      { name: photo.name },
                    )}
                  </p>
                )
              )}
              <button
                type="button"
                className={styles.link}
                data-part="remove_chosen"
                onClick={() => {
                  setPicked(null);
                  setEmptied((times) => times + 1);
                  onPick(null);
                }}
              >
                {text('scr13_steps.evidence.remove_this')}
              </button>
            </>
          )}
        </div>
      )}
    </>
  );
}
