/**
 * Puerto de lo pendiente (A-141): cuántas observaciones esperan algo, de todos los días, y por dónde
 * empezar. Cuenta el servidor, con las mismas filas que enseñan las listas.
 */
import type { components } from '@/client/schema';
import { defineScreenPort } from './base';

export type PendingWork = components['schemas']['PendingWorkOut'];

export const pendingPort = defineScreenPort('SCR-08', {
  pending: {
    kind: 'read',
    status: 'fixed',
    operationId: 'read_pending_loop_pending_get',
    permission: 'findings.read',
  },
});
