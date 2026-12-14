/** La dirección del inicio que había (VIG-365): el de cada sesión lo decide el enrutador (A-141). */
import type { ReactNode } from 'react';
import { Navigate } from 'react-router';

export default function Page(): ReactNode {
  return <Navigate to="/" replace />;
}
