/**
 * Las pantallas de un grupo del menú del coordinador (A-141), cada una con lo que se hace en ella.
 * Solo las que la sesión puede abrir (BR-APP-01).
 */
import type { ReactNode } from 'react';
import { Link } from 'react-router';

import { canEnterGroup } from '@/app/navigation';
import { SCREENS } from '@/app/screens';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';

import styles from './coordinator.module.css';

interface HubLink {
  /** El grupo de rutas al que lleva, como `pantalla:grupo`. */
  readonly slot: string;
  readonly to: string;
  /** Clave del nombre; la de la frase termina en `_hint`. */
  readonly title_text: string;
}

export function HubLinks({
  title,
  links,
}: {
  readonly title: string;
  readonly links: readonly HubLink[];
}): ReactNode {
  const { principal } = useUiSession();
  const permissions = new Set(principal?.effective_permissions ?? []);
  const shown = links.filter(({ slot }) => {
    const [screenId, groupId] = slot.split(':');
    const group = SCREENS.find((screen) => screen.screen_id === screenId)?.route_groups.find(
      (candidate) => candidate.id === groupId,
    );
    return group !== undefined && canEnterGroup(group, permissions);
  });
  if (shown.length === 0) return null;
  return (
    <section className={styles.group} aria-label={title} data-part="hub_links">
      <h2 className={styles.title}>{title}</h2>
      <ul className={styles.links}>
        {shown.map((link) => (
          <li key={link.slot}>
            <Link className={styles.task} to={link.to} data-slot={link.slot}>
              <span>
                <b>{text(link.title_text)}</b>
                <small>{text(`${link.title_text}_hint`)}</small>
              </span>
              <span className={styles.arrow} aria-hidden="true">
                ›
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
