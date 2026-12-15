/** Un texto que casi nunca hace falta: plegado, y abierto si ya tiene algo o algo que corregir. */
import { useState, type ReactNode } from 'react';

import type { Notice } from '@/components/NoticeStack/notice';
import type { reasonLimits } from '@/components/ReasonField/limits';
import { ReasonField, reasonIssueKey } from '@/components/ReasonField/ReasonField';
import { text } from '@/texts';

type Limits = ReturnType<typeof reasonLimits>;

/** ¿Vale lo escrito, o está vacío? */
export const moreReady = (value: string | undefined, limits: Limits): boolean =>
  reasonIssueKey(value ?? '', limits, { loopText: true, optional: true }) === null;

export function More({
  name,
  ask,
  label,
  value = '',
  limits,
  showErrors,
  notice,
  onChange,
}: {
  readonly name: string;
  /** La clave de lo que invita a escribirlo, y la del campo. */
  readonly ask: string;
  readonly label: string;
  readonly value: string | undefined;
  readonly limits: Limits;
  readonly showErrors: boolean;
  readonly notice: Notice | undefined;
  readonly onChange: (value: string) => void;
}): ReactNode {
  const [opened, setOpened] = useState(value !== '');
  return (
    <details
      open={opened || value !== '' || notice !== undefined}
      data-part={`more_${name}`}
      onToggle={(event) => {
        setOpened(event.currentTarget.open);
      }}
    >
      <summary>{text(ask)}</summary>
      <ReasonField
        name={name}
        label={text(label)}
        value={value}
        limits={limits}
        optional
        loopText
        showErrors={showErrors}
        notice={notice}
        onChange={onChange}
      />
    </details>
  );
}
