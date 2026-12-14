/**
 * Lo que se acaba de registrar en la observación de un aviso, al volver a la lista y una sola vez
 * (A-141), como en «Pendientes». Llega aparte: solo lo necesita quien responde observaciones.
 */
import type { ReactNode } from 'react';
import { useNavigate } from 'react-router';

import { Notices } from '@/pages/scr13/metrics/Notices';
import { useToldOnce } from '@/pages/scr13/metrics/useToldOnce';
import { useWork, type Unsaved } from '@/pages/scr13/metrics/work';
import { observationPath, type NoticePlace, type Origin } from '@/pages/shared/observationOrigin';

import { useNotificationsContext } from '../shared';

/** Lo que se dejó a medias se dice en «Pendientes» y en el día, no entre los avisos. */
const NONE: ReadonlyMap<string, Unsaved> = new Map();

export default function JustRegistered({
  notice,
  timeZone,
}: {
  /** El aviso del que se vuelve. */
  readonly notice: NoticePlace | null;
  readonly timeZone: string;
}): ReactNode {
  const work = useWork();
  const navigate = useNavigate();
  const { scope, concession } = useNotificationsContext();
  useToldOnce(work.tell);
  const origin: Origin = { from: 'notices', ...(notice === null ? {} : { notice }) };
  return (
    <Notices
      work={{ ...work, unsaved: NONE }}
      current={null}
      pathBack={observationPath}
      replace={false}
      elsewhere={() => true}
      timeZoneOf={() => timeZone}
      scope={scope}
      concession={concession}
      others={() => null}
      onOpen={(last) => {
        void navigate(observationPath(last), {
          state: { origin, adjust: last.kind === 'answer' },
        });
      }}
    />
  );
}
