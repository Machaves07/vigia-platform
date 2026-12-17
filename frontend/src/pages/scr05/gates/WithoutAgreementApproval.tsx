/**
 * Aprobar el uso de una zona sin acuerdo firmado (A-144): es otra operación que aprobar un acuerdo, con
 * motivo obligatorio y confirmación en un segundo paso. El montaje y el acta de comisionamiento los
 * exige el servidor. «Sin acuerdo firmado» sigue a la vista hasta que se firme uno.
 */
import { useId, useState } from 'react';
import { ReasonField, reasonIssueKey, submittedText } from '@/components/ReasonField/ReasonField';
import { gatesNotice, gatesPort, REVOCATION_REASON_LIMITS } from '@/ports/scr05Gates';
import { useScreenMutation } from '@/state/query';
import { useFormDraft } from '@/state/session';
import { text } from '@/texts';
import { WriteFailure } from '../shared';
import styles from '../scr05.module.css';

export function WithoutAgreementApproval({
  zoneId,
  inUse,
}: {
  readonly zoneId: string;
  /** Ya está aprobada y no consta por quién: aprobarla aquí lo deja registrado. */
  readonly inUse: boolean;
}) {
  const id = useId();
  // Borrador en memoria (NFR-APP-38): si la sesión vence a la mitad, el motivo vuelve al entrar.
  const [draft, dispatch] = useFormDraft('SCR-05', 'without_agreement');
  const reason = typeof draft.values.reason_es === 'string' ? draft.values.reason_es : '';
  const [showErrors, setShowErrors] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const mutation = useScreenMutation({
    write: (reason_es: string) =>
      gatesPort.approveWithoutAgreement.write({ path: { zone_id: zoneId }, body: { reason_es } }),
    invalidates: { screen: 'scr05', resources: ['gates', 'agreements', 'transparency'] },
  });
  // Solo el rechazo del texto se ancla al motivo; lo que falta en la zona va al formulario.
  const failure = gatesNotice(mutation.error, 'reason_es');
  const reasonNotice =
    failure?.error.detail_code === 'catalog_free_text_rejected' ? failure : undefined;
  return (
    <section
      className={styles.panel}
      aria-labelledby={`${id}-title`}
      data-part="without_agreement_approval"
    >
      <h3 id={`${id}-title`}>
        {text(inUse ? 'scr05.without.title_in_use' : 'scr05.without.title')}
      </h3>
      <p>{text(inUse ? 'scr05.without.intro_in_use' : 'scr05.without.intro')}</p>
      <form
        noValidate
        className={styles.section}
        onSubmit={(event) => {
          event.preventDefault();
          setShowErrors(true);
          if (reasonIssueKey(reason, REVOCATION_REASON_LIMITS) !== null) return;
          mutation.reset();
          setConfirming(true);
        }}
      >
        <ReasonField
          label={text(inUse ? 'scr05.without.reason_in_use' : 'scr05.without.reason')}
          value={reason}
          onChange={(value) => {
            dispatch({ type: 'set_value', field: 'reason_es', value });
            setConfirming(false);
          }}
          limits={REVOCATION_REASON_LIMITS}
          name="reason_es"
          showErrors={showErrors}
          notice={reasonNotice}
        />
        {confirming ? null : (
          <div className={styles.actions}>
            <button type="submit" className={styles.button}>
              {text('scr05.without.request')}
            </button>
          </div>
        )}
      </form>
      {confirming ? (
        <div
          className={styles.panel}
          role="group"
          aria-labelledby={`${id}-confirm`}
          data-part="without_agreement_confirm"
        >
          <h4 id={`${id}-confirm`}>
            {text(inUse ? 'scr05.without.confirm_title_in_use' : 'scr05.without.confirm_title')}
          </h4>
          <p>{text(inUse ? 'scr05.without.confirm_text_in_use' : 'scr05.without.confirm_text')}</p>
          <div className={styles.actions}>
            <button
              type="button"
              className={styles.button}
              disabled={mutation.status === 'pending'}
              onClick={() => {
                mutation.run(submittedText(reason)).catch(() => {
                  setConfirming(false);
                });
              }}
            >
              {text('scr05.without.confirm')}
            </button>
            <button
              type="button"
              className={styles.button}
              disabled={mutation.status === 'pending'}
              onClick={() => {
                setConfirming(false);
              }}
            >
              {text('scr05.revocation.cancel')}
            </button>
          </div>
        </div>
      ) : null}
      {reasonNotice === undefined ? (
        <WriteFailure error={mutation.error} field="without_agreement" />
      ) : null}
    </section>
  );
}
