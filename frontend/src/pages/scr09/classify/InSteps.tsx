/**
 * Las direcciones de la pantalla anterior (`/findings/:id`, `/classify`, `/loop` y `/loop/closure`)
 * llevan a quien responde observaciones a sus cuatro pasos (A-141, R-1 y R-4): a esa observación, en
 * el día y la zona en que ocurrió, con «Volver a…» según de dónde se vino. Sustituyen su entrada del
 * historial, así que «atrás» no vuelve a caer en ellas.
 *
 * Los demás roles, y lo que no tiene episodio medido (una detección confirmada en la cola), siguen en
 * la pantalla de siempre. La lectura que hace falta para saberlo es la misma que luego se enseña.
 */
import { useEffect, type ReactNode } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router';

import { asksForWhole, carried, doorTo, opensSteps, stopOf } from '@/pages/shared/observationDoor';
import { ScreenState } from '@/pages/shared/ScreenState';
import { useUiSession } from '@/state/session';

import {
  handOpening,
  OpeningContext,
  plantTimeZone,
  Result,
  useLoopContext,
  useOpening,
} from './common';
import { useFindingDetail } from './findingReads';

export function InSteps({ children }: { readonly children: ReactNode }): ReactNode {
  const { principal } = useUiSession();
  const { finding_state_id: findingId = '' } = useParams();
  const location = useLocation();
  if (!opensSteps(new Set(principal?.effective_permissions ?? [])) || asksForWhole(location.state))
    return children;
  return <Found key={findingId}>{children}</Found>;
}

function Found({ children }: { readonly children: ReactNode }): ReactNode {
  const context = useLoopContext();
  const { findingId, plants, hierarchy } = context;
  const navigate = useNavigate();
  const location = useLocation();
  const opening = useOpening();
  const detail = useFindingDetail(context, opening);
  const { data } = detail;
  const placed = plants.some((plant) => plant.plant_id === data?.plant_id);
  const stop =
    data === undefined || !placed ? null : stopOf(data, plantTimeZone(context, data.plant_id));
  // Sin la zona horaria de la planta no se sabe de qué día es.
  const waiting = data !== undefined && !placed && hierarchy.status === 'pending';
  const { origin, adjust } = carried(location.state);
  const door = stop === null ? null : doorTo(stop, origin, adjust);
  const to = door?.to ?? null;
  useEffect(() => {
    if (to === null) return;
    handOpening(findingId, opening);
    void navigate(to, { replace: true, state: door?.state });
    // Solo cuando se sabe adónde: lo que viaja no cambia mientras tanto.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [to]);
  if (data === undefined)
    return (
      <main>
        <Result query={detail}>{null}</Result>
      </main>
    );
  if (door !== null || waiting)
    return (
      <main>
        <ScreenState state="loading" />
      </main>
    );
  return <OpeningContext value={opening}>{children}</OpeningContext>;
}
