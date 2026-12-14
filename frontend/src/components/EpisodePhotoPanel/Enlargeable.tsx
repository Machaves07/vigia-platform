/**
 * La foto, ampliable a toda la pantalla con un toque (A-141). Es **el mismo** lienzo, que cambia de
 * tamaño: cada imagen que se pide queda auditada, y ampliar no pide otra.
 *
 * Ampliada es un diálogo: el foco queda dentro, «Escape» la cierra y vuelve a donde estaba.
 */
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';

import { text } from '@/texts';

import styles from './EpisodePhotoPanel.module.css';

export function Enlargeable({
  onEnlarge,
  children,
}: {
  /** Al ampliar (la secuencia se detiene). */
  readonly onEnlarge?: () => void;
  readonly children: ReactNode;
}): ReactNode {
  const [large, setLarge] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!large) return undefined;
    const { overflow } = document.body.style;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = overflow;
    };
  }, [large]);
  const onKeyDown = (event: KeyboardEvent) => {
    if (!large) return;
    if (event.key === 'Escape') {
      // Cierra la foto, no la observación.
      event.preventDefault();
      event.stopPropagation();
      setLarge(false);
    } else if (event.key === 'Tab') {
      const inside = [...(box.current?.querySelectorAll<HTMLElement>('button:enabled') ?? [])];
      const last = inside.length - 1;
      const at = inside.indexOf(document.activeElement as HTMLElement);
      const next = event.shiftKey ? (at <= 0 ? last : at - 1) : at === last ? 0 : at + 1;
      event.preventDefault();
      inside[next]?.focus();
    }
  };
  return (
    // El diálogo solo existe ampliada; las teclas son del botón que tiene dentro.
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions
    <div
      ref={box}
      className={styles.stage}
      data-large={large}
      data-part="photo_stage"
      onKeyDown={onKeyDown}
      {...(large
        ? {
            role: 'dialog',
            'aria-modal': true,
            'aria-label': text('episode_photo_panel.finding.title'),
          }
        : {})}
    >
      {children}
      <button
        ref={button}
        type="button"
        className={styles.enlarge}
        data-part="enlarge"
        onClick={() => {
          if (!large) onEnlarge?.();
          setLarge(!large);
          button.current?.focus({ preventScroll: true });
        }}
      >
        <span>
          {text(
            large ? 'episode_photo_panel.finding.reduce' : 'episode_photo_panel.finding.enlarge',
          )}
        </span>
      </button>
    </div>
  );
}
