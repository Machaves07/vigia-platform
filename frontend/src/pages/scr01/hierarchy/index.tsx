/**
 * SCR-01: jerarquía de la sesión, sin elegir organización ni región de datos.
 *
 * Planta → área → zona (TASK-622): crear, renombrar y retirar áreas, asignar la zona a su área y
 * renombrar planta y zona. Sin `hierarchy.manage` no aparece ningún formulario de cambio (la API
 * responde 403 igual); el acuse de cada operación sale en la región de acuses de la página.
 */
import { useState } from 'react';
import { hierarchyPort } from '@/ports/scr01Hierarchy';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';
import { text } from '@/texts';
import { AreaActions, AreaCreateForm } from './AreaForm';
import { AcknowledgementRegion } from './FormFields';
import { HierarchyView } from './HierarchyView';
import { HierarchyNav, HierarchyRefresh, HierarchyResult, useHierarchyScope } from './shared';
import { ZoneAreaForm } from './ZoneAreaForm';
import { ZoneForm, ZoneRenameForm } from './ZoneForm';
import { LoopConfiguration } from './LoopConfiguration';
import { PlantForm, PlantRenameForm } from './PlantForm';
import styles from '../scr01.module.css';

export default function Page() {
  const context = useHierarchyScope();
  const { principal } = useUiSession();
  const canManage = principal?.effective_permissions.includes('hierarchy.manage') ?? false;
  const [opened, setOpened] = useState<string | null>(null);
  const operation = 'GET /hierarchy';
  const query = useScreenQuery({
    key: screenKey({ screen: 'scr01', operation, ...context }),
    policy: policyFor(operation),
    read: ({ signal }) => hierarchyPort.hierarchy.read({}, signal),
  });
  return (
    <main className={styles.page}>
      <HierarchyNav />
      <h1>{text('scr01_hierarchy.title')}</h1>
      <HierarchyRefresh query={query} operation={operation} />
      <AcknowledgementRegion>
        <HierarchyResult query={query}>
          {query.data !== undefined && (
            <HierarchyView
              data={query.data}
              renderAreaActions={canManage ? (area) => <AreaActions area={area} /> : undefined}
              renderZoneActions={
                canManage
                  ? (zone, plant) => (
                      <details className={styles.actions} data-part="zone_actions">
                        <summary>{text('scr01_hierarchy.edit_zone')}</summary>
                        <ZoneRenameForm zone={zone} />
                        <ZoneAreaForm zone={zone} plant={plant} />
                      </details>
                    )
                  : undefined
              }
              renderActions={(plant) => (
                <>
                  {canManage && (
                    <>
                      <ZoneForm plant={plant} />
                      <AreaCreateForm plantId={plant.plant_id} />
                      <PlantRenameForm plant={plant} />
                    </>
                  )}
                  <button
                    type="button"
                    className={styles.button}
                    aria-expanded={opened === plant.plant_id}
                    onClick={() => {
                      setOpened(opened === plant.plant_id ? null : plant.plant_id);
                    }}
                  >
                    {text('scr01_hierarchy.loop_configuration')}
                  </button>
                  {opened === plant.plant_id && (
                    <LoopConfiguration key={plant.plant_id} plantId={plant.plant_id} />
                  )}
                </>
              )}
            />
          )}
        </HierarchyResult>
        {canManage && <PlantForm />}
      </AcknowledgementRegion>
    </main>
  );
}
