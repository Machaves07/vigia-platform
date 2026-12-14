/** Las pestañas con su número y la zona, en botones si caben o en una lista agrupada por área. */
import type { ReactNode } from 'react';

import { ZoneOptions } from '@/components/AreaFilter/AreaFilter';
import { fill } from '@/pages/scr13/metrics/format';
import type { Plant } from '@/ports/scr08Findings';
import { text } from '@/texts';

import styles from './observations.module.css';

/** Con más zonas, los botones no caben en una línea. */
const MOST_BUTTONS = 4;

export function ZoneFilter({
  plants,
  zoneId,
  onPick,
}: {
  readonly plants: readonly Plant[];
  readonly zoneId: string | null;
  readonly onPick: (zoneId: string | null) => void;
}): ReactNode {
  const zones = plants.flatMap((plant) => plant.zones);
  if (zones.length < 2) return null;
  const all = fill('scr08_lists.all_zones', { count: zones.length });
  if (zones.length > MOST_BUTTONS)
    return (
      <select
        className={styles.picker}
        aria-label={text('scr08_lists.zone')}
        value={zoneId ?? ''}
        onChange={(event) => {
          onPick(event.target.value === '' ? null : event.target.value);
        }}
      >
        <option value="">{all}</option>
        <ZoneOptions plants={plants} />
      </select>
    );
  return (
    <div className={styles.segmented} role="group" aria-label={text('scr08_lists.zone')}>
      {[{ zone_id: null, name: all }, ...zones].map(({ zone_id: id, name }) => (
        <button
          key={id ?? 'all'}
          type="button"
          aria-pressed={id === zoneId}
          data-zone={id ?? 'all'}
          onClick={() => {
            onPick(id);
          }}
        >
          {name}
        </button>
      ))}
    </div>
  );
}

export interface TabView<T extends string> {
  readonly id: T;
  readonly name: string;
  readonly count: number;
  readonly warns?: boolean;
}

export function Tabs<T extends string>({
  label,
  tabs,
  value,
  onPick,
}: {
  readonly label: string;
  readonly tabs: readonly TabView<T>[];
  readonly value: T;
  readonly onPick: (id: T) => void;
}): ReactNode {
  return (
    <div
      className={`${styles.segmented ?? ''} ${styles.tabs ?? ''}`}
      role="group"
      aria-label={label}
    >
      {tabs.map(({ id, name, count, warns = false }) => (
        <button
          key={id}
          type="button"
          aria-pressed={id === value}
          data-tab={id}
          data-warns={warns}
          onClick={() => {
            onPick(id);
          }}
        >
          {name} <span data-value={count}>{count}</span>
        </button>
      ))}
    </div>
  );
}
