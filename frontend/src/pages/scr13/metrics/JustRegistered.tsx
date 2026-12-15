/**
 * Lo que se acaba de registrar en una observación, al volver a la lista de la que se abrió y una sola
 * vez (A-141), como en «Pendientes»: lo dicen los avisos y la búsqueda. Llega aparte: solo lo necesita
 * quien responde observaciones.
 */
import type { ReactNode } from 'react';
import { useNavigate } from 'react-router';

import { observationPath, type Origin } from '@/pages/shared/observationOrigin';

import { Notices } from './Notices';
import { useToldOnce } from './useToldOnce';
import { useWork, type Unsaved } from './work';

/** Lo que se dejó a medias se dice en «Pendientes» y en el día, no aquí. */
const NONE: ReadonlyMap<string, Unsaved> = new Map();

export default function JustRegistered({
  origin,
  timeZoneOf,
  scope,
  concession,
}: {
  /** Esta lista, para volver a ella desde «Corregir». */
  readonly origin: Origin;
  readonly timeZoneOf: (zoneId: string) => string;
  readonly scope: string;
  readonly concession: string | null;
}): ReactNode {
  const work = useWork();
  const navigate = useNavigate();
  useToldOnce(work.tell);
  return (
    <Notices
      work={{ ...work, unsaved: NONE }}
      current={null}
      pathBack={observationPath}
      replace={false}
      elsewhere={() => true}
      timeZoneOf={timeZoneOf}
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
