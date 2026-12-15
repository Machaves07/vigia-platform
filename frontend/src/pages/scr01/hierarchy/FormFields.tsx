/** Campos locales: avisos anclados sin descartar lo escrito ni reintentar mutaciones. */
import { createContext, useContext, useId, useState, type ReactNode } from 'react';
import { FieldNotice, NoticeStack } from '@/components/NoticeStack/NoticeStack';
import { isAnchored } from '@/components/NoticeStack/notice';
import { hierarchyClock, hierarchyNotice, type ValidationIssue } from '@/ports/scr01Hierarchy';
import { text } from '@/texts';
import styles from '../scr01.module.css';

export function AdminField({
  name,
  value,
  onChange,
  issues,
  type = 'text',
  min,
  max,
  disabled = false,
  label = `scr01_hierarchy.${name}`,
}: {
  /** La clave del nombre, si no es la del campo. */
  readonly label?: string;
  readonly name: string;
  readonly value: string;
  readonly onChange: (value: string) => void;
  readonly issues: readonly ValidationIssue[];
  readonly type?: 'number' | 'text';
  readonly min?: number;
  readonly max?: number;
  readonly disabled?: boolean;
}) {
  const id = useId();
  const issue = issues.find((entry) => entry.field === name);
  return (
    <div className={styles.field}>
      <label htmlFor={id}>{text(label)}</label>
      <input
        className={styles.input}
        id={id}
        name={name}
        value={value}
        type={type}
        min={min}
        max={max}
        step={type === 'number' ? 1 : undefined}
        required
        disabled={disabled}
        aria-invalid={issue !== undefined}
        aria-describedby={issue === undefined ? undefined : `${id}-error`}
        onChange={(event) => {
          onChange(event.currentTarget.value);
        }}
      />
      {issue !== undefined && (
        <p id={`${id}-error`} data-text-key={issue.key}>
          {text(issue.key)}
        </p>
      )}
    </div>
  );
}

export function AdminMutationResult({
  id,
  error,
  status,
  onDismiss,
}: {
  readonly id: string;
  readonly error: Error | null;
  readonly status: string;
  readonly onDismiss: () => void;
}) {
  const notice = hierarchyNotice(error);
  return (
    <div id={id}>
      {status === 'success' && <p role="status">{text('scr01_hierarchy.saved')}</p>}
      {notice !== null &&
        (isAnchored(notice) ? (
          <FieldNotice id={`${id}-notice`} notice={notice} />
        ) : (
          <NoticeStack notices={[notice]} clock={hierarchyClock()} onDismiss={onDismiss} />
        ))}
      {error !== null && notice === null && <p role="alert">{text('screen_state.error')}</p>}
    </div>
  );
}

/** Lo que cambió en una operación de la jerarquía (TASK-622): «Zona renombrada: “A” → “B”». */
export interface Acknowledgement {
  /** Clave del acuse («Zona renombrada»). */
  readonly textKey: string;
  readonly before?: string;
  readonly after: string;
}

const AcknowledgementContext = createContext<(ack: Acknowledgement) => void>(() => undefined);

/** Anuncia el acuse en la región de la página (sobrevive a que el árbol mueva o retire el elemento). */
export function useAcknowledge(): (ack: Acknowledgement) => void {
  return useContext(AcknowledgementContext);
}

/** La región de acuses (`role="status"`, educada) y su proveedor para los formularios de la página. */
export function AcknowledgementRegion({ children }: { readonly children: ReactNode }) {
  const [ack, setAck] = useState<Acknowledgement | null>(null);
  return (
    <AcknowledgementContext.Provider value={setAck}>
      <p role="status" data-part="acknowledgement" data-text-key={ack?.textKey}>
        {ack === null
          ? null
          : `${text(ack.textKey)}: ${ack.before === undefined ? '' : `“${ack.before}” → `}“${ack.after}”`}
      </p>
      {children}
    </AcknowledgementContext.Provider>
  );
}
