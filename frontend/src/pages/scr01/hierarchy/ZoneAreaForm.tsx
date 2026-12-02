/**
 * Asignar la zona a su área (TASK-622; `PUT /zones/{zone_id}/area` de TASK-620): solo áreas
 * vigentes de la misma planta (una retirada no recibe zonas). Los hallazgos no guardan área: el
 * filtro por área de SCR-08 sigue a la zona a su área nueva.
 */
import { useId, useState } from 'react';
import { activeAreas, hierarchyPort, type Plant, type Zone } from '@/ports/scr01Hierarchy';
import { useScreenMutation } from '@/state/query';
import { text } from '@/texts';
import { AdminMutationResult, useAcknowledge } from './FormFields';
import styles from '../scr01.module.css';

export function ZoneAreaForm({ zone, plant }: { readonly zone: Zone; readonly plant: Plant }) {
  const noticeId = useId();
  const selectId = useId();
  const areas = activeAreas(plant);
  const [areaId, setAreaId] = useState(zone.area_id ?? '');
  const [missing, setMissing] = useState(false);
  const acknowledge = useAcknowledge();
  const mutation = useScreenMutation({
    write: (area_id: string) =>
      hierarchyPort.assignZoneArea.write({ path: { zone_id: zone.zone_id }, body: { area_id } }),
    invalidates: { screen: 'scr01', resources: ['hierarchy'] },
  });
  if (areas.length === 0) return null;
  return (
    <form
      className={styles.form}
      aria-label={`${text('scr01_hierarchy.assign_area')} ${zone.code}`}
      aria-describedby={mutation.error === null ? undefined : noticeId}
      noValidate
      data-part="zone_area_form"
      onSubmit={(event) => {
        event.preventDefault();
        setMissing(areaId === '');
        if (areaId === '' || mutation.status === 'pending') return;
        const area = areas.find((item) => item.area_id === areaId);
        void mutation.run(areaId).then(
          () => {
            acknowledge({
              textKey: 'scr01_hierarchy.ack.zone_assigned',
              before: zone.name,
              after: area?.name ?? areaId,
            });
          },
          () => undefined,
        );
      }}
    >
      <div className={styles.field}>
        <label htmlFor={selectId}>{text('scr01_hierarchy.area_id')}</label>
        <select
          id={selectId}
          className={styles.input}
          value={areaId}
          required
          disabled={mutation.status === 'pending'}
          aria-invalid={missing}
          aria-describedby={missing ? `${selectId}-error` : undefined}
          onChange={(event) => {
            setAreaId(event.currentTarget.value);
            setMissing(false);
          }}
        >
          <option value="">{text('scr01_hierarchy.choose_area')}</option>
          {areas.map((area) => (
            <option key={area.area_id} value={area.area_id}>
              {area.name}
            </option>
          ))}
        </select>
        {missing && (
          <p id={`${selectId}-error`} data-text-key="validation.required">
            {text('validation.required')}
          </p>
        )}
      </div>
      <button className={styles.button} type="submit" disabled={mutation.status === 'pending'}>
        {text('scr01_hierarchy.assign_area')}
      </button>
      <AdminMutationResult
        id={noticeId}
        error={mutation.error}
        status={mutation.status}
        onDismiss={mutation.reset}
      />
    </form>
  );
}
