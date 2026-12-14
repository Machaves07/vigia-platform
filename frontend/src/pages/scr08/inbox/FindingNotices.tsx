/** Los avisos que el servidor pone a un hallazgo de la bandeja: cada uno con su texto (BR-GOB-53). */
import { GateStateChip } from '@/components/GateStateChip/GateStateChip';
import type { Finding } from '@/ports/scr08Findings';
import { text } from '@/texts';

import { FindingTime } from '../shared';

const FINDING_NOTICES = [
  'agreement_revoked',
  'walk_test_regression_pending',
  'evidence_flagged',
  'missing_segments_declared',
] as const;

export function FindingNotices({
  finding,
  timeZone,
}: {
  readonly finding: Finding;
  readonly timeZone: string;
}) {
  return (
    <>
      {finding.notices.map((notice, index) =>
        notice.code === 'agreement_revoked' ? (
          <GateStateChip
            key={index}
            gate={{ state: 'agreement_revoked', agreement_revoked_at: notice.since }}
            timeZone={timeZone}
          />
        ) : (
          <p key={index}>
            {text(
              (FINDING_NOTICES as readonly string[]).includes(notice.code)
                ? notice.code === 'walk_test_regression_pending' && notice.since === null
                  ? 'scr08.inbox.notice.walk_test_regression_undated'
                  : `scr08.inbox.notice.${notice.code}`
                : 'scr08.inbox.unknown',
            )}
            {notice.since !== null && (
              <>
                {' '}
                <FindingTime instant={notice.since} timeZone={timeZone} />
              </>
            )}
          </p>
        ),
      )}
    </>
  );
}
