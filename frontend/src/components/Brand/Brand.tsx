/**
 * Marca AngeLIA: su logo (la figura completa en su recuadro azul, A-140) y el nombre, con «LIA» en
 * el color de acento.
 *
 * El logo es decorativo (`alt=""`): el nombre accesible lo da el texto, que sigue siendo el de
 * `common.app_name`. El archivo sale de `@marca`, así que un despliegue puede poner el suyo.
 */
import type { ReactNode } from 'react';

import logo from '@marca/angelia-logo.svg';
import { text } from '@/texts';

import styles from './Brand.module.css';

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

/** Logo y nombre en una línea (cabecera). */
export function Brand(): ReactNode {
  return (
    <span className={styles.brand}>
      <img className={styles.logo} src={logo} alt="" width="44" height="44" />
      <BrandName />
    </span>
  );
}
