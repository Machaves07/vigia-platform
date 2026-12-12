/**
 * Marco de las pantallas de acceso (VIG-366, S3-01): AngeLIA, con su nombre y su frase, junto a la
 * tarjeta del formulario. Es el único lugar de la aplicación donde la marca ocupa espacio propio.
 *
 * La figura es decorativa: el nombre y la frase son texto. La firma del cliente solo aparece si el
 * despliegue la trae (`config/marca.ts`).
 */
import type { ReactNode } from 'react';

import figure from '@marca/angelia-entera.svg';
import { clientSignature } from '@marca/cliente';

import { BrandName } from '@/components/Brand/Brand';
import { text } from '@/texts';

import styles from '../scr01.module.css';

export function AuthFrame({
  labelledBy,
  children,
}: {
  readonly labelledBy: string;
  readonly children: ReactNode;
}) {
  return (
    <main className={styles.auth} aria-labelledby={labelledBy}>
      <div className={styles.authBrand} data-part="brand">
        <img className={styles.authFigure} src={figure} alt="" width="360" height="410" />
        <p className={styles.authWords}>
          <span className={styles.authName}>
            <BrandName />
          </span>
          <span className={styles.authTagline}>{text('scr01.login.tagline')}</span>
        </p>
        {clientSignature === null ? null : (
          <img
            className={styles.authSignature}
            src={clientSignature.src}
            alt={clientSignature.name}
          />
        )}
      </div>
      <div className={styles.authBody}>
        <div className={styles.authCard}>{children}</div>
      </div>
    </main>
  );
}
