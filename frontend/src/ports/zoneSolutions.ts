/** Las soluciones en curso de una zona (A-143): qué protege hoy, quién responde y cuándo vence. */
import type { components } from '@/client/schema';

import { defineScreenPort } from './base';

export type ZoneSolutions = components['schemas']['ZoneSolutionsOut'];
export type Solution = ZoneSolutions['items'][number];

export const zoneSolutionsPort = defineScreenPort('SCR-08', {
  solutions: {
    kind: 'read',
    status: 'fixed',
    operationId: 'read_solutions_loop_zones__zone_id__solutions_get',
    permission: 'findings.read',
  },
});
