/** Cinco campos y fecha civil de revisión; el servidor decide la transición y la política. */
import { DateInput } from '@/components/DateFields/DateFields';
import { useRef, useState } from 'react';
import { ReasonField, reasonIssueKey, submittedText } from '@/components/ReasonField/ReasonField';
import { SignatureBlock, type SignerProfile } from '@/components/SignatureBlock/SignatureBlock';
import { StepWizard } from '@/components/StepWizard/StepWizard';
import { closureClock, closureNotice, type Detail, type LedgerRecord } from '@/ports/scr09Closure';
import { text } from '@/texts';
import { Failure, type ClosureContext } from '../closure/common';
import { reviewInstant, validReviewDate } from '../closure/dates';
import { LONG_TEXT } from '../closure/Evidence';
import { usePlantPolicy } from '../loopReads';
import { declarationIds, useDeclarationWrite, type DeclarationSent } from '../loopWrites';
import { DoubtNotice } from '../../classify/DoubtNotice';

const TEXTS = ['evaluated_alternative', 'rejection_reason', 'compensatory_measure'] as const;
export function Declaration({
  context,
  detail,
  timeZone,
  records,
  onWritten,
}: {
  readonly context: ClosureContext;
  readonly detail: Detail;
  readonly timeZone: string;
  /** El expediente ya leído: las declaraciones que ya tenía. */
  readonly records: readonly LedgerRecord[];
  readonly onWritten: () => void;
}) {
  const [draft, setDraft] = useState({
    evaluated_alternative: '',
    rejection_reason: '',
    compensatory_measure: '',
    responsible_user_id: context.principal?.user_id ?? '',
    decision_date: '',
    review_due_at: '',
  });
  const [signed, setSigned] = useState<SignerProfile | null>(null);
  const [dirty, setDirty] = useState(false);
  const [invalid, setInvalid] = useState(false);
  const [absent, setAbsent] = useState(false);
  const write = useDeclarationWrite(detail, {
    organizationId: context.organizationId,
    userId: context.principal?.user_id ?? '',
  });
  const [doubt, setDoubt] = useState<{
    readonly sent: DeclarationSent;
    readonly checking: boolean;
  }>();
  /** Cómo acaba lo que el asistente está esperando. */
  const waiting = useRef<{ readonly done: () => void; readonly failed: () => void }>(undefined);
  const end: Parameters<typeof write.check>[1] = {
    recorded: () => {
      setDoubt(undefined);
      waiting.current?.done();
    },
    rejected: () => {
      waiting.current?.failed();
    },
    doubted: (sent) => {
      setDoubt({ sent, checking: true });
    },
    unchecked: (sent) => {
      setDoubt({ sent, checking: false });
    },
    absent: () => {
      setDoubt(undefined);
      setAbsent(true);
      waiting.current?.failed();
    },
  };
  const policy = usePlantPolicy(context, detail.plant_id);
  const notice = closureNotice(write.error, { loop_signer_license_missing: 'signature' });
  const change = (field: keyof typeof draft, value: string) => {
    setDraft({ ...draft, [field]: value });
    setSigned(null);
    setDirty(true);
    write.reset();
    setAbsent(false);
  };
  const dateValid = validReviewDate(draft.review_due_at, closureClock(), timeZone);
  const textSteps = TEXTS.map((field) => ({
    id: field,
    title: text(`scr09.unclosable.${field}`),
    complete: reasonIssueKey(draft[field], LONG_TEXT, { loopText: true }) === null,
    content: (
      <ReasonField
        name={field}
        label={text(`scr09.unclosable.${field}`)}
        value={draft[field]}
        limits={LONG_TEXT}
        loopText
        onChange={(value) => {
          change(field, value);
        }}
      />
    ),
  }));
  return (
    <>
      <section aria-label={text('scr09.unclosable.policy')}>
        <h2>{text('scr09.unclosable.policy')}</h2>
        <p>{text('scr09.unclosable.policy_guide')}</p>
        {policy.data !== undefined && (
          <p>
            {policy.data.criteria_summary_es} · {policy.data.version} ·{' '}
            {policy.data.signed_by_display_name}
          </p>
        )}
        <Failure error={policy.error} />
      </section>
      {doubt !== undefined && (
        <DoubtNotice
          {...doubt}
          what="entry"
          onCheck={(sent) => {
            write.check(sent, end);
          }}
        />
      )}
      {absent && (
        <p role="alert" data-part="send_failed">
          {text('scr09.classify.doubt.absent')}
        </p>
      )}
      <Failure error={write.error} written={TEXTS.map((field) => draft[field]).join('\n')} />
      {notice?.field === 'signature' && (
        <p>{text('components_forms.signature.guide_license_missing')}</p>
      )}
      {invalid && <p role="alert">{text('scr09.unclosable.review_range')}</p>}
      <StepWizard
        title={text('scr09.unclosable.title')}
        dirty={dirty}
        steps={[
          ...textSteps.slice(0, 2),
          {
            id: 'responsible',
            title: text('scr09.unclosable.responsible_user_id'),
            complete: draft.responsible_user_id !== '',
            content: (
              <label>
                {text('scr09.unclosable.responsible_user_id')}
                <select
                  name="responsible_user_id"
                  value={draft.responsible_user_id}
                  onChange={(e) => {
                    change('responsible_user_id', e.target.value);
                  }}
                >
                  {context.principal !== null && (
                    <option value={context.principal.user_id}>
                      {context.principal.display_name}
                    </option>
                  )}
                </select>
              </label>
            ),
          },
          {
            id: 'decision',
            title: text('scr09.unclosable.decision_date'),
            complete: /^\d{4}-\d{2}-\d{2}$/.test(draft.decision_date),
            content: (
              <label>
                {text('scr09.unclosable.decision_date')}
                <DateInput
                  name="decision_date"
                  value={draft.decision_date}
                  onChange={(value) => {
                    change('decision_date', value);
                  }}
                />
              </label>
            ),
          },
          ...textSteps.slice(2),
          {
            id: 'review',
            title: text('scr09.unclosable.review_due_at'),
            complete: dateValid && signed !== null,
            content: (
              <>
                <label>
                  {text('scr09.unclosable.review_due_at')}
                  <DateInput
                    name="review_due_at"
                    value={draft.review_due_at}
                    aria-invalid={draft.review_due_at !== '' && !dateValid}
                    aria-describedby="review-range"
                    onChange={(value) => {
                      change('review_due_at', value);
                    }}
                  />
                </label>
                <p id="review-range">{text('scr09.unclosable.review_range')}</p>
                {context.principal !== null && (
                  <SignatureBlock
                    principal={{
                      display_name: context.principal.display_name,
                      professional_license: context.principal.professional_license ?? null,
                    }}
                    textToSign={`${text('scr09.unclosable.sign_text')}\n${TEXTS.map((field) => submittedText(draft[field])).join('\n')}\n${draft.decision_date}\n${draft.review_due_at}`}
                    onSign={setSigned}
                    notice={notice?.field === 'signature' ? notice : undefined}
                  />
                )}
              </>
            ),
          },
        ]}
        summary={
          <dl>
            {Object.entries(draft).map(([field, value]) => (
              <div key={field}>
                <dt>{text(`scr09.unclosable.${field}`)}</dt>
                <dd>{field === 'responsible_user_id' ? context.principal?.display_name : value}</dd>
              </div>
            ))}
          </dl>
        }
        onSubmit={async () => {
          if (
            !validReviewDate(draft.review_due_at, closureClock(), timeZone) ||
            signed === null ||
            TEXTS.some(
              (field) => reasonIssueKey(draft[field], LONG_TEXT, { loopText: true }) !== null,
            )
          ) {
            setInvalid(true);
            throw new Error('Fecha o campos de declaración no válidos.');
          }
          try {
            const body = {
              ...draft,
              evaluated_alternative: submittedText(draft.evaluated_alternative),
              rejection_reason: submittedText(draft.rejection_reason),
              compensatory_measure: submittedText(draft.compensatory_measure),
              review_due_at: reviewInstant(draft.review_due_at, closureClock(), timeZone),
              professional_license: signed.professional_license,
            };
            setAbsent(false);
            await new Promise<void>((done, failed) => {
              waiting.current = {
                done,
                failed: () => {
                  failed(new Error('La declaración no quedó registrada.'));
                },
              };
              write.submit(body, declarationIds(records), end);
            });
            setDirty(false);
            setInvalid(false);
            onWritten();
          } catch (error) {
            setSigned(null);
            throw error;
          }
        }}
      />
    </>
  );
}
