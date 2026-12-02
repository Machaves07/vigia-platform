/**
 * Áreas de una planta (TASK-622; API de TASK-620): crear, renombrar y retirar. Un área agrupa
 * zonas para filtrar e informar; no da permisos (los permisos por área quedan fuera).
 *
 * Retirar pide confirmación: un área retirada no vuelve y deja de recibir zonas. Un nombre de área
 * con dos palabras en mayúscula («Zona Azul») podría parecer un nombre propio a la política de
 * texto libre del servidor (`proper_name`): si lo rechaza, el aviso del servidor se muestra tal
 * cual en el formulario; no hay regla local que lo anticipe.
 */
import { useId, useState } from 'react';
import {
  areaIssues,
  hierarchyPort,
  type Area,
  type AreaBody,
  type ValidationIssue,
} from '@/ports/scr01Hierarchy';
import { useScreenMutation } from '@/state/query';
import { text } from '@/texts';
import { AdminField, AdminMutationResult, useAcknowledge } from './FormFields';
import { NameForm } from './NameForm';
import styles from '../scr01.module.css';

const EMPTY: AreaBody = { code: '', name: '' };

export function AreaCreateForm({ plantId }: { readonly plantId: string }) {
  const noticeId = useId();
  const [body, setBody] = useState<AreaBody>(EMPTY);
  const [issues, setIssues] = useState<readonly ValidationIssue[]>([]);
  const acknowledge = useAcknowledge();
  const mutation = useScreenMutation({
    write: (input: AreaBody) =>
      hierarchyPort.createArea.write({ path: { plant_id: plantId }, body: input }),
    invalidates: { screen: 'scr01', resources: ['hierarchy'] },
  });
  return (
    <form
      className={styles.form}
      aria-label={text('scr01_hierarchy.create_area')}
      aria-describedby={mutation.error === null ? undefined : noticeId}
      noValidate
      data-part="area_create_form"
      onSubmit={(event) => {
        event.preventDefault();
        const found = areaIssues(body);
        setIssues(found);
        if (found.length > 0 || mutation.status === 'pending') return;
        void mutation.run(body).then(
          (area) => {
            acknowledge({ textKey: 'scr01_hierarchy.ack.area_created', after: area.name });
            setBody(EMPTY);
          },
          () => undefined,
        );
      }}
    >
      <h3>{text('scr01_hierarchy.create_area')}</h3>
      {(['code', 'name'] as const).map((field) => (
        <AdminField
          key={field}
          name={field}
          value={body[field]}
          issues={issues}
          disabled={mutation.status === 'pending'}
          onChange={(value) => {
            setBody({ ...body, [field]: value });
          }}
        />
      ))}
      <button className={styles.button} type="submit" disabled={mutation.status === 'pending'}>
        {text('scr01_hierarchy.create_area')}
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

function RetireArea({ area }: { readonly area: Area }) {
  const noticeId = useId();
  const [confirming, setConfirming] = useState(false);
  const acknowledge = useAcknowledge();
  const mutation = useScreenMutation({
    write: () =>
      hierarchyPort.updateArea.write({
        path: { area_id: area.area_id },
        body: { status: 'retired' },
      }),
    invalidates: { screen: 'scr01', resources: ['hierarchy'] },
  });
  if (!confirming)
    return (
      <button
        type="button"
        className={styles.button}
        data-part="retire_area"
        onClick={() => {
          setConfirming(true);
        }}
      >
        {text('scr01_hierarchy.retire_area')}
      </button>
    );
  return (
    <div role="group" aria-label={text('scr01_hierarchy.retire_area')} data-part="retire_confirm">
      <p data-text-key="scr01_hierarchy.retire_area_confirm">
        {text('scr01_hierarchy.retire_area_confirm')}
      </p>
      <button
        type="button"
        className={styles.button}
        data-part="retire_area_confirmed"
        disabled={mutation.status === 'pending'}
        onClick={() => {
          void mutation.run(undefined).then(
            () => {
              acknowledge({ textKey: 'scr01_hierarchy.ack.area_retired', after: area.name });
            },
            () => undefined,
          );
        }}
      >
        {text('scr01_hierarchy.retire_area_confirmed')}
      </button>
      <button
        type="button"
        className={styles.button}
        disabled={mutation.status === 'pending'}
        onClick={() => {
          setConfirming(false);
          mutation.reset();
        }}
      >
        {text('scr01_hierarchy.retire_cancel')}
      </button>
      <AdminMutationResult
        id={noticeId}
        error={mutation.error}
        status={mutation.status}
        onDismiss={mutation.reset}
      />
    </div>
  );
}

/** Acciones de un área vigente: renombrar y retirar. */
export function AreaActions({ area }: { readonly area: Area }) {
  return (
    <div className={styles.actions} data-part="area_actions">
      <NameForm
        formLabel="scr01_hierarchy.rename_area"
        code={area.code}
        current={area.name}
        ackKey="scr01_hierarchy.ack.area_renamed"
        save={(name) =>
          hierarchyPort.updateArea.write({ path: { area_id: area.area_id }, body: { name } })
        }
      />
      <RetireArea area={area} />
    </div>
  );
}
