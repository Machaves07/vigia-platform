/**
 * En qué grupo de «Pendientes» va cada observación (A-141): los mismos que cuenta el servidor en
 * `GET /loop/pending`, cada estado activo en uno solo. «En curso» se reparte por lo que falta para
 * cerrarla.
 */
import type { Landed } from '@/pages/scr13/metrics/work';
import type { PendingGroup } from '@/pages/shared/pendingWork';
import type { Finding } from '@/ports/scr08Findings';

export const TABS = [
  'overdue',
  'to_review',
  'doubtful',
  'without_action',
  'in_progress',
] as const satisfies readonly PendingGroup[];

/** Solo se enseñan si hay alguna. */
const RARE: ReadonlySet<PendingGroup> = new Set(['overdue', 'doubtful']);

const GROUPS: Readonly<Record<string, PendingGroup>> = {
  received: 'to_review',
  in_review: 'doubtful',
  open: 'without_action',
  action_assigned: 'in_progress',
  unclosable: 'in_progress',
  suspended_by_reclassification: 'in_progress',
  overdue: 'overdue',
};

/** Su grupo; ninguno si ya no espera nada. */
export const groupOf = (finding: Finding): PendingGroup | null =>
  GROUPS[finding.lifecycle_state] ?? null;

export const MISSING = ['signature', 'evidence', 'paused', 'unclosable'] as const;
export type Missing = (typeof MISSING)[number];

/** Lo que le falta a una que está en curso. */
export function missingOf(finding: Finding): Missing {
  if (finding.lifecycle_state === 'suspended_by_reclassification') return 'paused';
  if (finding.lifecycle_state === 'unclosable') return 'unclosable';
  return finding.action?.has_evidence === true ? 'signature' : 'evidence';
}

/** Las pestañas que se ven, con cuántas tiene cada una. */
export function tabsOf(
  findings: readonly Finding[],
): readonly { readonly id: PendingGroup; readonly count: number }[] {
  return TABS.map((id) => ({
    id,
    count: findings.filter((finding) => groupOf(finding) === id).length,
  })).filter(({ id, count }) => count > 0 || !RARE.has(id));
}

/**
 * La lista con lo que se acaba de registrar, mientras llega la nueva: la recién respondida no sigue
 * un instante «por revisar».
 */
export function withLanded(
  findings: readonly Finding[],
  landed: Landed | null,
): readonly Finding[] {
  if (landed === null) return findings;
  return findings.map((finding) =>
    finding.finding_state_id !== landed.id
      ? finding
      : {
          ...finding,
          lifecycle_state: landed.lifecycle as Finding['lifecycle_state'],
          action:
            landed.kind === 'evidence' && finding.action !== null
              ? { ...finding.action, has_evidence: true }
              : finding.action,
        },
  );
}
