/** La secuencia de fotos de siempre, con la foto primero: 16:9 a todo el ancho y ampliable (A-141). */
import type { ReactNode } from 'react';

import { FindingPhoto } from '@/components/EpisodePhotoPanel/FindingPhoto';
import { classifyClock, type FindingDetail } from '@/pages/scr09/classify/findingReads';

export function Photos({
  detail,
  timeZone,
  permissions,
}: {
  readonly detail: FindingDetail;
  readonly timeZone: string;
  readonly permissions: readonly string[];
}): ReactNode {
  const last = Number.POSITIVE_INFINITY;
  const ordered = [...detail.records].sort(
    (a, b) => (a.segment_index ?? last) - (b.segment_index ?? last) || 0,
  );
  const episode = ordered.map((record) => ({
    recordId: record.record_id,
    segment: record.segment_index === null ? null : record.segment_index + 1,
    photos: record.photos,
  }));
  return (
    <FindingPhoto
      findingStateId={detail.finding_state_id}
      recordId={episode[0]?.recordId ?? ''}
      photos={episode[0]?.photos ?? []}
      episode={episode}
      segment={episode[0]?.segment ?? null}
      canView={permissions.includes('evidence.read')}
      request="on_mount"
      facts="folded"
      layout="stage"
      timeZone={timeZone}
      aggregated={detail.time_aggregated}
      clock={classifyClock()}
      headingLevel={3}
    />
  );
}
