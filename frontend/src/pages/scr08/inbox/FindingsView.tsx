/** RV-11: selección explícita de campos; nunca serializa el objeto recibido. */
import { DueDay } from '@/components/DueDay/DueDay';
import { Link } from 'react-router';
import {
  ObservabilityBadge,
  ObservabilityLegend,
} from '@/components/ObservabilityBadge/ObservabilityBadge';
import { GateStateChip } from '@/components/GateStateChip/GateStateChip';
import { StatusChip } from '@/components/StatusChip/StatusChip';
import { FindingActions } from '@/pages/shared/FindingActions';
import { doorTo, opensSteps, stopOf } from '@/pages/shared/observationDoor';
import type { Origin } from '@/pages/shared/observationOrigin';
import { TrialMark } from '@/pages/shared/Trial';
import {
  gateDisplay,
  showsFindings,
  type InboxPage,
  type Plant,
  type ZoneGate,
} from '@/ports/scr08Findings';
import { text } from '@/texts';
import { ZoneHeader } from '@/components/TimestampWithOffset/TimestampWithOffset';
import { FindingTime, sharedTimeZone } from '../shared';
import { FindingNotices } from './FindingNotices';
import styles from './inbox.module.css';

const COLUMNS = [
  'zone',
  'family',
  'tier',
  'state',
  'age',
  'observability',
  'standard',
  'occurred',
  'due',
] as const;

export const FAMILIES = ['coexistence', 'guard_bypass', 'dwell', 'startup_transition'] as const;
export const TIERS = ['tier_1', 'tier_2'] as const;
/**
 * Etiquetas de estado: los diez de `finding_lifecycle_state`. Cerrado, descartado y riesgo
 * controlado (TASK-619) siguen aquí porque se pintan fuera de la bandeja: el histórico de lo
 * cerrado (TASK-586) los etiqueta con `findingLabel('state', …)`.
 */
const STATES = [
  'received',
  'in_review',
  'discarded',
  'open',
  'action_assigned',
  'overdue',
  'closed',
  'unclosable',
  'suspended_by_reclassification',
  'controlled_risk',
] as const;
/**
 * Opciones del filtro «Estado del lazo» (O-11, TASK-582): la bandeja es una cola de trabajo y el
 * servidor solo admite sus siete estados activos (`INBOX_STATES`, BR-LAZ-02, LC-LAZ-05); otro
 * estado da 400. Es, por igualdad y en orden, la sección `inbox_states` de
 * `backend/openapi/u05-fixtures.json`, y una prueba lo contrasta.
 */
export const INBOX_STATES = [
  'received',
  'in_review',
  'open',
  'action_assigned',
  'overdue',
  'unclosable',
  'suspended_by_reclassification',
] as const satisfies readonly (typeof STATES)[number][];
export function findingLabel(kind: 'family' | 'tier' | 'state', value: string) {
  const allowed: readonly string[] =
    kind === 'family' ? FAMILIES : kind === 'tier' ? TIERS : STATES;
  return text(allowed.includes(value) ? `scr08.inbox.${kind}.${value}` : 'scr08.inbox.unknown');
}

const ZONE_NOTICES = ['coverage_unavailable', 'not_observed', 'no_node_assigned'] as const;
const PARTITION_NOTICES = ['projection_rebuilding', 'projection_diverged'] as const;
const NO_PERMISSIONS: ReadonlySet<string> = new Set();
const SEARCH: Origin = { from: 'search' };

export function FindingsView({
  page,
  plants,
  gates,
  permissions = NO_PERMISSIONS,
  now,
  origin = SEARCH,
}: {
  /** La lista en que están las filas: de ella se abre y a ella se vuelve (A-141). */
  readonly origin?: Origin;
  readonly page: InboxPage;
  readonly plants: readonly Plant[];
  readonly gates: readonly ZoneGate[];
  /** Claves de la sesión: cada fila ofrece el acceso de su estado que la sesión abre (VIG-359). */
  readonly permissions?: ReadonlySet<string>;
  /** Instante de referencia (`Clock`) del chip «vence dentro de»; sin él, el texto del estado. */
  readonly now?: number;
}) {
  const zoneName = (id: string) =>
    plants.flatMap((p) => p.zones).find((z) => z.zone_id === id)?.name ??
    text('scr08.inbox.unknown');
  // La zona horaria va una sola vez, en la cabecera, si todas las filas son de la misma.
  const tableZone = sharedTimeZone(
    page.items.map(
      (finding) => plants.find((p) => p.plant_id === finding.plant_id)?.timezone ?? '',
    ),
  );
  const zone = tableZone === null || tableZone === '' ? 'inline' : 'header';
  return (
    <>
      {/* O-11 (TASK-586): lo cerrado y descartado se ve aparte, en el histórico. */}
      <p>
        <Link to="/findings/closed" data-part="closed_link">
          {text('scr08.history.link')}
        </Link>
        {/* En los cuatro pasos no hay dónde: se llega desde aquí (A-141). */}
        {opensSteps(permissions) && permissions.has('labels.read') && (
          <>
            {' · '}
            <Link to="/findings/labels" data-part="labels_link">
              {text('scr08.detail.labels_link')}
            </Link>
          </>
        )}
      </p>
      {/* S3-09 (VIG-365): los avisos de planta y de zona, con su título y lo que significan. */}
      {page.partitions.length > 0 && (
        <section
          aria-label={text('scr08.inbox.partition_notices')}
          className={styles.notices}
          data-part="partition_notices"
        >
          <h2>{text('scr08.inbox.partition_notices')}</h2>
          <p>{text('scr08.inbox.partition_notices_hint')}</p>
          <ul>
            {page.partitions.map((partition) => (
              <li key={partition.plant_id}>
                {plants.find((p) => p.plant_id === partition.plant_id)?.name ?? partition.plant_id}
                {': '}
                {text(
                  (PARTITION_NOTICES as readonly string[]).includes(partition.notice)
                    ? `scr08.inbox.notice.${partition.notice}`
                    : 'scr08.inbox.unknown',
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      {page.zones.length > 0 && (
        <details className={styles.notices} data-part="zone_notices">
          <summary>
            {text('scr08.inbox.zone_notices')} ({page.zones.length})
          </summary>
          <p>{text('scr08.inbox.zone_notices_hint')}</p>
          <ul>
            {page.zones.map((zone) => (
              <li key={zone.zone_id}>
                {zoneName(zone.zone_id)}
                {': '}
                {text(
                  (ZONE_NOTICES as readonly string[]).includes(zone.notice)
                    ? `scr08.inbox.notice.${zone.notice}`
                    : 'scr08.inbox.unknown',
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      {page.items.length > 0 && (
        <div className={styles.scroll}>
          <table>
            <caption>{text('scr08.inbox.episodes')}</caption>
            <thead>
              <tr>
                {/* VIG-366: sin columnas que la proyección no trae (duración y clips). */}
                {COLUMNS.map((key) => (
                  <th scope="col" key={key}>
                    {text(`scr08.inbox.${key}`)}
                    {(key === 'occurred' || key === 'due') && tableZone !== null && (
                      <ZoneHeader timeZone={tableZone} />
                    )}
                  </th>
                ))}
                <th scope="col" className={styles.sticky}>
                  {text('finding_journey.navigation')}
                </th>
              </tr>
            </thead>
            <tbody>
              {page.items.map((finding) => {
                const plant = plants.find((p) => p.plant_id === finding.plant_id);
                const timeZone = plant?.timezone ?? '';
                const status = gates.find((g) => g.zone_id === finding.zone_id);
                const display =
                  status === undefined
                    ? { state: 'unknown' }
                    : gateDisplay(status.gate, status.regression);
                const revoked = finding.notices.some(
                  (notice) => notice.code === 'agreement_revoked',
                );
                if ((status === undefined || !showsFindings(status.gate)) && !revoked)
                  return (
                    <tr key={finding.finding_state_id}>
                      <td colSpan={COLUMNS.length + 1}>
                        {zoneName(finding.zone_id)}{' '}
                        <GateStateChip gate={display} timeZone={timeZone} />
                      </td>
                    </tr>
                  );
                const stop = opensSteps(permissions) ? stopOf(finding, timeZone) : null;
                return (
                  <tr key={finding.finding_state_id}>
                    <td>
                      <Link
                        {...(stop === null
                          ? { to: `/findings/${finding.finding_state_id}` }
                          : doorTo(stop, origin))}
                      >
                        {zoneName(finding.zone_id)}
                      </Link>
                      <FindingNotices finding={finding} timeZone={timeZone} />
                    </td>
                    <td>{findingLabel('family', finding.family)}</td>
                    <td>{findingLabel('tier', finding.tier)}</td>
                    <td>
                      <StatusChip
                        state={finding.lifecycle_state}
                        overdueDays={finding.overdue_days}
                        dueAt={finding.due_at}
                        {...(now === undefined ? {} : { now })}
                      />
                      {finding.trial && <TrialMark />}
                    </td>
                    <td>
                      {finding.age_days} {text('scr08.inbox.days')}
                    </td>
                    <td>
                      <ObservabilityBadge state={finding.observability_state_at_event} inTable />
                    </td>
                    <td>
                      {text('scr08.inbox.version')} {finding.standard.version}
                    </td>
                    <td>
                      <FindingTime instant={finding.occurred_at} timeZone={timeZone} zone={zone} />
                      {finding.time_aggregated && <p>{text('scr08.inbox.aggregated')}</p>}
                    </td>
                    <td>
                      {finding.due_at === null ? (
                        text('scr08.inbox.no_due')
                      ) : (
                        <DueDay dueAt={finding.due_at} timeZone={timeZone} zone={zone} />
                      )}
                    </td>
                    <td className={styles.sticky}>
                      {!finding.trial && (
                        <FindingActions
                          findingId={finding.finding_state_id}
                          state={finding.lifecycle_state}
                          permissions={permissions}
                          door={stop === null ? null : { stop, origin }}
                        />
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {page.items.some((finding) => finding.observability_state_at_event === 'observable') && (
        <ObservabilityLegend />
      )}
    </>
  );
}
