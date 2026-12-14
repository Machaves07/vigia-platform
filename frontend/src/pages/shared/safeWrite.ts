/**
 * Una escritura que no se puede deshacer (una clasificación, una acción, una evidencia, un cierre):
 * sale una vez, y si no se sabe si quedó registrada, no se afirma que no. Se vuelve a leer lo que el
 * servidor tiene y, hasta saberlo, no sale otra.
 *
 * - Cada paso pone su envío (`write`), dónde mirar después (`read`) y cómo reconocer lo suyo
 *   (`find`). Aquí no hay ninguna palabra ni ninguna regla del servidor.
 * - Los avisos (`WriteEnd`) llegan aunque la pantalla ya no esté: quien los recibe decide si la
 *   persona sigue delante.
 */
import { useRef } from 'react';

import { isPortError } from '@/ports/shared';
import { useScreenMutation, type Invalidation } from '@/state/query';

/** Por qué no se sabe si un envío quedó registrado. */
export type Doubt = 'timeout' | 'network' | 'server';

/**
 * Un fallo tras el que el servidor pudo haberlo registrado: sin respuesta (tiempo agotado, corte), o
 * con un 5xx, que puede poner un intermediario o salir después de escribir. Lo que no llegó a salir
 * (sin conexión desde antes, un cuerpo que no cumple su esquema) y un rechazo 4xx no dejan duda; un
 * 5xx con `detail_code`, tampoco: es el fallo cerrado del lazo, que no escribe nada.
 */
export function doubtOf(error: unknown): Doubt | null {
  if (!isPortError(error)) return 'network';
  const { failure } = error;
  if (failure.kind === 'timeout') return 'timeout';
  if (failure.kind === 'network' || failure.kind === 'aborted') return 'network';
  if (failure.kind !== 'http') return null;
  if (failure.error.status === 408) return 'timeout';
  return failure.error.status >= 500 && failure.error.detail_code === null ? 'server' : null;
}

/** Un envío sin respuesta segura: lo que hace falta para reconocerlo después. */
export interface Sent<Body, Before> {
  readonly body: Body;
  /** Lo que ya había al enviarlo. */
  readonly before: Before;
  readonly why: Doubt;
}

export interface WriteEnd<Body, Before, Done, Now> {
  /** Registrado: con la respuesta, sin esperar a volver a pedir lo que cambió, o al comprobarlo. */
  readonly recorded?: (done: Done) => void;
  /** Registrado y con las lecturas que cambió ya pedidas. */
  readonly settled?: (done: Done) => void;
  /** El servidor lo rechazó, con su `detail_code`, o no llegó a salir (`''`). */
  readonly rejected?: (code: string) => void;
  /** No se sabe si quedó: se está comprobando. */
  readonly doubted?: (sent: Sent<Body, Before>) => void;
  /** Comprobado: no quedó. `now` es lo que el servidor tiene. */
  readonly absent?: (now: Now) => void;
  /** La comprobación tampoco llegó: sigue en duda. */
  readonly unchecked?: (sent: Sent<Body, Before>) => void;
}

export interface SafeWrite<Body, Before, Done, Now> {
  readonly pending: boolean;
  /** El fallo seguro, para anclarlo a su campo; de uno en duda habla la comprobación. */
  readonly error: Error | null;
  readonly reset: () => void;
  /** Envía y dice si salió: con otro en vuelo, o en duda, no hace nada. */
  readonly submit: (body: Body, before: Before, then: WriteEnd<Body, Before, Done, Now>) => boolean;
  /** Comprueba un envío en duda: una lectura, nunca otro envío. */
  readonly check: (sent: Sent<Body, Before>, then: WriteEnd<Body, Before, Done, Now>) => void;
}

interface Sending<Body, Before, Done, Now> {
  readonly body: Body;
  readonly before: Before;
  readonly then: WriteEnd<Body, Before, Done, Now>;
}

export function useSafeWrite<Body, Before, Done, Now>({
  write,
  read,
  find,
  invalidates,
}: {
  readonly write: (body: Body, before: Before) => Promise<Done>;
  readonly read: () => Promise<Now>;
  /** Lo enviado, si está en lo que el servidor tiene ahora. */
  readonly find: (now: Now, sent: Sent<Body, Before>) => Done | null;
  readonly invalidates: Invalidation;
}): SafeWrite<Body, Before, Done, Now> {
  const sending = useRef(false);

  const check = (sent: Sent<Body, Before>, then: WriteEnd<Body, Before, Done, Now>) => {
    sending.current = true;
    then.doubted?.(sent);
    read().then(
      (now) => {
        sending.current = false;
        const done = find(now, sent);
        if (done === null) {
          then.absent?.(now);
          return;
        }
        then.recorded?.(done);
        then.settled?.(done);
      },
      () => {
        then.unchecked?.(sent);
      },
    );
  };

  const mutation = useScreenMutation({
    write: async ({ body, before, then }: Sending<Body, Before, Done, Now>): Promise<Done> => {
      try {
        const done = await write(body, before);
        then.recorded?.(done);
        return done;
      } catch (error) {
        // Aquí y no al final: las lecturas que se vuelven a pedir también pueden tardar o fallar.
        const why = doubtOf(error);
        if (why !== null) check({ body, before, why }, then);
        else {
          sending.current = false;
          then.rejected?.(
            isPortError(error) && error.failure.kind === 'http'
              ? (error.failure.error.detail_code ?? '')
              : '',
          );
        }
        throw error;
      }
    },
    invalidates,
  });

  return {
    pending: mutation.status === 'pending',
    error: mutation.error !== null && doubtOf(mutation.error) === null ? mutation.error : null,
    reset: mutation.reset,
    check,
    submit: (body, before, then) => {
      // El botón tarda un ciclo en deshabilitarse: un doble clic llega antes.
      if (sending.current) return false;
      sending.current = true;
      mutation.run({ body, before, then }).then(
        (done) => {
          sending.current = false;
          then.settled?.(done);
        },
        // El fallo ya se contó al llegar.
        () => undefined,
      );
      return true;
    },
  };
}
