/** La lista llegó a su tope y hay más: se dice, con el buscador a mano. */
import type { ReactNode } from 'react';
import { Link } from 'react-router';

import { text } from '@/texts';

import styles from '../observations/observations.module.css';

export function Limit(): ReactNode {
  return (
    <p role="status" className={styles.muted} data-part="limit">
      {text('scr08_lists.limit')}{' '}
      <Link to="/findings/closed">{text('scr08_lists.search_history')} ›</Link>
    </p>
  );
}
