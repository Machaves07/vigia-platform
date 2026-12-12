/**
 * Marca AngeLIA: el símbolo (una A que es también una persona con alas que abrigan la estrella del
 * mensaje) y el nombre, con «LIA» en el color de acento.
 *
 * El símbolo es decorativo (`aria-hidden`): el nombre accesible lo da el texto, que sigue siendo
 * el de `common.app_name`.
 */
import type { ReactNode } from 'react';

import { text } from '@/texts';

import styles from './Brand.module.css';

const WING =
  'M194 128 C176 128 168 140 160 162 C140 222 108 276 62 320 C50 332 58 350 76 348 C142 340 186 290 200 214 V134 C200 130 198 128 194 128 Z';
const STAR =
  'M200 276 Q207.2 304.8 236 312 Q207.2 319.2 200 348 Q192.8 319.2 164 312 Q192.8 304.8 200 276Z';

/** Las tres letras finales del nombre van en el color de acento. */
const ACCENT_LETTERS = 3;

/** Nombre de la aplicación con su acento; el texto completo no cambia. */
export function BrandName(): ReactNode {
  const name = text('common.app_name');
  return (
    <span className={styles.name}>
      {name.slice(0, -ACCENT_LETTERS)}
      <span className={styles.accent}>{name.slice(-ACCENT_LETTERS)}</span>
    </span>
  );
}

/** Símbolo y nombre en una línea (cabecera). */
export function Brand(): ReactNode {
  return (
    <span className={styles.brand}>
      <svg className={styles.symbol} viewBox="44 40 312 316" aria-hidden="true" focusable="false">
        <path className={styles.left} d={WING} />
        <path className={styles.right} d={WING} transform="matrix(-1 0 0 1 400 0)" />
        <circle className={styles.light} cx="200" cy="80" r="33" />
        <path className={styles.light} d={STAR} />
      </svg>
      <BrandName />
    </span>
  );
}
