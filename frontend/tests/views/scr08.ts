/** RV-11 recorre los componentes de producción, incluidos los chips de zona no productiva. */
import { createElement } from 'react';
import { MemoryRouter } from 'react-router';
import { FindingsView } from '@/pages/scr08/inbox/FindingsView';
import type { InboxPage, ZoneGate } from '@/ports/scr08Findings';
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
} satisfies Record<string, ViewRegistration>;
