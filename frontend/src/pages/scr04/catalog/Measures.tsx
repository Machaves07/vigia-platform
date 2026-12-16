/**
 * «Qué mido aquí» (A-141, R-11): cada situación en claro, con cuándo se cuenta y qué pasa después, lo
 * que no se mide y los últimos cambios. Es la vista del coordinador SST; los umbrales, las versiones
 * y los identificadores siguen, plegados, en `technical`, que es la pantalla de siempre.
 *
 * Cuándo se cuenta sale de la regla firmada (`situationOf`). Si una no se sabe decir, se enseña el
 * texto que declaró la planta. Qué pasa después sale del tratamiento vigente de cada una.
 */
import { useState, type ReactNode } from 'react';
import { Link } from 'react-router';

import coordinator from '@/pages/shared/coordinator.module.css';
import { Title } from '@/pages/shared/Title';
import styles from '@/pages/shared/zone.module.css';
import { dayOf } from '@/pages/shared/zoneStanding';
import { conjunction, counted, fill } from '@/pages/scr13/metrics/format';
import {
  catalogClock,
  catalogPayload,
  catalogPort,
  type Catalog,
  type Standard,
} from '@/ports/scr04Catalog';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';

import { situationOf, spell } from './measure';
import { Result, useCatalogQuery } from './shared';

/** Cuántos cambios se cuentan; los demás, en los datos técnicos. */
const CHANGES = 3;

function Situation({
  standard,
  catalog,
  number,
}: {
  readonly standard: Standard;
  readonly catalog: Catalog;
  readonly number: number | null;
}): ReactNode {
  const said = situationOf(standard, catalog);
  const treatment = useCatalogQuery(
    'GET /loop/zones/{zone_id}/standards/{standard_id}/treatment',
    `${catalog.zone_id}:${standard.standard_id}`,
    (signal) =>
      catalogPort.treatment.read(
        { path: { zone_id: catalog.zone_id, standard_id: standard.standard_id } },
        signal,
      ),
  );
  const after = treatment.data?.treatment ?? (treatment.error === null ? 'checking' : 'unknown');
  return (
    <section
      className={styles.card}
      aria-label={standard.title_es}
      data-part="situation"
      data-said={said !== null}
    >
      <h2>
        {number !== null && `${String(number)}. `}
        {standard.title_es}
      </h2>
      <dl className={styles.facts}>
        <div>
          <dt>{text('scr04_measure.when')}</dt>
          <dd data-part="when">
            {said === null ? (
              <>
                {text('scr04_measure.declared')} <q>{standard.declared_text}</q>
              </>
            ) : (
              said.when
            )}
            {said?.blocked != null && <p className={styles.warn}>{said.blocked}</p>}
          </dd>
        </div>
        <div>
          <dt>{text('scr04_measure.after')}</dt>
          <dd data-part="after" data-treatment={after}>
            {text(`scr04_measure.after.${after}`)}
          </dd>
        </div>
      </dl>
    </section>
  );
}

function Changes({
  zoneId,
  timeZone,
}: {
  readonly zoneId: string;
  readonly timeZone: string;
}): ReactNode {
  const query = useCatalogQuery(
    'GET /zones/{zone_id}/catalog/versions',
    `${zoneId}:latest`,
    (signal) =>
      catalogPort.history.read({ path: { zone_id: zoneId }, query: { limit: CHANGES } }, signal),
  );
  if (query.data === undefined)
    return query.error === null ? null : <p>{text('scr04_measure.changes.unknown')}</p>;
  // La primera versión son las reglas con que empezó, no un cambio.
  const versions = query.data.versions.filter(({ catalog_version: version }) => version > 1);
  if (versions.length === 0) return <p>{text('scr04_measure.changes.none')}</p>;
  const now = catalogClock().now();
  return (
    <ul className={styles.plain}>
      {versions.map((version) => (
        <li key={version.catalog_version} data-part="change">
          <p>
            <b>{dayOf(version.issued_at, timeZone, now)}.</b>{' '}
            {version.changed_fields.length === 0
              ? text('scr04_measure.changes.same')
              : fill('scr04_measure.changes.what', {
                  fields: conjunction(
                    version.changed_fields.map((field) => text(`scr04_measure.field.${field}`)),
                  ),
                })}
          </p>
          {/* Quien firma escribe para el expediente: puede traer códigos. */}
          <details className={styles.fold} data-part="reason">
            <summary>{text('scr04_measure.changes.reason')}</summary>
            <p>{version.reason_es}</p>
          </details>
        </li>
      ))}
    </ul>
  );
}

export function Measures({
  zoneId,
  zoneName,
  timeZone,
  technical,
}: {
  readonly zoneId: string;
  readonly zoneName: string;
  readonly timeZone: string;
  /** El catálogo completo de la zona; se pide al desplegarlo. */
  readonly technical: ReactNode;
}): ReactNode {
  const { principal } = useUiSession();
  const [opened, setOpened] = useState(false);
  const query = useCatalogQuery('GET /zones/{zone_id}/catalog', zoneId, async (signal) => {
    const version = await catalogPort.current.read({ path: { zone_id: zoneId } }, signal);
    return {
      version,
      catalog: catalogPayload(version, zoneId, principal?.organization.organization_id ?? '', null),
    };
  });
  const catalog = query.data?.catalog;
  return (
    <main className={coordinator.page}>
      <header>
        <Link to={`/zones?z=${zoneId}`} className={styles.back}>
          ‹ {text('scr04_measure.back')}
        </Link>
        <Title>{text('scr04_measure.title')}</Title>
        <p className={coordinator.lead}>{zoneName}</p>
      </header>
      <Result query={query}>
        {catalog === undefined ? null : (
          <div className={coordinator.page}>
            {catalog.standards.map((standard, index) => (
              <Situation
                key={standard.standard_id}
                standard={standard}
                catalog={catalog}
                number={catalog.standards.length > 1 ? index + 1 : null}
              />
            ))}
            <p className={coordinator.lead} data-part="grouping">
              {counted('scr04_measure.cameras', catalog.cameras.length)}{' '}
              {fill('scr04_measure.grouping', {
                duration: spell(catalog.episode.grouping_window_ms),
              })}
            </p>
            <section className={styles.card} aria-labelledby="measure-not">
              <h2 id="measure-not">{text('scr04_measure.not.title')}</h2>
              <p>{text('scr04_measure.not.body')}</p>
            </section>
            <section className={styles.card} aria-labelledby="measure-changes">
              <h2 id="measure-changes">{text('scr04_measure.changes.title')}</h2>
              <Changes zoneId={zoneId} timeZone={timeZone} />
            </section>
          </div>
        )}
      </Result>
      <details
        className={styles.fold}
        data-part="technical"
        onToggle={(event) => {
          if (event.currentTarget.open) setOpened(true);
        }}
      >
        <summary>{text('scr04_measure.technical')}</summary>
        {opened && technical}
      </details>
    </main>
  );
}
