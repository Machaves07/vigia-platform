/**
 * Las dudosas que esperan una respuesta, de la más antigua a la más nueva (7E): para pasar de una a
 * otra aunque se abriera sin venir de su lista, o cuando la que se traía se acaba. La hora de una zona
 * unipersonal llega ya en su ventana, y el orden es el del servidor (BR-LAZ-06).
 */
import { readDoubtful } from '@/ports/scr08Findings';
import { policyFor, screenKey, useScreenQuery } from '@/state/query';
import { useUiSession } from '@/state/session';

import { stopOf } from './observationDoor';
import type { Stop } from './observationOrigin';
import { scopeOf } from './sessionScope';

const INBOX = 'GET /loop/findings';

/** `null` mientras no se sepa cuáles hay. */
export function useDoubtful(
  enabled: boolean,
  timeZoneOf: (plantId: string) => string,
): readonly Stop[] | null {
  const { principal } = useUiSession();
  const { data } = useScreenQuery({
    key: screenKey({
      screen: 'scr08',
      operation: INBOX,
      scope: scopeOf(principal),
      concession: principal?.concession_id ?? null,
      params: { doubtful: true },
    }),
    policy: policyFor(INBOX),
    enabled,
    read: ({ signal }) => readDoubtful(signal),
  });
  return (
    data?.items.flatMap((item) => {
      const stop = stopOf(item, timeZoneOf(item.plant_id));
      return stop === null ? [] : [stop];
    }) ?? null
  );
}
