/** RV-16: proyección explícita de los campos disponibles; ningún objeto abierto se expande. */
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { TechnicalDetails } from '@/pages/shared/TechnicalDetails';
import type { MonthlyPackage } from '@/ports/scr12Monthly';
import { text } from '@/texts';
import { label } from '@/texts/labels';

const COUNTS = [
  'received',
  'classified',
  'confirmed',
  'discarded',
  'closed',
  'overdue',
  'reopened',
] as const;

type Summary = MonthlyPackage['findings_summary'];

/**
 * Lo que seguía abierto al cerrar el mes (A-143): los que tienen un control temporal se cuentan dentro,
 * nunca aparte. Un paquete de antes no lo trae, y no es cero: no se dice.
 */
function stillOpen(summary: Summary): readonly (readonly [key: string, value: number])[] {
  const pairs = [
    ['open_at_end', summary.open_at_end],
    ['open_with_interim_control', summary.open_with_interim_control],
    ['overdue_at_end', summary.overdue_at_end],
    ['overdue_with_interim_control', summary.overdue_with_interim_control],
    // Declaraciones de antes: ya no se hacen, y solo se dicen si las hubo.
    ['unclosable', summary.unclosable > 0 ? summary.unclosable : null],
  ] as const;
  return pairs.flatMap(([key, value]) => (value == null ? [] : [[key, value] as const]));
}

export function PackageView({
  data,
  timeZone,
}: {
  readonly data: MonthlyPackage;
  readonly timeZone: string;
}) {
  return (
    <>
      <p>
        {text('scr12.period')}: {data.period}
      </p>
      <p>
        {text('scr12.state')}: {label('monthly_package_state', data.state)}
      </p>
      <p>
        {text('scr12.generated')}:{' '}
        <TimestampWithOffset instant={data.generated_at} timeZone={timeZone} />
      </p>
      <section aria-label={text('scr12.summary')}>
        <h2>{text('scr12.summary')}</h2>
        <dl>
          {[
            ...COUNTS.map((key) => [key, data.findings_summary[key]] as const),
            ...stillOpen(data.findings_summary),
          ].map(([key, value]) => (
            <div key={key} data-count={key}>
              <dt>{text(`scr12.${key}`)}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </section>
      <section aria-label={text('scr12.recurrence')}>
        <h2>{text('scr12.recurrence')}</h2>
        {data.recurrence_summary.length === 0 ? (
          <p>{text('scr12.recurrence_empty')}</p>
        ) : (
          <ul>
            {data.recurrence_summary.map((entry, index) => (
              <li key={index}>
                {label('predicate_family', entry.family)}: {text('scr12.recurrence_count')}{' '}
                {entry.episodes_after_closure}
              </li>
            ))}
          </ul>
        )}
      </section>
      <section aria-label={text('scr12.previous')}>
        <h2>{text('scr12.previous')}</h2>
        {data.commitments_from_previous_period.length === 0 ? (
          <p>{text('scr12.previous_empty')}</p>
        ) : (
          <ul>
            {data.commitments_from_previous_period.map((entry) => (
              <li key={entry.commitment_id}>
                {/* VIG-366: el estado a la vista; el identificador, plegado. */}
                {label('commitment_state', entry.state)}
                <TechnicalDetails
                  items={[{ name: text('common.identifier'), value: entry.commitment_id }]}
                />
              </li>
            ))}
          </ul>
        )}
      </section>
      <section aria-label={text('scr12.exposure')}>
        <h2>{text('scr12.exposure')}</h2>
        <p>{text('scr12.exposure_unavailable')}</p>
      </section>
      <section aria-label={text('scr12.checkpoint')}>
        <h2>{text('scr12.checkpoint')}</h2>
        <p>{text('scr12.checkpoint_unavailable')}</p>
        {data.record_id !== null && (
          <TechnicalDetails items={[{ name: text('scr12.record'), value: data.record_id }]} />
        )}
      </section>
      <p>{text('scr12.sample_metadata_unavailable')}</p>
    </>
  );
}
