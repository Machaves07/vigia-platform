/**
 * La cara de AngeLIA: aparece solo donde habla. Cada gesto acompaña a un momento y nunca lleva
 * información propia: el texto contiguo lo dice todo (`alt` vacío).
 *
 * Ningún gesto habla de una zona (P2): `celebrates`, el único en verde, es solo para un lazo que se
 * acaba de cerrar y firmar.
 */
import type { ReactNode } from 'react';

import accompanies from '@marca/angelia-acompana.svg';
import celebrates from '@marca/angelia-mejora.svg';
import observes from '@marca/angelia-observa.svg';

import styles from './Angelia.module.css';

const GESTURES = { accompanies, observes, celebrates } as const;

export function Angelia({ gesture }: { readonly gesture: keyof typeof GESTURES }): ReactNode {
  return (
    <img
      className={styles.face}
      src={GESTURES[gesture]}
      alt=""
      width="80"
      height="80"
      data-gesture={gesture}
    />
  );
}
