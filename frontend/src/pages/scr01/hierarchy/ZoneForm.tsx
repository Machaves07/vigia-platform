/**
 * Zona nueva de una planta y cambio de nombre de una zona (TASK-622).
 *
 * En una planta con áreas vigentes, la zona nueva lleva su área: la API la exige (TASK-620) pero
 * responde `invalid_request` sin distinguir este caso, así que el formulario aplica la misma regla
 * (`zoneIssues`) en vivo, en cuanto se intenta enviar, y no envía sin área.
 */
import { useId, useState } from 'react';
import {
  activeAreas,
  hierarchyPort,
  zoneIssues,
  type Plant,
  type ValidationIssue,
  type Zone,
  type ZoneBody,
} from '@/ports/scr01Hierarchy';
import { useScreenMutation } from '@/state/query';
import { text } from '@/texts';
import { AdminField, AdminMutationResult, useAcknowledge } from './FormFields';
import { NameForm } from './NameForm';
import styles from '../scr01.module.css';

const EMPTY: ZoneBody = { code: '', name: '' };

export function ZoneForm({ plant }: { readonly plant: Plant }) {
  const noticeId = useId();
  const areaFieldId = useId();
  const areas = activeAreas(plant);
  const areaRequired = areas.length > 0;
  const [body, setBody] = useState<ZoneBody>(EMPTY);
  const [issues, setIssues] = useState<readonly ValidationIssue[]>([]);
  const [attempted, setAttempted] = useState(false);
  const acknowledge = useAcknowledge();
  const mutation = useScreenMutation({
    write: (input: ZoneBody) =>
      hierarchyPort.createZone.write({ path: { plant_id: plant.plant_id }, body: input }),
    invalidates: { screen: 'scr01', resources: ['hierarchy'] },
  });
  /** Tras el primer intento, la validación sigue en vivo con cada cambio. */
  const update = (next: ZoneBody) => {
    setBody(next);
    if (attempted) setIssues(zoneIssues(next, areaRequired));
  };
  const areaIssue = issues.find((issue) => issue.field === 'area_id');
  return (
    <form
      className={styles.form}
      aria-label={text('scr01_hierarchy.create_zone')}
      aria-describedby={mutation.error === null ? undefined : noticeId}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        setAttempted(true);
        const sent: ZoneBody =
          areaRequired && (body.area_id ?? '') !== '' ? body : { code: body.code, name: body.name };
        const found = zoneIssues(sent, areaRequired);
        setIssues(found);
        if (found.length > 0 || mutation.status === 'pending') return;
        void mutation.run(sent).then(
          (zone) => {
            acknowledge({ textKey: 'scr01_hierarchy.ack.zone_created', after: zone.name });
            setBody(EMPTY);
            setAttempted(false);
          },
          () => undefined,
        );
      }}
    >
      <h3>{text('scr01_hierarchy.create_zone')}</h3>
      {(['code', 'name'] as const).map((field) => (
        <AdminField
          key={field}
          name={field}
          value={body[field]}
          issues={issues}
          disabled={mutation.status === 'pending'}
          onChange={(value) => {
            update({ ...body, [field]: value });
          }}
        />
      ))}
      {areaRequired && (
        <div className={styles.field}>
          <label htmlFor={areaFieldId}>{text('scr01_hierarchy.area_id')}</label>
          <select
            id={areaFieldId}
            className={styles.input}
            name="area_id"
            value={body.area_id ?? ''}
            required
            disabled={mutation.status === 'pending'}
            aria-invalid={areaIssue !== undefined}
            aria-describedby={areaIssue === undefined ? undefined : `${areaFieldId}-error`}
            onChange={(event) => {
              update({ ...body, area_id: event.currentTarget.value });
            }}
          >
            <option value="">{text('scr01_hierarchy.choose_area')}</option>
            {areas.map((area) => (
              <option key={area.area_id} value={area.area_id}>
                {area.name}
              </option>
            ))}
          </select>
          {areaIssue !== undefined && (
            <p id={`${areaFieldId}-error`} data-text-key={areaIssue.key}>
              {text(areaIssue.key)}
            </p>
          )}
        </div>
      )}
      <button className={styles.button} type="submit" disabled={mutation.status === 'pending'}>
        {text('scr01_hierarchy.create_zone')}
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

/** Solo el nombre de la zona; el código se muestra y no se edita. */
export function ZoneRenameForm({ zone }: { readonly zone: Zone }) {
  return (
    <NameForm
      formLabel="scr01_hierarchy.rename_zone"
      code={zone.code}
      current={zone.name}
      ackKey="scr01_hierarchy.ack.zone_renamed"
      save={(name) =>
        hierarchyPort.renameZone.write({ path: { zone_id: zone.zone_id }, body: { name } })
      }
    />
  );
}
