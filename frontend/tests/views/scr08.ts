/** RV-11 recorre los componentes de producción, incluidos los chips de zona no productiva. */
import { createElement } from 'react';
import { MemoryRouter } from 'react-router';
import { FindingsView } from '@/pages/scr08/inbox/FindingsView';
import { SolutionItem } from '@/pages/scr08/solutions/SolutionItem';
import type { InboxPage, ZoneGate } from '@/ports/scr08Findings';
import type { Solution } from '@/ports/zoneSolutions';
import { readView } from '../generators';
import type { ViewRegistration } from './types';

export default {
  inbox: {
    screen: 'SCR-08',
    view: 'RV-11',
    data: readView('InboxPageOut'),
    render: (data) => {
      const page = data as unknown as InboxPage;
      return createElement(
        MemoryRouter,
        null,
        createElement(FindingsView, {
          page,
          plants: [],
          // Con las claves del coordinador, cada fila pinta también el acceso de su estado.
          permissions: new Set(['findings.read', 'findings.classify', 'actions.manage']),
          gates: page.items.map((item): ZoneGate => ({
            zone_id: item.zone_id,
            regression: 'current',
            gate: {
              zone_id: item.zone_id,
              plant_id: item.plant_id,
              resulting_mode: 'productive',
              issued_at: null,
              mounting: { status: 'approved', decided_at: null, decided_by: null, record_id: null },
              usage: {
                status: 'approved',
                decided_at: null,
                decided_by: null,
                agreement_id: null,
                basis: 'unrecorded',
                without_agreement_reason_es: null,
              },
            },
          })),
        }),
      );
    },
    allowedFields: [
      'items',
      'zones',
      'partitions',
      'next_cursor',
      'finding_state_id',
      'plant_id',
      'zone_id',
      'family',
      'tier',
      'standard',
      'version',
      'lifecycle_state',
      'age_days',
      'observability_state_at_event',
      'occurred_at',
      'due_at',
      // El chip de estado dice el tiempo (VIG-365): «Vencida hace N días», del servidor.
      'overdue_days',
      'time_aggregated',
      'notices',
      'code',
      'since',
      'notice',
    ],
  },
  // A-143: el responsable es un usuario de la plataforma, nunca una persona observada.
  solution: {
    screen: 'SCR-08',
    view: 'RV-11',
    data: readView('SolutionOut'),
    render: (data) =>
      createElement(
        MemoryRouter,
        null,
        createElement(SolutionItem, {
          // El esquema lo da como texto libre; el servidor siempre manda un instante.
          item: { ...(data as unknown as Solution), occurred_at: '2026-03-09T15:00:00.000Z' },
          zoneId: '0190a1b2-0000-7000-8000-000000000001',
          timeZone: 'America/Bogota',
          today: '2026-03-10',
          canAct: true,
        }),
      ),
    allowedFields: [
      // En el enlace a la observación.
      'finding_state_id',
      'time_aggregated',
      'summary',
      'assignee_display_name',
      'due_day',
      'overdue',
      'control',
      'protection',
      'protection_detail',
      'missing',
      'missing_detail',
      'verified_day',
      'review_day',
      'review_late',
      'replaced_action_control',
    ],
  },
} satisfies Record<string, ViewRegistration>;
