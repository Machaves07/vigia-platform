/**
 * RV-03: solo los campos declarados de plantas, áreas, zonas y nodo vigente, sin selector de región.
 *
 * Árbol planta → área → zona (TASK-622; V3.10): cada área con sus zonas actuales y, aparte, las
 * zonas sin área bajo «Sin área». Una planta sin áreas sigue como antes: la lista de sus zonas. Un
 * área retirada se muestra marcada (no vuelve, TASK-620) y ya no recibe zonas.
 */
import type { ReactNode } from 'react';
import { ScreenState } from '@/pages/shared/ScreenState';
import { areasOf, type Area, type Hierarchy, type Plant, type Zone } from '@/ports/scr01Hierarchy';
import { text } from '@/texts';

export interface HierarchyActions {
  /** Acciones de la planta (crear zona, área, configuración del lazo, renombrar). */
  readonly renderActions?: ((plant: Plant) => ReactNode) | undefined;
  /** Acciones de un área vigente (renombrar, retirar). */
  readonly renderAreaActions?: ((area: Area, plant: Plant) => ReactNode) | undefined;
  /** Acciones de una zona (renombrar, asignar área). */
  readonly renderZoneActions?: ((zone: Zone, plant: Plant) => ReactNode) | undefined;
}

function ZoneItem({
  zone,
  plant,
  data,
  renderZoneActions,
}: {
  readonly zone: Zone;
  readonly plant: Plant;
  readonly data: Hierarchy;
  readonly renderZoneActions?: HierarchyActions['renderZoneActions'];
}) {
  return (
    <li data-part="zone" data-zone-id={zone.zone_id}>
      <span>
        {zone.code} — {zone.name}
      </span>
      <p>
        {text('scr01_hierarchy.current_node')}:{' '}
        {zone.node_id === null
          ? text('scr01_hierarchy.no_node')
          : (data.nodes.find((node) => node.node_id === zone.node_id)?.code ?? zone.node_id)}
      </p>
      {renderZoneActions?.(zone, plant)}
    </li>
  );
}

function ZoneList({
  zones,
  label,
  plant,
  data,
  renderZoneActions,
}: {
  readonly zones: readonly Zone[];
  readonly label: string;
  readonly plant: Plant;
  readonly data: Hierarchy;
  readonly renderZoneActions?: HierarchyActions['renderZoneActions'];
}) {
  if (zones.length === 0)
    return <ScreenState state="empty" message={text('scr01_hierarchy.no_zones')} />;
  return (
    <ul aria-label={label}>
      {zones.map((zone) => (
        <ZoneItem
          key={zone.zone_id}
          zone={zone}
          plant={plant}
          data={data}
          renderZoneActions={renderZoneActions}
        />
      ))}
    </ul>
  );
}

/** Las áreas vigentes primero y las retiradas después, cada grupo por código. */
function ordered(areas: readonly Area[]): Area[] {
  return [...areas].sort(
    (a, b) =>
      Number(a.status === 'retired') - Number(b.status === 'retired') ||
      a.code.localeCompare(b.code),
  );
}

function PlantTree({
  plant,
  data,
  renderAreaActions,
  renderZoneActions,
}: {
  readonly plant: Plant;
  readonly data: Hierarchy;
} & HierarchyActions) {
  const known = new Set(areasOf(plant).map((area) => area.area_id));
  const unassigned = plant.zones.filter((zone) => zone.area_id == null || !known.has(zone.area_id));
  return (
    <>
      <h3>{text('scr01_hierarchy.areas')}</h3>
      <ul aria-label={text('scr01_hierarchy.areas')} data-part="area_tree">
        {ordered(areasOf(plant)).map((area) => {
          const title = `${area.code} — ${area.name}`;
          return (
            <li
              key={area.area_id}
              data-part="area"
              data-area-id={area.area_id}
              data-status={area.status}
            >
              <h4>
                {title}
                {area.status === 'retired' && (
                  <>
                    {' '}
                    <span data-part="area_retired" data-text-key="scr01_hierarchy.area_retired">
                      ({text('scr01_hierarchy.area_retired')})
                    </span>
                  </>
                )}
              </h4>
              {area.status === 'active' && renderAreaActions?.(area, plant)}
              <ZoneList
                zones={plant.zones.filter((zone) => zone.area_id === area.area_id)}
                label={`${text('scr01_hierarchy.zones')} · ${area.name}`}
                plant={plant}
                data={data}
                renderZoneActions={renderZoneActions}
              />
            </li>
          );
        })}
        <li data-part="area" data-area-id="" data-status="none">
          <h4 data-text-key="scr01_hierarchy.no_area">{text('scr01_hierarchy.no_area')}</h4>
          <ZoneList
            zones={unassigned}
            label={`${text('scr01_hierarchy.zones')} · ${text('scr01_hierarchy.no_area')}`}
            plant={plant}
            data={data}
            renderZoneActions={renderZoneActions}
          />
        </li>
      </ul>
    </>
  );
}

export function HierarchyView({
  data,
  renderActions,
  renderAreaActions,
  renderZoneActions,
}: {
  readonly data: Hierarchy;
} & HierarchyActions) {
  if (data.plants.length === 0)
    return <ScreenState state="empty" message={text('scr01_hierarchy.empty')} />;
  return (
    <ul>
      {data.plants.map((plant) => (
        <li key={plant.plant_id} data-part="plant" data-plant-id={plant.plant_id}>
          <h2>
            {plant.code} — {plant.name}
          </h2>
          <dl>
            <dt>{text('scr01_hierarchy.country')}</dt>
            <dd>{plant.country}</dd>
            <dt>{text('scr01_hierarchy.data_region')}</dt>
            <dd data-part="data-region">{plant.data_region}</dd>
            <dt>{text('scr01_hierarchy.timezone')}</dt>
            <dd>{plant.timezone}</dd>
            <dt>{text('scr01_hierarchy.status')}</dt>
            <dd>
              {text(
                plant.status === 'active' ? 'scr01_hierarchy.active' : 'scr01_hierarchy.unknown',
              )}
            </dd>
          </dl>
          {areasOf(plant).length === 0 ? (
            <>
              <h3>{text('scr01_hierarchy.zones')}</h3>
              <ZoneList
                zones={plant.zones}
                label={text('scr01_hierarchy.zones')}
                plant={plant}
                data={data}
                renderZoneActions={renderZoneActions}
              />
            </>
          ) : (
            <PlantTree
              plant={plant}
              data={data}
              renderAreaActions={renderAreaActions}
              renderZoneActions={renderZoneActions}
            />
          )}
          {renderActions?.(plant)}
        </li>
      ))}
    </ul>
  );
}
