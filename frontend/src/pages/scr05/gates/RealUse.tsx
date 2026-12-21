/**
 * «Para el productivo real» (A-141, R-13; A-144): qué pasos tiene la zona, quién los hace y para qué.
 * Es la vista del coordinador SST. Cada paso se da por hecho solo si existe su registro
 * (`GET /zones/standing`): una compuerta aprobada no lo prueba, y por eso un ensayo dice que lo es.
 *
 * Tres son obligatorios y son los que cuenta la frase de arriba. El acuerdo de uso se recomienda: no
 * cuenta, y si no está se dice. Firmarlo, cuando la sesión es una de las firmas, sigue aquí.
 */
import { useState, type ReactNode } from 'react';
import { Link } from 'react-router';

import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';
import coordinator from '@/pages/shared/coordinator.module.css';
import { ScreenState } from '@/pages/shared/ScreenState';
import { Title } from '@/pages/shared/Title';
import { useZoneStanding } from '@/pages/shared/useZoneStanding';
import styles from '@/pages/shared/zone.module.css';
import {
  dayOf,
  isTrial,
  mandatoryOf,
  stepsOf,
  type Step,
  type ZoneStanding,
} from '@/pages/shared/zoneStanding';
import { conjunction, counted, fill } from '@/pages/scr13/metrics/format';
import { gatesPort, type Confirmation, type Transparency } from '@/ports/scr05Gates';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { text } from '@/texts';
import { labelInline } from '@/texts/labels';

import { findZone, GatesResult, useGatesContext } from '../shared';
import { AgreementView, GateStatePanel } from '../views';
import { ConfirmReceipt, ConfirmSignature } from './ConfirmSignature';

const TRANSPARENCY = 'GET /zones/{zone_id}/transparency';
const SIGNATORIES = 'GET /plants/{plant_id}/signatory-policy';
const GATES = 'GET /zones/{zone_id}/gates';

/** Cómo funciona hoy. Solo dice que funciona si está en uso: aprobada y con datos de su equipo. */
function standingText(zone: ZoneStanding, day: (instant: string) => string, now: number): string {
  const { not_in_use: reason, usage_decided_at: decided, last_heartbeat_at: heard } = zone;
  if (reason === 'usage_not_approved')
    return zone.usage_status === 'revoked' && decided !== null
      ? fill('scr05_real.revoked', { day: day(decided) })
      : text('scr05_real.pending');
  if (reason === 'mounting_not_approved') return text('scr05_real.mounting');
  if (reason !== null)
    return fill(`scr05_real.${reason}`, { day: heard === null ? '' : day(heard) });
  // «En uso desde»: el día desde el que cuenta, si lo tiene; si no, el de la aprobación (A-152).
  const since = zone.counts_from ?? null;
  return fill(`scr05_real.${isTrial(zone) ? 'trial' : 'real'}`, {
    day:
      since !== null
        ? dayOf(`${since}T12:00:00Z`, 'UTC', now)
        : decided === null
          ? text('common.unknown')
          : day(decided),
  });
}

/** Lo que se dice arriba: cómo funciona hoy y cuántos obligatorios faltan. */
function headline(zone: ZoneStanding, day: (instant: string) => string, now: number) {
  const { total, missing, toCheck } = mandatoryOf(zone);
  const said = standingText(zone, day, now);
  const rest =
    missing > 0
      ? toCheck > 0
        ? fill('scr05_real.missing_and_check', { missing, check: toCheck })
        : counted('scr05_real.missing', missing)
      : fill(toCheck > 0 ? 'scr05_real.complete_to_check' : 'scr05_real.complete', { total });
  return { said, rest: isTrial(zone) ? `${rest} ${text('scr05_real.trial_rest')}` : rest };
}

const TONE = {
  done: 'ok',
  missing: 'warn',
  repeat: 'warn',
  recommended: 'plain',
  to_check: 'warn',
} as const;

/** Lo que dice el acta, tal como se firmó: su texto y qué encuadra cada cámara. */
function ScopeText({
  scope,
  failed,
}: {
  readonly scope: Transparency['declared_scope'] | undefined;
  readonly failed: boolean;
}): ReactNode {
  if (scope === undefined)
    return failed ? <p data-part="scope_unread">{text('scr05_real.step.scope.unread')}</p> : null;
  const framings = scope.cameras
    .map(({ framing_description_es: said }) => said)
    .filter((said): said is string => typeof said === 'string' && said !== '');
  return (
    <div data-part="scope_text">
      <p>{text('scr05_real.step.scope.says')}</p>
      <blockquote className={styles.aside}>
        {scope.scope_text_es ?? text('scr05_real.step.scope.no_text')}
      </blockquote>
      {framings.length > 0 && (
        <ul className={styles.plain}>
          {framings.map((said, index) => (
            <li key={index}>
              {fill('scr05_real.step.scope.camera', { number: index + 1, framing: said })}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function StepRow({
  step,
  number,
  children,
}: {
  readonly step: Step;
  readonly number: number;
  readonly children?: ReactNode;
}): ReactNode {
  return (
    <li className={styles.step} data-part="step" data-step={step.id} data-state={step.state}>
      <span className={styles.mark} aria-hidden="true">
        {step.state === 'done' ? '✓' : number}
      </span>
      <div>
        <h3>{text(`scr05_real.step.${step.id}`)}</h3>
        <p>{text(`scr05_real.step.${step.id}.why`)}</p>
        {children}
      </div>
      <span className={styles.tag} data-tone={TONE[step.state]}>
        {text(`scr05_real.tag.${step.state}`)}
      </span>
    </li>
  );
}

/** Las fechas y los nombres técnicos de siempre; se piden al desplegarlos. */
function Technical({
  zoneId,
  zone,
  timeZone,
}: {
  readonly zoneId: string;
  readonly zone: ZoneStanding;
  readonly timeZone: string;
}): ReactNode {
  const context = useGatesContext();
  const gates = useScreenQuery({
    key: screenKey({
      screen: 'scr05',
      operation: GATES,
      scope: `${context.scope}:${zoneId}`,
      concession: context.concession,
      params: { zone_id: zoneId },
    }),
    policy: policyFor(GATES),
    read: ({ signal }) => gatesPort.gates.read({ path: { zone_id: zoneId } }, signal),
  });
  const facts = [
    ['heartbeat', zone.last_heartbeat_at],
    ['test', zone.site_test_closed_at],
  ] as const;
  return (
    <>
      <GatesResult query={gates} empty={null}>
        {gates.data === undefined ? null : (
          <GateStatePanel gates={gates.data} timeZone={timeZone} />
        )}
      </GatesResult>
      <dl className={styles.facts}>
        {facts.map(([name, instant]) => (
          <div key={name}>
            <dt>{text(`scr05_real.${name}_at`)}</dt>
            <dd>
              {instant === null ? (
                text(`scr05_real.${name}_never`)
              ) : (
                <TimestampWithOffset instant={instant} timeZone={timeZone} />
              )}
            </dd>
          </div>
        ))}
      </dl>
    </>
  );
}

export function RealUse({ zoneId }: { readonly zoneId: string }): ReactNode {
  const context = useGatesContext();
  const { plant, zone: place } = findZone(context, zoneId);
  const plantId = plant?.plant_id;
  const timeZone = plant?.timezone ?? 'UTC';
  const [receipt, setReceipt] = useState<Confirmation | null>(null);
  const [opened, setOpened] = useState(false);
  const standings = useZoneStanding();
  const zone = standings.data?.zones.find((each) => each.zone_id === zoneId);
  const transparency = useScreenQuery({
    key: screenKey({
      screen: 'scr05',
      operation: TRANSPARENCY,
      scope: `${context.scope}:${zoneId}`,
      concession: context.concession,
      params: { zone_id: zoneId },
    }),
    policy: policyFor(TRANSPARENCY),
    enabled: context.can('transparency.read'),
    read: ({ signal }) => gatesPort.transparency.read({ path: { zone_id: zoneId } }, signal),
  });
  const signatories = useScreenQuery({
    key: screenKey({
      screen: 'scr05',
      operation: SIGNATORIES,
      scope: `${context.scope}:${plantId ?? ''}`,
      concession: context.concession,
      params: { plant_id: plantId ?? '' },
    }),
    policy: policyFor(SIGNATORIES),
    enabled: context.can('catalog.read') && plantId !== undefined,
    read: ({ signal }) =>
      gatesPort.signatoryPolicy.read({ path: { plant_id: plantId ?? '' } }, signal),
  });
  const day = (instant: string) => dayOf(instant, timeZone, standings.now);
  const pending = context.can('agreements.sign')
    ? (transparency.data?.pending_confirmation_for_me ?? null)
    : null;
  const agreement = transparency.data?.current_agreement ?? null;
  const reason = transparency.data?.gates.usage.without_agreement_reason_es ?? null;
  const roles = signatories.data?.required_roles ?? [];

  const detail = ({ id, state }: Step, found: ZoneStanding): ReactNode => {
    if (id === 'camera' && !found.reporting && found.last_heartbeat_at !== null)
      return (
        <p data-part="silent">
          {fill('scr05_real.step.camera.silent', { day: day(found.last_heartbeat_at) })}
        </p>
      );
    if (id === 'scope' && found.scope_record)
      return (
        <>
          <p data-part="scope_registered">
            <b>
              {found.mounting_decided_at === null
                ? text('scr05_real.step.scope.registered_undated')
                : fill('scr05_real.step.scope.registered', {
                    day: day(found.mounting_decided_at),
                  })}{' '}
              {text(
                found.in_use && !isTrial(found)
                  ? 'scr05_real.step.scope.check_in_use'
                  : 'scr05_real.step.scope.check',
              )}
            </b>
          </p>
          <ScopeText
            scope={transparency.data?.declared_scope}
            failed={transparency.error !== null || !context.can('transparency.read')}
          />
        </>
      );
    if (id === 'test' && found.site_test_closed_at !== null)
      return (
        <p>
          {fill(`scr05_real.step.test.${state === 'repeat' ? 'repeat' : 'done'}`, {
            day: day(found.site_test_closed_at),
          })}
        </p>
      );
    if (id !== 'agreement') return null;
    return (
      <>
        <p data-part="signers">
          {roles.length === 0
            ? text('scr05_real.step.agreement.roles_default')
            : fill('scr05_real.step.agreement.roles', {
                roles: conjunction(roles.map((role) => labelInline('role', role))),
              })}
        </p>
        <p data-part="agreement">
          <b>
            {found.agreement_approved_at === null
              ? text('scr05_real.step.agreement.none')
              : fill('scr05_real.step.agreement.done', { day: day(found.agreement_approved_at) })}
          </b>
          {pending !== null && ` ${text('scr05_real.step.agreement.signing')}`}
        </p>
        {found.usage_basis === 'unrecorded' && (
          <p data-part="approved_unrecorded">{text('scr05_real.step.agreement.unrecorded')}</p>
        )}
        {found.agreement_approved_at === null && found.usage_basis === 'without_agreement' && (
          <p data-part="approved_without">
            {text('scr05_real.step.agreement.without')}
            {reason !== null && ` «${reason}»`}
          </p>
        )}
      </>
    );
  };
  const body = (found: ZoneStanding) => {
    const { said, rest } = headline(found, day, standings.now);
    const steps = stepsOf(found).map((step, index) => ({ step, number: index + 1 }));
    const list = (own: typeof steps) => (
      <ol className={styles.steps}>
        {own.map(({ step, number }) => (
          <StepRow key={step.id} step={step} number={number}>
            {detail(step, found)}
          </StepRow>
        ))}
      </ol>
    );
    return (
      <>
        <section className={styles.card} data-part="real_headline" aria-label={said}>
          <p className={styles.big}>{said}</p>
          <p>{rest}</p>
        </section>
        <section className={styles.card} aria-labelledby="real-mandatory">
          <h2 id="real-mandatory">{text('scr05_real.mandatory')}</h2>
          {list(steps.filter(({ step }) => step.id !== 'agreement'))}
        </section>
        <section className={styles.card} aria-labelledby="real-optional">
          <h2 id="real-optional">{text('scr05_real.optional')}</h2>
          {list(steps.filter(({ step }) => step.id === 'agreement'))}
        </section>
        {pending !== null && transparency.data !== undefined && (
          <ConfirmSignature
            key={`confirm:${pending}`}
            agreementId={pending}
            transparency={transparency.data}
            onConfirmed={setReceipt}
          />
        )}
        {receipt !== null && <ConfirmReceipt receipt={receipt} timeZone={timeZone} />}
        <details
          className={styles.fold}
          data-part="technical"
          onToggle={(event) => {
            if (event.currentTarget.open) setOpened(true);
          }}
        >
          <summary>{text('scr05_real.technical')}</summary>
          {opened && (
            <>
              <Technical zoneId={zoneId} zone={found} timeZone={timeZone} />
              {agreement !== null && (
                <AgreementView
                  agreement={agreement}
                  timeZone={timeZone}
                  caption={text('scr05.agreement.current_signatories')}
                />
              )}
            </>
          )}
        </details>
      </>
    );
  };
  return (
    <main className={coordinator.page}>
      <header>
        <Link to={`/zones?z=${zoneId}`} className={styles.back}>
          ‹ {text('scr05_real.back')}
        </Link>
        <Title>{text('scr05_real.title')}</Title>
        {place !== undefined && <p className={coordinator.lead}>{place.name}</p>}
      </header>
      {standings.error !== null ? (
        <ScreenState
          state="error"
          onRetry={() => {
            void standings.refresh();
          }}
        />
      ) : standings.data === undefined ? (
        <ScreenState state="loading" />
      ) : zone === undefined ? (
        <ScreenState state="not_available_in_scope" />
      ) : (
        body(zone)
      )}
    </main>
  );
}
