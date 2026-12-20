/**
 * En qué está cada zona (A-141, R-13): si está en uso y qué registros tiene. Lo usan «Zonas» y «Para
 * el productivo real» del coordinador, y los selectores para apartar las zonas retiradas.
 *
 * Un solo intento (`retry: false`): los selectores esperan esta lectura, y si falla se ve todo sin
 * más espera (fallo abierto). Las pantallas que la usan ya dicen qué pasa cuando no se sabe.
 */
import type { components } from '@/client/schema';

import { defineScreenPort } from './base';
import { currentTransport } from './base/http';

export type ZoneStanding = components['schemas']['ZoneStandingOut'];

export function zoneStandingClock() {
  return currentTransport().clock;
}

export const zoneStandingPort = defineScreenPort('SCR-03', {
  standing: {
    kind: 'read',
    status: 'fixed',
    operationId: 'zones_standing_zones_standing_get',
    permission: 'catalog.read',
    retry: false,
  },
});
