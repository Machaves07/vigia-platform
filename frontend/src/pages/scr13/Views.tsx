/** RV-17: proyecciones explícitas. Ningún objeto de la API se vuelca al árbol. */
import { formatInTimeZone } from 'date-fns-tz';
import { MetricsChart } from '@/components/MetricsChart/MetricsChart';
import { parseMetricsSeries } from '@/components/MetricsChart/metrics';
import { CoverageTimeline } from '@/components/CoverageTimeline/CoverageTimeline';
import { ScreenState } from '@/pages/shared/ScreenState';
import {
  acceptsOrganization,
  type MetricsContext,
  type MetricSnapshot,
  type Exposure,
  type Adoption,
  type Overdue,
} from '@/ports/scr13Metrics';
import type { CoverageComposite, CoveragePeriod } from '@/state/coverage/compose';
import type { Clock } from '@/state/clock';
import { shownOverdueDays } from '@/components/StatusChip/StatusChip';
import { text } from '@/texts';
import { durationOfMinutes } from '@/texts/duration';

export function MetricView({
  data,
  zoneName,
  ...context
}: { readonly data: MetricSnapshot; readonly zoneName: string } & MetricsContext) {
  if (!acceptsOrganization(data.organization_id, context)) return <ScreenState state="error" />;
  if (!/^[0-9]{4}-(0[1-9]|1[0-2])$/.test(data.period)) return <ScreenState state="error" />;
  return (
    <section aria-label={zoneName}>
      <h2>
        {zoneName} · {data.period}
      </h2>
      {data.values
        .filter((metric) => metric.key !== 'exposure')
        .map((metric, index) => (
          <section key={index} aria-label={text(`scr13.${metric.key}`)}>
            <h3>{text(`scr13.${metric.key}`)}</h3>
            {metric.status === 'not_computable' || metric.value == null ? (
              <>
                <p>{text('scr13.not_computable')}</p>
                {metric.not_computable_reason_es != null && (
                  <p>{metric.not_computable_reason_es}</p>
                )}
              </>
            ) : (
              <>
                {metric.status === 'partial' && <p>{text('scr13.partial')}</p>}
                {metric.partial_reason_es != null && <p>{metric.partial_reason_es}</p>}
                <SeriesView
                  title={text(`scr13.${metric.key}`)}
                  valueLabel={text(`scr13.${metric.unit}`)}
                  series={{
                    visualization: 'table',
                    dimensions: ['zone', 'period'],
                    points: [{ zone: zoneName, period: data.period, value: metric.value }],
                  }}
                />
              </>
            )}
          </section>
        ))}
    </section>
  );
}

/** Una serie externa se valida antes de pintar, también en la vista registrada. */
export function SeriesView({
  series,
  title = text('scr13.hours'),
  valueLabel,
}: {
  readonly series: unknown;
  readonly title?: string;
  /** Qué mide la serie: sin valor por defecto, para que ningún gráfico herede un nombre viejo. */
  readonly valueLabel: string;
}) {
  return <MetricsChart title={title} valueLabel={valueLabel} series={parseMetricsSeries(series)} />;
}

function minute(value: number) {
  return `${String(Math.floor(value / 60)).padStart(2, '0')}:${String(value % 60).padStart(2, '0')}`;
}

function annotationTime(value: string, timeZone: string) {
  const instant = Date.parse(value);
  return Number.isFinite(instant)
    ? formatInTimeZone(instant, timeZone, 'yyyy-MM-dd HH:mm:ss XXX')
    : text('scr13.annotation_time_unavailable');
}

export function ExposureView({
  data,
  composite,
  clock,
  timeZone,
  onPeriodChange,
}: {
  readonly data: Exposure;
  readonly composite: CoverageComposite;
  readonly clock: Clock;
  readonly timeZone: string;
  readonly onPeriodChange: (period: CoveragePeriod) => void;
}) {
  // Fallo cerrado: ni una cifra fuera de su cobertura, tampoco durante el cambio de periodo.
  if (
    composite.status !== 'complete' ||
    composite.period.fromMs !== Date.parse(data.period_from) ||
    composite.period.toMs !== Date.parse(data.period_to) ||
    Date.parse(data.coverage_timeline.period.from) !== composite.period.fromMs ||
    Date.parse(data.coverage_timeline.period.to) !== composite.period.toMs
  )
    return <ScreenState state="unavailable" />;
  if (data.status === 'not_computable')
    return (
      <section aria-label={text('scr13.exposure')}>
        <p>{text('scr13.not_computable')}</p>
        <p>{data.usage_notice_es}</p>
        {data.partial_reason_es !== null && <p>{data.partial_reason_es}</p>}
      </section>
    );
  return (
    <section aria-label={text('scr13.exposure')}>
      <h2>
        {text('scr13.exposure')} · {data.period}
      </h2>
      <p>{data.usage_notice_es}</p>
      <p>
        {text(
          data.status === 'partial' || data.observable_coverage_percent < 80
            ? 'scr13.partial'
            : 'scr13.computed',
        )}
      </p>
      {data.partial_reason_es !== null && <p>{data.partial_reason_es}</p>}
      <dl>
        <dt>{text('scr13.confirmed_time')}</dt>
        <dd>{durationOfMinutes(data.confirmed_minutes)}</dd>
        <dt>{text('scr13.pending_time')}</dt>
        <dd>{durationOfMinutes(data.pending_classification_minutes)}</dd>
        <dt>{text('scr13.coverage')}</dt>
        <dd>{data.observable_coverage_percent}</dd>
      </dl>
      <fieldset disabled>
        <legend>{text('scr13.period')}</legend>
        <CoverageTimeline
          composite={composite}
          clock={clock}
          timeZone={timeZone}
          onPeriodChange={onPeriodChange}
        />
      </fieldset>
      {/* Se preserva el ancho del cubo del servidor; nunca se reconstruyen horas individuales. */}
      <table>
        <caption>{text('scr13.hours')}</caption>
        <thead>
          <tr>
            <th scope="col">{text('scr13.window')}</th>
            <th scope="col">{text('scr13.confirmed_time')}</th>
          </tr>
        </thead>
        <tbody>
          {data.hourly_distribution.map((bucket) => (
            <tr key={bucket.start_minute_of_day}>
              <th scope="row">
                {minute(bucket.start_minute_of_day)}–
                {minute(bucket.start_minute_of_day + bucket.width_minutes)}
              </th>
              <td>{durationOfMinutes(bucket.confirmed_minutes)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.coverage_timeline.annotations.length > 0 && (
        <section aria-label={text('scr13.annotations')}>
          <h3>{text('scr13.annotations')}</h3>
          <ul>
            {data.coverage_timeline.annotations.map((note, index) => (
              <li key={index}>
                {text(
                  note.kind === 'gate_revoked'
                    ? 'scr13.gate_revoked'
                    : note.kind === 'acceptance_not_current'
                      ? 'scr13.acceptance_not_current'
                      : 'scr13.annotation',
                )}
                : {annotationTime(note.from, timeZone)}–{annotationTime(note.to, timeZone)}
              </li>
            ))}
          </ul>
        </section>
      )}
    </section>
  );
}

export function AdoptionView({
  data,
  zoneName,
}: {
  readonly data: Adoption;
  readonly zoneName: string;
}) {
  return (
    <section aria-label={text('scr13.panel_usage')}>
      <h2>{text('scr13.panel_usage')}</h2>
      <p>{data.usage_notice_es}</p>
      {data.zones.map((zone) => (
        <section key={zone.zone_id}>
          <h3>{zoneName}</h3>
          <p>
            {text('scr13.silent_days')}: {zone.silent_days ?? text('scr13.no_activity')}
          </p>
          <table>
            <caption>{text('scr13.activity_count')}</caption>
            <thead>
              <tr>
                <th scope="col">{text('scr13.day')}</th>
                <th scope="col">{text('scr13.activity_count')}</th>
              </tr>
            </thead>
            <tbody>
              {zone.days.map((day) => (
                <tr key={day.day}>
                  <th scope="row">{day.day}</th>
                  <td>{day.activity_count}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ))}
    </section>
  );
}

export function OverdueView({
  data,
  zoneName,
}: {
  readonly data: Overdue;
  readonly zoneName: string;
}) {
  return (
    <section aria-label={text('scr13.overdue')}>
      <h2>{text('scr13.overdue')}</h2>
      {data.partition_notice !== null && (
        <p role="alert">{text(`scr13.${data.partition_notice}`)}</p>
      )}
      <p>
        {/* El número de la configuración: las filas cuentan desde el último día del plazo, así que
        «más de 30» es lo mismo que destaca el servidor al llegar a 30 desde el fin del plazo. */}
        {text('scr13.highlight_threshold').replace('{days}', String(data.highlight_threshold_days))}
      </p>
      {data.late_reviews > 0 && (
        <p role="note" data-part="late_reviews">
          <strong>
            {text(
              data.late_reviews === 1 ? 'scr13.late_reviews_one' : 'scr13.late_reviews_other',
            ).replace('{count}', String(data.late_reviews))}
          </strong>
        </p>
      )}
      {data.zones.map((zone) => (
        <section key={zone.zone_id} aria-label={`${text('scr13.overdue')}: ${zoneName}`}>
          <h3>{zoneName}</h3>
          <dl>
            <dt>{text('scr13.overdue_count')}</dt>
            <dd>{zone.overdue_count}</dd>
            <dt>{text('scr13.highlighted_count')}</dt>
            <dd>{zone.highlighted_count}</dd>
            {/* Una parte de las vencidas: un control temporal no las quita de aquí (A-143). */}
            <dt>{text('scr13.with_control_count')}</dt>
            <dd data-part="with_control">{zone.with_control_count}</dd>
          </dl>
        </section>
      ))}
      <table>
        <caption>{text('scr13.overdue_days')}</caption>
        <thead>
          <tr>
            <th scope="col">{text('scr13.zone')}</th>
            <th scope="col">{text('scr13.overdue_days')}</th>
            <th scope="col">{text('scr13.highlighted')}</th>
          </tr>
        </thead>
        <tbody>
          {data.items.map((item) => (
            <tr key={item.finding_state_id}>
              <th scope="row">{zoneName}</th>
              <td>{shownOverdueDays(item.overdue_days)}</td>
              <td>{item.highlighted && <strong>{text('scr13.highlighted')}</strong>}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
