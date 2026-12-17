import { formatInTimeZone } from 'date-fns-tz';
import type { ReactNode } from 'react';
import { Link } from 'react-router';

import { counted, fill, longDay } from '@/pages/scr13/metrics/format';
import { missingText, protectionText } from '@/pages/shared/controlText';
import { observationPath } from '@/pages/shared/observationOrigin';
import zone from '@/pages/shared/zone.module.css';
import type { Solution } from '@/pages/shared/useSolutions';
import { text } from '@/texts';
import { personName } from '@/texts/labels';
import styles from './solutions.module.css';

const DAY = 86_400_000;
const daysBetween = (from: string, to: string) =>
  Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / DAY);

/** «Faltan 7 días», «Vence hoy» o «Venció hace 2 días». */
function dueText({ overdue, due_day }: Solution, today: string): string {
  const days = daysBetween(today, due_day);
  if (overdue)
    return days < 0 ? counted('scr08_solutions.late', -days) : text('scr08_solutions.late_now');
  return days <= 0 ? text('scr08_solutions.due_today') : counted('scr08_solutions.left', days);
}

/** Una solución en curso. */
export function SolutionItem({
  item,
  zoneId,
  timeZone,
  today,
  canAct,
}: {
  readonly item: Solution;
  readonly zoneId: string;
  readonly timeZone: string;
  readonly today: string;
  readonly canAct: boolean;
}): ReactNode {
  const { control } = item;
  const seen = formatInTimeZone(item.occurred_at, timeZone, 'yyyy-MM-dd');
  // Una dudosa confirmada no está en la línea del día: su dirección lo dice.
  const to = observationPath({
    id: item.finding_state_id,
    zoneId,
    day: seen,
    ...(item.subject_kind === 'detection' ? { doubtful: true } : {}),
  });
  const origin = { from: 'solutions', view: zoneId } as const;
  const name = item.assignee_display_name?.trim() ?? '';
  const protects =
    control === null
      ? null
      : protectionText({
          protection: control.protection,
          protectionDetail: control.protection_detail ?? '',
        });
  return (
    <li className={zone.card} data-part="solution" data-overdue={item.overdue}>
      <p className={styles.top}>
        <span className={zone.tag} data-tone={item.overdue ? 'late' : undefined} data-part="due">
          {dueText(item, today)}
        </span>
        <span data-part="seen">
          {item.time_aggregated
            ? fill('scr08_solutions.seen_day', { day: longDay(seen) })
            : fill('scr08_solutions.seen', {
                day: longDay(seen),
                time: formatInTimeZone(item.occurred_at, timeZone, 'HH:mm'),
              })}
        </span>
      </p>
      <h2>{item.summary}</h2>
      <dl className={styles.facts}>
        <dt>{text('scr08_solutions.who')}</dt>
        <dd>{name === '' ? text('scr08_solutions.who_unknown') : personName(name)}</dd>
        <dt>{text(item.overdue ? 'scr08_solutions.was_due' : 'scr08_solutions.is_due')}</dt>
        <dd>
          {longDay(item.due_day)}
          {item.overdue && control !== null && ` · ${text('scr08_solutions.expires_anyway')}`}
        </dd>
        <dt>{text('scr13_control.protects')}</dt>
        <dd data-part="protects">
          {protects === null ? (
            <span className={zone.tag} data-tone="warn">
              {text('scr08_solutions.no_control')}
            </span>
          ) : (
            <>
              {protects}{' '}
              {control !== null && (
                <span className={styles.muted}>
                  {fill('scr13_control.checked', { day: longDay(control.verified_day) })}
                </span>
              )}
            </>
          )}
          {item.replaced_action_control && (
            <span className={styles.muted} data-part="replaced">
              {' '}
              {text('scr08_solutions.replaced')}
            </span>
          )}
        </dd>
        {control !== null && (
          <>
            <dt>{text('scr13_control.lacks')}</dt>
            <dd>
              {missingText({
                missing: control.missing,
                missingDetail: control.missing_detail ?? '',
              })}
            </dd>
            <dt>{text('scr13_control.next_review')}</dt>
            <dd data-part="review" data-late={control.review_late}>
              {control.review_late ? (
                <span className={zone.tag} data-tone="warn">
                  {fill('scr08_solutions.review_late', { day: longDay(control.review_day) })}
                </span>
              ) : control.review_day === today ? (
                <b>{text('scr08_solutions.review_today')}</b>
              ) : (
                longDay(control.review_day)
              )}
            </dd>
          </>
        )}
      </dl>
      <div className={styles.buttons}>
        {canAct && (
          <Link
            className={styles.primary}
            to={to}
            state={{ origin, control: true }}
            data-part="control"
          >
            {text(control === null ? 'scr13_control.open' : 'scr13_control.review_it')}
          </Link>
        )}
        <Link to={to} state={{ origin }} data-part="open">
          {text('scr08_solutions.open')}
        </Link>
      </div>
    </li>
  );
}
