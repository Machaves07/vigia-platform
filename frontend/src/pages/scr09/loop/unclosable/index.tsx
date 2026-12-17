/**
 * La revisión de una declaración «sin alternativa segura» de antes (T11 y T12), con todo el historial
 * a la vista. Ya no se declaran nuevas (A-143): la acción sigue abierta y lleva un control temporal.
 * Una dirección guardada de algo que no está así lleva a la observación.
 */
import { Navigate } from 'react-router';

import { label } from '@/texts/labels';
import { ClosureScreen } from '../closure/common';
import { Review } from './Review';

export default function Page() {
  return (
    <ClosureScreen title={label('finding_lifecycle_state', 'unclosable')}>
      {({ context, detail, records, timeZone, onWritten }) =>
        detail.lifecycle_state === 'unclosable' ? (
          <Review
            context={context}
            plantId={detail.plant_id}
            timeZone={timeZone}
            records={records}
            onWritten={onWritten}
          />
        ) : (
          <Navigate replace to={`/findings/${detail.finding_state_id}`} />
        )
      }
    </ClosureScreen>
  );
}
