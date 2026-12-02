/**
 * `AreaFilter` (TASK-622; V3.10; BR-APP-40): el filtro por área de la bandeja y las listas de
 * hallazgos (SCR-08), del histórico y de las exportaciones (SCR-14), y la agrupación por área de
 * los selectores de zona.
 *
 * Los hallazgos no guardan área: un área se traduce a **las zonas actuales del área** con la
 * jerarquía (`GET /hierarchy`, `zone.area_id`) y se envía como el filtro de zonas (`zone_id`) que
 * cada ruta ya admite. Si una zona cambia de área, el filtro la sigue a su área nueva. Nunca se
 * filtra por el nombre (dos zonas pueden llamarse casi igual en áreas distintas). Solo se ofrecen
 * áreas vigentes con alguna zona; una retirada no vuelve.
 */
import { useId } from 'react';

import { text } from '@/texts';

/** Una zona tal como la da la jerarquía (`ZoneView`): su área actual, si la tiene. */
export interface AreaZone {
  readonly zone_id: string;
  readonly name: string;
  readonly area_id?: string | null;
}

/** Un área de la planta (`AreaView`). */
interface AreaRef {
  readonly area_id: string;
  readonly name: string;
  readonly status: string;
}

/** Lo que el filtro necesita de una planta (`PlantView`): sus áreas y sus zonas. */
export interface AreaPlant {
  readonly plant_id: string;
  readonly name: string;
  readonly zones: readonly AreaZone[];
  readonly areas?: readonly AreaRef[];
}

export interface AreaChoice {
  readonly areaId: string;
  readonly label: string;
  readonly zoneIds: readonly string[];
}

/** Las zonas actuales del área (por `area_id`, nunca por el nombre). */
export function zonesOfArea(plants: readonly AreaPlant[], areaId: string): readonly string[] {
  return plants.flatMap((plant) =>
    plant.zones.filter((zone) => zone.area_id === areaId).map((zone) => zone.zone_id),
  );
}

/** Las áreas que se pueden elegir: vigentes y con alguna zona; con varias plantas, «Planta · Área». */
export function areaChoices(plants: readonly AreaPlant[]): readonly AreaChoice[] {
  const several = plants.length > 1;
  return plants.flatMap((plant) =>
    (plant.areas ?? [])
      .filter((area) => area.status === 'active')
      .map((area) => ({
        areaId: area.area_id,
        label: several ? `${plant.name} · ${area.name}` : area.name,
        zoneIds: zonesOfArea([plant], area.area_id),
      }))
      .filter((choice) => choice.zoneIds.length > 0),
  );
}

/**
 * Las zonas agrupadas por su área actual (las que no tienen área, al final bajo «Sin área»). Cada
 * grupo se identifica por su `area_id` (dos áreas pueden llamarse igual); con varias plantas, la
 * etiqueta es «Planta · Área», como en el filtro.
 */
function zoneGroups(
  plants: readonly AreaPlant[],
): readonly {
  readonly key: string;
  readonly label: string;
  readonly zones: readonly AreaZone[];
}[] {
  const several = plants.length > 1;
  const groups: { key: string; label: string; zones: AreaZone[] }[] = [];
  const unassigned: AreaZone[] = [];
  for (const plant of plants) {
    const areas = plant.areas ?? [];
    for (const area of areas) {
      const zones = plant.zones.filter((zone) => zone.area_id === area.area_id);
      if (zones.length > 0)
        groups.push({
          key: area.area_id,
          label: several ? `${plant.name} · ${area.name}` : area.name,
          zones,
        });
    }
    const known = new Set(areas.map((area) => area.area_id));
    unassigned.push(
      ...plant.zones.filter((zone) => zone.area_id == null || !known.has(zone.area_id)),
    );
  }
  if (unassigned.length > 0)
    groups.push({ key: 'no_area', label: text('area_filter.no_area'), zones: unassigned });
  return groups;
}

/** Las opciones de un selector de zona, agrupadas por área; sin áreas, la lista de siempre. */
export function ZoneOptions({ plants }: { readonly plants: readonly AreaPlant[] }) {
  const grouped = plants.some((plant) => (plant.areas ?? []).length > 0);
  if (!grouped)
    return (
      <>
        {plants
          .flatMap((plant) => plant.zones)
          .map((zone) => (
            <option key={zone.zone_id} value={zone.zone_id}>
              {zone.name}
            </option>
          ))}
      </>
    );
  return (
    <>
      {zoneGroups(plants).map((group) => (
        <optgroup key={group.key} label={group.label} data-part="zone_group">
          {group.zones.map((zone) => (
            <option key={zone.zone_id} value={zone.zone_id}>
              {zone.name}
            </option>
          ))}
        </optgroup>
      ))}
    </>
  );
}

export interface AreaFilterProps {
  readonly plants: readonly AreaPlant[];
  /** `area_id` elegido; `''` es «Todas las áreas». */
  readonly value: string;
  readonly onChange: (areaId: string) => void;
  readonly name?: string;
  readonly disabled?: boolean;
}

/** El selector de área; sin áreas que elegir no se muestra. */
export function AreaFilter({
  plants,
  value,
  onChange,
  name = 'area',
  disabled = false,
}: AreaFilterProps) {
  const id = useId();
  const choices = areaChoices(plants);
  if (choices.length === 0) return null;
  return (
    <span data-part="area_filter">
      <label htmlFor={id}>{text('area_filter.label')}</label>
      <select
        id={id}
        name={name}
        value={value}
        disabled={disabled}
        onChange={(event) => {
          onChange(event.currentTarget.value);
        }}
      >
        <option value="">{text('area_filter.all')}</option>
        {choices.map((choice) => (
          <option key={choice.areaId} value={choice.areaId}>
            {choice.label}
          </option>
        ))}
      </select>
    </span>
  );
}
