/**
 * Cambio de nombre de una planta, una zona o un área (TASK-622; API de TASK-620): solo el nombre;
 * el código se muestra y no se edita. Tras guardar, el acuse dice lo que cambió («Zona renombrada:
 * “Fabricación · POPE” → “Zona Azul Pope”», en la región de acuses de la página) y la jerarquía se relee (la respuesta nunca se mezcla
 * con ella: la de la planta ni siquiera trae sus zonas).
 */
import { useId, useState } from 'react';
import { nameIssues, type ValidationIssue } from '@/ports/scr01Hierarchy';
import { useScreenMutation } from '@/state/query';
import { text } from '@/texts';
import { AdminField, AdminMutationResult, useAcknowledge } from './FormFields';
import styles from '../scr01.module.css';

export function NameForm({
  formLabel,
  code,
  current,
  ackKey,
  save,
}: {
  /** Clave del título y del botón («Renombrar zona»). */
  readonly formLabel: string;
  readonly code: string;
  readonly current: string;
  /** Clave del acuse («Zona renombrada»). */
  readonly ackKey: string;
  readonly save: (name: string) => Promise<unknown>;
}) {
  const noticeId = useId();
  const [name, setName] = useState('');
  const [issues, setIssues] = useState<readonly ValidationIssue[]>([]);
  const acknowledge = useAcknowledge();
  const mutation = useScreenMutation({
    write: (value: string) => save(value),
    invalidates: { screen: 'scr01', resources: ['hierarchy'] },
  });
  return (
    <form
      className={styles.form}
      aria-label={`${text(formLabel)} ${code}`}
      aria-describedby={mutation.error === null ? undefined : noticeId}
      noValidate
      data-part="name_form"
      onSubmit={(event) => {
        event.preventDefault();
        const found = nameIssues({ name });
        setIssues(found);
        if (found.length > 0 || mutation.status === 'pending') return;
        const before = current;
        void mutation.run(name).then(
          () => {
            acknowledge({ textKey: ackKey, before, after: name });
            setName('');
          },
          () => undefined,
        );
      }}
    >
      <p>
        {text('scr01_hierarchy.code')}: <span data-part="fixed_code">{code}</span>{' '}
        <span data-text-key="scr01_hierarchy.code_fixed">
          ({text('scr01_hierarchy.code_fixed')})
        </span>
      </p>
      <AdminField
        name="name"
        value={name}
        issues={issues}
        disabled={mutation.status === 'pending'}
        onChange={(value) => {
          setName(value);
        }}
      />
      <button className={styles.button} type="submit" disabled={mutation.status === 'pending'}>
        {text(formLabel)}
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
