/**
 * Panel de contexto objetivo de la zona (RV-15; `ZoneObjectiveContext`, BR-LAZ-63): solo hechos
 * medidos que el servidor congeló al iniciar el análisis (historial por familia, reincidencias,
 * estado del nodo y de las señales, familia, tier, estándar y acciones previas). Ningún valor
 * crudo: toda lista cerrada se muestra con su etiqueta.
 *
 * **Duraciones** (A-154, E7): primero el **tiempo en zona** (A-153), la exposición del episodio,
 * la misma cifra del detalle y de las listas; después, como datos aparte, la del episodio con la
 * espera de cierre («puede incluir» si el servidor no pudo descontarla con certeza) y la de la
 * condición. Un análisis anterior a E7 no trae el tiempo en zona y se lee como antes. En una zona
 * unipersonal no hay cifras por observación (R-EXP-9, D4), y se dice.
 */
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import type { ZoneContext } from '@/ports/scr11RootCause';
import { text } from '@/texts';
import { duration } from '@/texts/duration';
import { label } from '@/texts/labels';

import styles from './root_cause.module.css';

type Durations = ZoneContext['episode_durations'];

/** Las duraciones del episodio, con el tiempo en zona primero (A-154, E7). */
function EpisodeTimesInContext({ durations }: { readonly durations: Durations }) {
  if (durations.single_occupancy === true)
    return <p data-part="durations-single">{text('scr11.context_durations_single')}</p>;
  const inZone = durations.time_in_zone_ms;
  const approximate = durations.time_in_zone_approximate === true;
  return (
    <dl className={styles.facts}>
      {typeof inZone === 'number' && (
        <>
          <dt>{text('scr11.context_time_in_zone')}</dt>
          <dd data-part="time-in-zone" data-approximate={approximate}>
            {approximate && (
              <span aria-hidden="true" data-part="approximate_mark">
                {text('episode_photo_panel.approximate_mark')}{' '}
              </span>
            )}
            <span data-part="time-in-zone-value">{duration(inZone)}</span>
            {' · '}
            {text(
              approximate
                ? 'episode_photo_panel.time_in_zone_approximate'
                : 'episode_photo_panel.time_in_zone_hint',
            )}
          </dd>
        </>
      )}
      <dt>{text(approximate ? 'scr11.context_episode_approximate' : 'scr11.context_episode')}</dt>
      <dd data-part="episode-duration">{measured(durations.episode_ms)}</dd>
      <dt>{text('scr11.context_condition')}</dt>
      <dd data-part="condition-duration">{measured(durations.condition_ms)}</dd>
    </dl>
  );
}

/** Con el único formateador de duraciones de la consola (R-EXP-12, A-154). */
function measured(ms: number | null): string {
  return ms === null ? text('scr11.context_not_measured') : duration(ms);
}

const COVERAGE = [
  ['observable_ms', 'scr11.context_coverage_observable'],
  ['degraded_ms', 'scr11.context_coverage_degraded'],
  ['not_observable_ms', 'scr11.context_coverage_not_observable'],
  ['no_communication_ms', 'scr11.context_coverage_no_communication'],
  ['never_reported_ms', 'scr11.context_coverage_never_reported'],
  ['zone_not_active_ms', 'scr11.context_coverage_zone_not_active'],
] as const;

function None() {
  return <p>{text('scr11.context_none')}</p>;
}

export function ZoneContextPanel({
  context,
  timeZone,
}: {
  readonly context: ZoneContext;
  readonly timeZone: string;
}) {
  const title = text('scr11.context_title');
  return (
    <section className={styles.context} aria-label={title}>
      <h2>{title}</h2>
      <p>{text('scr11.context_intro')}</p>
      <dl className={styles.facts}>
        <dt>{text('scr11.context_family')}</dt>
        <dd data-part="family">{label('predicate_family', context.family)}</dd>
        <dt>{text('scr11.context_tier')}</dt>
        <dd data-part="tier">{label('evidence_tier', context.tier)}</dd>
        <dt>{text('scr11.context_standard')}</dt>
        <dd data-part="standard">
          {context.standard_title_es} ({text('scr11.context_version')}{' '}
          {String(context.standard_version)})
        </dd>
        <dt>{text('scr11.context_observability')}</dt>
        <dd data-part="observability">
          {label('observability_state', context.observability_state_at_event)}
        </dd>
        <dt>{text('scr11.context_period')}</dt>
        <dd data-part="period">
          <TimestampWithOffset instant={context.period.from} timeZone={timeZone} />{' '}
          {text('scr11.context_period_to')}{' '}
          <TimestampWithOffset instant={context.period.to} timeZone={timeZone} />
        </dd>
        <dt>{text('scr11.context_recurrences')}</dt>
        <dd data-part="recurrences">{String(context.recurrences_in_period)}</dd>
      </dl>
      <h3>{text('scr11.context_standard_text')}</h3>
      <blockquote className={styles.quote} data-part="standard-text">
        {context.standard_text}
      </blockquote>

      <h3>{text('scr11.context_coverage')}</h3>
      <dl className={styles.facts} data-part="coverage">
        {COVERAGE.map(([field, key]) => (
          <div key={field} className={styles.pair}>
            <dt>{text(key)}</dt>
            <dd>{duration(context.coverage_summary_period[field])}</dd>
          </div>
        ))}
      </dl>

      <h3>{text('scr11.context_nodes')}</h3>
      {context.node_state.length === 0 ? (
        <None />
      ) : (
        <ul aria-label={text('scr11.context_nodes')}>
          {context.node_state.map((node, index) => (
            <li key={index} data-part="node">
              {label('communication_state', node.communication_state)}
              {' · '}
              {node.last_heartbeat_at === null ? (
                text('scr11.context_no_heartbeat')
              ) : (
                <>
                  {text('scr11.context_last_heartbeat')}{' '}
                  <TimestampWithOffset instant={node.last_heartbeat_at} timeZone={timeZone} />
                </>
              )}
            </li>
          ))}
        </ul>
      )}

      <h3>{text('scr11.context_signals')}</h3>
      {context.signals_by_role.length === 0 ? (
        <None />
      ) : (
        <ul aria-label={text('scr11.context_signals')}>
          {context.signals_by_role.map((signal, index) => (
            <li key={index} data-part="signal">
              {label('signal_role', signal.role)}: {label('signal_value', signal.value)}
              {signal.valid ? null : ` (${text('scr11.context_signal_invalid')})`}
            </li>
          ))}
        </ul>
      )}

      <h3>{text('scr11.context_durations')}</h3>
      <EpisodeTimesInContext durations={context.episode_durations} />

      <h3>{text('scr11.context_history')}</h3>
      {context.finding_counts_by_family_in_period.length === 0 ? (
        <None />
      ) : (
        <ul aria-label={text('scr11.context_history')}>
          {context.finding_counts_by_family_in_period.map((entry, index) => (
            <li key={index} data-part="family-count">
              {label('predicate_family', entry.family)}: {String(entry.count)}
            </li>
          ))}
        </ul>
      )}

      <h3>{text('scr11.context_previous_actions')}</h3>
      {context.previous_actions.length === 0 ? (
        <None />
      ) : (
        <ul aria-label={text('scr11.context_previous_actions')}>
          {context.previous_actions.map((action, index) => (
            <li key={index} data-part="previous-action">
              {label('action_type', action.action_type)} ·{' '}
              {label('finding_lifecycle_state', action.outcome)}
              {action.closed_at == null ? null : (
                <>
                  {' · '}
                  {text('scr11.context_closed_at')}{' '}
                  <TimestampWithOffset instant={action.closed_at} timeZone={timeZone} />
                </>
              )}
              {action.recurrence_after_days == null
                ? null
                : ` · ${text('scr11.context_recurrence_after')}: ${String(
                    action.recurrence_after_days,
                  )}`}
            </li>
          ))}
        </ul>
      )}

      <h3>{text('scr11.context_previous_causes')}</h3>
      {context.previous_cause_categories.length === 0 ? (
        <None />
      ) : (
        <ul aria-label={text('scr11.context_previous_causes')}>
          {context.previous_cause_categories.map((entry, index) => (
            <li key={index} data-part="previous-cause">
              {label('cause_category', entry.category)}: {String(entry.count)}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
