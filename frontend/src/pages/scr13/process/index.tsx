/**
 * La dirección de la pantalla que había (TASK-625): el minuto a minuto y los indicadores están ahora
 * en Métricas, en el Día de una zona y en Mes (A-139). Un marcador antiguo sigue llevando a ellos.
 */
import type { ReactNode } from 'react';
import { Navigate } from 'react-router';

export default function Page(): ReactNode {
  return <Navigate to="/metrics" replace />;
}
