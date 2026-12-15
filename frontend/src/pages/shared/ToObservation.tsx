/**
 * «Volver a la observación» desde las páginas que son solo suyas (su hoja de vida, la causa raíz, lo
 * que no se puede cerrar todavía, la reapertura): a sus cuatro pasos, tal como estaba (A-141). Nada si
 * la sesión no la abre ahí.
 */
import type { ReactNode } from 'react';
import { Link, useLocation, useNavigate } from 'react-router';

import { text } from '@/texts';

import { useWhole } from './useWhole';
import { observationPath, readObservation, readOrigin } from './observationOrigin';

export function ToObservation({
  findingId,
  steps,
}: {
  readonly findingId: string;
  /** La sesión abre las observaciones en sus pasos. */
  readonly steps: boolean;
}): ReactNode {
  const location = useLocation();
  const navigate = useNavigate();
  const observation = readObservation(location.state);
  const origin = { origin: readOrigin(location.state) };
  const whole = useWhole();
  if (observation !== null)
    return (
      <Link
        to={observationPath(observation)}
        state={origin}
        data-part="to_observation"
        onClick={(event) => {
          // Se llegó desde ella: volver atrás no deja dos veces la misma en el historial.
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          void navigate(-1);
        }}
      >
        ‹ {text('scr09.one_screen.to_observation')}
      </Link>
    );
  if (!steps) return null;
  return (
    <Link
      to={`/findings/${encodeURIComponent(findingId)}`}
      state={{ ...origin, ...whole }}
      data-part="to_steps"
    >
      {text('scr09.one_screen.open')}
    </Link>
  );
}
