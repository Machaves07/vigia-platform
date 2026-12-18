/**
 * Los compromisos de la reunión. El servidor los guarda sobre el informe sellado de una zona, así que
 * en el mes en curso no se anotan: se dice, y se lleva a los que siguen abiertos. El responsable se
 * elige entre las personas que ya se ven al asignar una acción; no se escribe ningún identificador.
 */
import { useCallback, useEffect, useId, useState, type ReactNode } from 'react';
import { Link } from 'react-router';

import { DateInput } from '@/components/DateFields/DateFields';
import { dateText } from '@/components/DateFields/parse';
import { LeaveWarning } from '@/components/LeaveDialog/LeaveDialog';
import { useFormCheck } from '@/components/DateFields/useFormCheck';
import { counted, fill } from '@/pages/scr13/metrics/format';
import { ScreenState } from '@/pages/shared/ScreenState';
import shared from '@/pages/shared/zone.module.css';
import {
  monthlyPort,
  type Commitment,
  type CommitmentInput,
  type Responsible,
  type SealedMonth,
} from '@/ports/scr12Monthly';
import { useScreenMutation } from '@/state/query';
import { text } from '@/texts';
import { label, personName } from '@/texts/labels';

import { MonthlyWriteError, useMonthlyRead, type MonthlyContext } from '../common';
import { UpdateCommitment } from '../package/Commitments';
import styles from './month.module.css';
import { capital, monthName } from './names';

const COMMITMENTS = 'GET /accreditation/commitments';
const RESPONSIBLES = 'GET /accreditation/monthly-packages/{package_id}/responsibles';

/** En una reunión basta: el servidor admite más. */
const MOST_CHARS = 300;
const LEAST_CHARS = 20;

function useResponsibles(context: MonthlyContext, packageId: string) {
  return useMonthlyRead(
    context,
    RESPONSIBLES,
    { package_id: packageId },
    (signal) => monthlyPort.responsibles.read({ path: { package_id: packageId } }, signal),
    context.canChoose && packageId !== '',
  );
}

const caption = (person: Responsible) =>
  `${personName(person.display_name)} · ${person.roles.map((role) => label('role', role)).join(', ')}`;

/** Los compromisos de una zona en ese mes. */
function ZoneCommitments({
  context,
  row,
  name,
  waits,
  onArrived,
  onSaved,
}: {
  readonly context: MonthlyContext;
  readonly row: SealedMonth;
  /** Si hay varias zonas, la suya. */
  readonly name: string | null;
  /** Lo de arriba todavía está llegando: se lee, pero no se enseña. */
  readonly waits: boolean;
  readonly onArrived: (packageId: string) => void;
  readonly onSaved: () => void;
}): ReactNode {
  const query = useMonthlyRead(
    context,
    COMMITMENTS,
    { zone_id: row.zone_id, period: row.period },
    (signal) =>
      monthlyPort.commitments.read({ query: { zone_id: row.zone_id, period: row.period } }, signal),
  );
  const settled = query.data !== undefined || query.error !== null;
  useEffect(() => {
    if (settled) onArrived(row.package_id);
  }, [onArrived, row.package_id, settled]);
  const people = useResponsibles(context, row.package_id);
  const who = (item: Commitment) => {
    if (people.data === undefined) return text('scr12_month.commit.who_unknown');
    const { items, truncated } = people.data;
    const person = items.find((each) => each.user_id === item.responsible_user_id);
    return person === undefined
      ? text(truncated ? 'scr12_month.commit.who_unknown' : 'scr12_month.commit.who_gone')
      : personName(person.display_name);
  };
  if (waits) return null;
  if (query.data === undefined)
    return query.error === null ? (
      <ScreenState state="loading" />
    ) : (
      <p role="status">{text('scr12_month.commit.unknown')}</p>
    );
  return (
    <div data-part="zone_commitments" data-zone={row.zone_id}>
      {name !== null && <h3>{name}</h3>}
      {query.error !== null && (
        <p role="status" data-part="commitments_stale">
          {text('scr12_month.commit.stale')}
        </p>
      )}
      {query.data.length === 0 ? (
        <p className={styles.muted}>
          {fill('scr12_month.commit.none', { month: monthName(row.period) })}
        </p>
      ) : (
        <ul className={styles.list}>
          {query.data.map((item) => (
            <li key={item.commitment_id}>
              <b>{item.text}</b>
              <small>
                {[
                  who(item),
                  fill('scr12_month.commit.by', { day: dateText(item.due_date) || item.due_date }),
                  label('commitment_state', item.state),
                ].join(' · ')}
              </small>
              {item.closed_note !== null && <p>{item.closed_note}</p>}
              {context.canCommit && (
                <details className={`${shared.fold ?? ''} ${styles.noPrint ?? ''}`}>
                  <summary>{text('scr12_month.commit.change')}</summary>
                  <div className={styles.form}>
                    <UpdateCommitment
                      item={item}
                      onSaved={() => {
                        void query.refresh();
                        onSaved();
                      }}
                    />
                  </div>
                </details>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function NewCommitment({
  context,
  rows,
  nameOf,
  onDraft,
  onSaved,
}: {
  readonly context: MonthlyContext;
  readonly rows: readonly SealedMonth[];
  readonly nameOf: (id: string) => string;
  readonly onDraft: (writing: boolean) => void;
  readonly onSaved: () => void;
}): ReactNode {
  const id = useId();
  const [packageId, setPackageId] = useState(rows[0]?.package_id ?? '');
  const [value, setValue] = useState('');
  const [responsible, setResponsible] = useState('');
  const [due, setDue] = useState('');
  const check = useFormCheck();
  const writing = value.trim() !== '';
  useEffect(() => {
    onDraft(writing);
    return () => {
      onDraft(false);
    };
  }, [onDraft, writing]);
  const people = useResponsibles(context, packageId);
  const mutation = useScreenMutation({
    write: (commitment: CommitmentInput) =>
      monthlyPort.recordCommitments.write({
        path: { package_id: packageId },
        body: { commitments: [commitment] },
      }),
    invalidates: { screen: 'scr12', resources: ['commitments'] },
  });
  return (
    <form
      className={`${styles.form ?? ''} ${styles.noPrint ?? ''}`}
      aria-label={text('scr12_month.commit.add')}
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (!check.run(event.currentTarget)) return;
        void mutation
          .run({ text: value, responsible_user_id: responsible, due_date: due })
          .then(() => {
            setValue('');
            setResponsible('');
            setDue('');
            onSaved();
          })
          .catch(() => undefined);
      }}
    >
      <LeaveWarning dirty={writing} />
      <MonthlyWriteError error={mutation.error} id={`${id}-error`} />
      {rows.length > 1 && (
        <>
          <label htmlFor={`${id}-zone`}>{text('scr12_month.commit.zone')}</label>
          <select
            id={`${id}-zone`}
            value={packageId}
            onChange={(event) => {
              setPackageId(event.target.value);
              // Quién puede responder depende de la zona.
              setResponsible('');
              mutation.reset();
            }}
          >
            {rows.map((row) => (
              <option key={row.package_id} value={row.package_id}>
                {nameOf(row.zone_id)}
              </option>
            ))}
          </select>
        </>
      )}
      <label htmlFor={`${id}-text`}>{text('scr12_month.commit.text')}</label>
      <textarea
        id={`${id}-text`}
        name="text"
        required
        rows={2}
        minLength={LEAST_CHARS}
        maxLength={MOST_CHARS}
        value={value}
        {...check.field('text')}
        onChange={(event) => {
          setValue(event.target.value);
          check.clear('text');
          mutation.reset();
        }}
      />
      {check.error('text')}
      <label htmlFor={`${id}-responsible`}>{text('scr12_month.commit.responsible')}</label>
      <select
        id={`${id}-responsible`}
        name="responsible_user_id"
        required
        value={responsible}
        {...check.field('responsible_user_id')}
        onChange={(event) => {
          setResponsible(event.target.value);
          check.clear('responsible_user_id');
          mutation.reset();
        }}
      >
        <option value="">
          {text(
            people.error === null
              ? 'scr12_month.commit.choose'
              : 'scr12_month.commit.people_unknown',
          )}
        </option>
        {people.data?.items.map((person) => (
          <option key={person.user_id} value={person.user_id}>
            {caption(person)}
          </option>
        ))}
      </select>
      {check.error('responsible_user_id')}
      {people.data?.truncated === true && (
        <p data-part="people_cut">
          {fill('scr12_month.commit.people_cut', { count: people.data.items.length })}
        </p>
      )}
      <label htmlFor={`${id}-due`}>{text('scr12_month.commit.due')}</label>
      <DateInput
        id={`${id}-due`}
        name="due_date"
        required
        value={due}
        {...check.field('due_date')}
        onChange={(next) => {
          setDue(next);
          check.clear('due_date');
          mutation.reset();
        }}
      />
      {check.error('due_date')}
      <button type="submit" disabled={mutation.status === 'pending'}>
        {text('scr12_month.commit.add')}
      </button>
      {mutation.status === 'success' && <p role="status">{text('scr12_month.commit.saved')}</p>}
    </form>
  );
}

/**
 * El formulario para anotar otro y, debajo, los de un mes sellado: así, al llegar o al crecer la lista
 * no mueve lo que se está escribiendo.
 */
export function Commitments({
  context,
  rows,
  nameOf,
  month,
  waits,
  onDraft,
  onSaved,
}: {
  readonly context: MonthlyContext;
  readonly rows: readonly SealedMonth[];
  readonly nameOf: (id: string) => string;
  readonly month: string;
  /** Lo de arriba todavía está llegando. */
  readonly waits: boolean;
  readonly onDraft: (writing: boolean) => void;
  readonly onSaved: () => void;
}): ReactNode {
  const [arrived, setArrived] = useState<ReadonlySet<string>>(new Set());
  const onArrived = useCallback((packageId: string) => {
    setArrived((now) => (now.has(packageId) ? now : new Set([...now, packageId])));
  }, []);
  return (
    <section className={shared.card} aria-labelledby="scr12-month-commit" data-part="commitments">
      <h2 id="scr12-month-commit">
        {fill('scr12_month.commit.title', { month: monthName(month) })}
      </h2>
      {waits && <ScreenState state="loading" />}
      {!waits && context.canCommit && context.canChoose && rows.length > 0 && (
        <NewCommitment
          context={context}
          rows={rows}
          nameOf={nameOf}
          onDraft={onDraft}
          onSaved={onSaved}
        />
      )}
      {rows.map((row, index) => (
        <ZoneCommitments
          key={row.package_id}
          context={context}
          row={row}
          name={rows.length > 1 ? nameOf(row.zone_id) : null}
          waits={waits || rows.slice(0, index).some((each) => !arrived.has(each.package_id))}
          onArrived={onArrived}
          onSaved={onSaved}
        />
      ))}
    </section>
  );
}

/** En un mes sin informe: los que siguen abiertos de los meses sellados y dónde se anota otro. */
export function OpenCommitments({
  rows,
  waits,
}: {
  readonly rows: readonly SealedMonth[];
  /** Lo de arriba todavía está llegando. */
  readonly waits: boolean;
}): ReactNode {
  const periods = [...new Set(rows.map(({ period }) => period))].sort().reverse();
  const open = periods
    .map((period) => ({
      period,
      count: rows
        .filter((row) => row.period === period)
        .reduce((total, row) => total + row.open_commitments, 0),
    }))
    .filter(({ count }) => count > 0);
  const newest = periods[0];
  return (
    <section className={shared.card} aria-labelledby="scr12-month-commit" data-part="commitments">
      <h2 id="scr12-month-commit">{text('scr12_month.commit.open')}</h2>
      {waits ? (
        <ScreenState state="loading" />
      ) : open.length === 0 ? (
        <p className={styles.muted}>{text('scr12_month.commit.open_none')}</p>
      ) : (
        <ul className={styles.list}>
          {open.map(({ period, count }) => (
            <li key={period}>
              <Link to={`/reports/month?m=${period}`}>
                {counted('scr12_month.commit.open_in', count, {
                  Month: capital(monthName(period)),
                })}
              </Link>
            </li>
          ))}
        </ul>
      )}
      {!waits && (
        <p className={styles.muted} data-part="where_to_commit">
          {text('scr12_month.commit.where')}{' '}
          {newest !== undefined && (
            <Link className={styles.noPrint} to={`/reports/month?m=${newest}`}>
              {fill('scr12_month.commit.go', { month: monthName(newest) })}
            </Link>
          )}
        </p>
      )}
    </section>
  );
}
