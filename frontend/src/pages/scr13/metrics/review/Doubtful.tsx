/**
 * Una dudosa en los cuatro pasos (7E, O-99). Lo que la abre es su detalle, no el día medido: no está
 * en él, ni suma en él. Aquí se arma de qué cola viene y cuál sigue: la de «Pendientes» o, sin ella o
 * cuando se acaba, las que el servidor tiene esperando. Ninguna sale de la cola sin una respuesta.
 */
import { useState, type ReactNode } from 'react';

import type { Origin, Stop } from '@/pages/shared/observationOrigin';
import { useDoubtful } from '@/pages/shared/useDoubtful';
import { useWork, type Landed } from '../work';
import Review, { type Place, type ReviewProps } from './Review';

export interface DoubtfulProps extends Pick<
  ReviewProps,
  'id' | 'code' | 'scope' | 'concession' | 'permissions' | 'back' | 'adjusting' | 'onClose'
> {
  readonly place: Place;
  readonly origin: Origin;
  readonly timeZoneOf: (plantId: string) => string;
  /** Abrir otra, con la cola que queda. */
  readonly onFollow: (stop: Stop, origin: Origin) => void;
  /** Su sitio de verdad no es el de la dirección. */
  readonly onMisplaced: (stop: Stop) => void;
  /** Registrado; `more` es falso si la cola se acabó y se vuelve. */
  readonly onLanded: (landed: Landed, more: boolean) => void;
}

export default function Doubtful(props: DoubtfulProps): ReactNode {
  const { id, place, origin, onFollow, onLanded } = props;
  const { said } = useWork();
  const given = origin.queue;
  // Una confirmada que se abre para ponerle la acción sigue con la cola de la que viene.
  const kind = given?.kind ?? 'doubtful';
  const other = kind !== 'doubtful';
  const left = (stops: readonly Stop[]) =>
    stops.filter((stop) => stop.id !== id && !said.has(stop.id));
  const brought = given?.stops ?? [];
  const waiting = useDoubtful(!other && left(brought).length <= 1, props.timeZoneOf);
  // El orden con que se empezó: al responder una, la lista nueva ya no la trae.
  const [kept, setKept] = useState<readonly Stop[] | null>(null);
  if (kept === null && waiting !== null) setKept(waiting);
  const started = brought.length > 0 ? brought : (kept ?? []);
  const stops =
    other || left(started).length > 0
      ? started
      : [
          ...started,
          ...(waiting ?? []).filter((stop) => started.every((each) => each.id !== stop.id)),
        ];
  const unanswered = other ? stops : stops.filter((stop) => !said.has(stop.id));
  // Abierta sin venir de ninguna cola, y ya no espera: no hay ninguna que recorrer.
  const queued = other || said.has(id) || stops.some((stop) => stop.id === id);
  const follow = (next: string, remaining: readonly Stop[]) => {
    const stop = stops.find((each) => each.id === next);
    if (stop !== undefined) onFollow(stop, { ...origin, queue: { kind, stops: remaining } });
  };
  return (
    <Review
      key={id}
      entry={place}
      measured={null}
      id={id}
      scope={props.scope}
      concession={props.concession}
      permissions={props.permissions}
      code={props.code}
      back={props.back}
      queue={
        queued
          ? {
              kind,
              ids: unanswered.map((stop) => stop.id),
              all: stops.map((stop) => stop.id),
            }
          : null
      }
      adjusting={props.adjusting}
      onMove={(next) => {
        follow(next, unanswered);
      }}
      onClose={props.onClose}
      onMisplaced={props.onMisplaced}
      onLanded={(landed, next) => {
        onLanded(landed, next !== null);
        // La registrada ya no espera nada: sale de la cola.
        if (next != null)
          follow(
            next,
            unanswered.filter((stop) => stop.id !== id),
          );
      }}
      onStale={() => undefined}
    />
  );
}
