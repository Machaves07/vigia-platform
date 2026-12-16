/** Catálogo de planta compuesto por zonas; solo el puerto de SCR-04 accede a la API. */
import { useState } from 'react';
import { Link, useMatch, useParams } from 'react-router';
import { GateStateChip } from '@/components/GateStateChip/GateStateChip';
import { catalogPayload, catalogPort, type Plant, type Standard } from '@/ports/scr04Catalog';
import { text } from '@/texts';
import { useUiSession } from '@/state/session';
import { isCoordinator } from '@/pages/shared/coordinator';
import { ScreenState } from '@/pages/shared/ScreenState';
import { CatalogView } from './CatalogView';
import { Changes } from './Changes';
import { Measures } from './Measures';
import { StandardForm } from './StandardForm';
import { TreatmentField } from './TreatmentField';
import { Versions } from './Versions';
import { Refresh, Result, useCatalogQuery } from './shared';
import styles from './catalog.module.css';

function ZoneCatalog({
  zoneId,
  plant,
  overview = false,
  declare = false,
  concessionOrganizationId,
}: {
  readonly zoneId: string;
  readonly plant: Plant;
  readonly overview?: boolean;
  readonly declare?: boolean;
  readonly concessionOrganizationId: string | null;
}) {
  const { principal } = useUiSession();
  const canManage = principal?.effective_permissions.includes('catalog.manage') === true;
  const canRead = principal?.effective_permissions.includes('catalog.read') === true;
  const [form, setForm] = useState<'declare' | Standard | null>(declare ? 'declare' : null);
  const query = useCatalogQuery('GET /zones/{zone_id}/catalog', zoneId, async (signal) => {
    const version = await catalogPort.current.read({ path: { zone_id: zoneId } }, signal);
    return {
      version,
      catalog: catalogPayload(
        version,
        zoneId,
        principal?.organization.organization_id ?? '',
        concessionOrganizationId,
      ),
    };
  });
  const regression = useCatalogQuery(
    'GET /zones/{zone_id}/regression',
    zoneId,
    (signal) => catalogPort.regression.read({ path: { zone_id: zoneId } }, signal),
    !overview,
  );
  const timeZone = plant.timezone;
  const data = query.data;
  return (
    <section>
      {overview ? (
        <Link to={`/zones/${zoneId}/catalog`}>
          {plant.zones.find((zone) => zone.zone_id === zoneId)?.name ??
            text('scr04.catalog.current')}
        </Link>
      ) : (
        <Link to={`/plants/${plant.plant_id}/catalog`}>{plant.name}</Link>
      )}
      <Refresh query={query} />
      <Result query={query}>
        {query.data === undefined ? null : (
          <CatalogView
            {...query.data}
            timeZone={timeZone}
            organizationId={principal?.organization.organization_id ?? ''}
            concessionOrganizationId={concessionOrganizationId}
            {...(overview
              ? {}
              : {
                  treatment: (standard: Standard) => (
                    <TreatmentField
                      zoneId={zoneId}
                      standardId={standard.standard_id}
                      timeZone={timeZone}
                      canRead={canRead}
                      canManage={canManage}
                      underConcession={concessionOrganizationId !== null}
                    />
                  ),
                })}
          />
        )}
      </Result>
      {overview ? null : (
        <>
          <Refresh query={regression} />
          <Result query={regression}>
            {regression.data?.state === 'pending' ? (
              <GateStateChip gate={{ state: 'regression_pending' }} timeZone={timeZone} />
            ) : (
              <p>{text('scr04.catalog.regression_current')}</p>
            )}
          </Result>
          <Link to={`/zones/${zoneId}/commissioning`}>{text('scr04.catalog.regression')}</Link>
          {canManage ? (
            <>
              <button
                type="button"
                onClick={() => {
                  setForm('declare');
                }}
              >
                {text('scr04.catalog.declare')}
              </button>
              {data === undefined
                ? null
                : data.catalog.standards.map((standard) => (
                    <div key={standard.standard_id}>
                      <button
                        type="button"
                        onClick={() => {
                          setForm(standard);
                        }}
                      >
                        {text('scr04.catalog.new_version')} · {standard.title_es}
                      </button>
                      <Changes
                        zoneId={zoneId}
                        version={data.version}
                        standardId={standard.standard_id}
                        timeZone={timeZone}
                      />
                    </div>
                  ))}
              {form === null ? null : (
                <>
                  <button
                    type="button"
                    onClick={() => {
                      setForm(null);
                    }}
                  >
                    {text('scr04.catalog.cancel')}
                  </button>
                  <StandardForm
                    key={
                      form === 'declare' ? 'declare' : `${form.standard_id}:${String(form.version)}`
                    }
                    zoneId={zoneId}
                    plantId={plant.plant_id}
                    signals={data?.catalog.signals ?? []}
                    {...(form === 'declare' ? {} : { standard: form })}
                  />
                </>
              )}
              {query.data === undefined ? null : (
                <Changes zoneId={zoneId} version={query.data.version} timeZone={timeZone} />
              )}
            </>
          ) : null}
          {query.status === 'pending' ? null : (
            <Versions
              key={query.data?.version.catalog_version ?? 'initial'}
              zoneId={zoneId}
              timeZone={timeZone}
              concessionOrganizationId={concessionOrganizationId}
            />
          )}
        </>
      )}
    </section>
  );
}

export default function Page() {
  const { principal } = useUiSession();
  const { zone_id, plant_id } = useParams();
  const standards = useMatch('/zones/:zone_id/standards') !== null;
  const hierarchy = useCatalogQuery('GET /hierarchy', plant_id ?? zone_id ?? 'all', (signal) =>
    catalogPort.hierarchy.read({}, signal),
  );
  const plant = hierarchy.data?.plants.find((item) =>
    plant_id === undefined
      ? item.zones.some((zone) => zone.zone_id === zone_id)
      : item.plant_id === plant_id,
  );
  const concessionOrganizationId =
    principal?.organization.kind === 'provider' && principal.concession_id !== null
      ? (hierarchy.data?.organization.organization_id ?? null)
      : null;
  if (hierarchy.status === 'success' && plant === undefined)
    return <ScreenState state="not_available_in_scope" />;
  // El coordinador SST lee qué se mide, en claro; el catálogo entero va plegado (A-141, R-11).
  const reads = zone_id !== undefined && !standards && isCoordinator(principal);
  // Sin enseñar antes, mientras llega la zona, el título del catálogo.
  if (reads && hierarchy.status === 'pending') return <ScreenState state="loading" />;
  if (reads && plant !== undefined)
    return (
      <Measures
        key={zone_id}
        zoneId={zone_id}
        zoneName={plant.zones.find((zone) => zone.zone_id === zone_id)?.name ?? ''}
        timeZone={plant.timezone}
        technical={
          <ZoneCatalog
            zoneId={zone_id}
            plant={plant}
            concessionOrganizationId={concessionOrganizationId}
          />
        }
      />
    );
  return (
    <main className={styles.catalog}>
      <h1>{text('scr04.catalog.title')}</h1>
      <Refresh query={hierarchy} />
      <Result
        query={hierarchy}
        empty={plant !== undefined && zone_id === undefined && plant.zones.length === 0}
      >
        {plant === undefined ? null : zone_id === undefined ? (
          plant.zones.map((zone) => (
            <ZoneCatalog
              key={zone.zone_id}
              zoneId={zone.zone_id}
              plant={plant}
              overview
              concessionOrganizationId={concessionOrganizationId}
            />
          ))
        ) : (
          <ZoneCatalog
            key={`${zone_id}:${String(standards)}`}
            zoneId={zone_id}
            plant={plant}
            declare={standards}
            concessionOrganizationId={concessionOrganizationId}
          />
        )}
      </Result>
    </main>
  );
}
