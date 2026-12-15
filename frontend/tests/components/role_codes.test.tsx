/**
 * Ningún código de rol crudo llega a la pantalla (recorrido del dueño, 14-12): el nombre de una
 * persona que lo traiga dentro («Persona de prueba (plant_manager)», de un sembrado) se lee con el
 * nombre del rol en español, en el paso 3, en el lazo, en la ficha de vida y en el selector.
 */
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it } from 'vitest';
import platform from '../../../backend/resources/labels.platform.es.json';
import { TimelineView } from '@/pages/scr08/timeline/TimelineView';
import { Owed } from '@/pages/scr13/metrics/review/Read';
import { assigneeLine, assigneeName } from '@/pages/shared/actionState';
import { createPortConnection, createTransport, installTransport } from '@/ports/base';
import type { FindingTimeline, TimelineMilestone } from '@/ports/scr08Timeline';
import { systemClock } from '@/state/clock';
import { text } from '@/texts';
import { label, personName } from '@/texts/labels';
import { FakeClock } from '../support/fakeClock';

const ROLES = Object.keys(platform.role);
const RAW = new RegExp(`\\b(${ROLES.join('|')})\\b`);
const seeded = (role: string) => `Persona de prueba (${role})`;
const shown = (role: string) => `Persona de prueba (${label('role', role)})`;

afterEach(() => {
  cleanup();
});

describe('los códigos de rol no se muestran crudos', () => {
  it('cada código dentro de un nombre se lee con el nombre del rol del catálogo', () => {
    expect(ROLES.length).toBeGreaterThan(5);
    for (const role of ROLES) {
      expect(personName(seeded(role))).toBe(shown(role));
      expect(personName(seeded(role))).not.toMatch(RAW);
    }
    expect(personName(seeded('plant_manager'))).toBe('Persona de prueba (Gerente de planta)');
    // Un nombre sin códigos no cambia, tampoco con palabras parecidas.
    for (const name of ['Ana Pérez', 'Gerencia de planta', 'Mando de línea Sur', 'copasstería'])
      expect(personName(name)).toBe(name);
    expect(assigneeName(seeded('line_manager'))).toBe(shown('line_manager'));
    expect(assigneeLine(seeded('coordinator_sst'))).toBe(
      `${text('finding_journey.assignee')}: ${shown('coordinator_sst')}`,
    );
  });

  it('el paso 3 dice quién responde con el nombre del rol', () => {
    const clock = new FakeClock(Date.parse('2026-12-14T15:00:00.000Z'));
    installTransport(
      createTransport({
        clock,
        connection: createPortConnection(clock),
        origin: 'http://localhost',
      }),
    );
    for (const role of ROLES) {
      render(
        <Owed
          action={
            {
              assignee_display_name: seeded(role),
              due_at: '2026-12-20T05:00:00.000Z',
            } as never
          }
          state="action_assigned"
          overdueDays={0}
          timeZone="America/Bogota"
        />,
      );
      const owed = screen.getByText((_, node) => node?.getAttribute('data-part') === 'owed_by');
      expect(owed.textContent).toContain(shown(role));
      expect(document.body.textContent).not.toMatch(RAW);
      cleanup();
    }
  });

  it('la ficha de vida: ni el responsable de la acción ni quien hizo el paso salen con su código', () => {
    const details = {
      outcome: null,
      reason_category: null,
      reason_text: null,
      action_type: 'engineering',
      description: 'Descripción sintética de la acción.',
      expected_outcome: null,
      assignee_display_name: seeded('plant_manager'),
      due_at: '2026-12-20T05:00:00.000Z',
      performed_at: null,
      performed_by_role: null,
      verification_note: null,
      days_overdue: null,
      escalation_level: null,
      professional_license: null,
      root_cause_category: null,
      root_cause_statement: null,
      conclusion: null,
      from_state: null,
      compensatory_measure: null,
      review_due_at: null,
      review_note: null,
    } satisfies TimelineMilestone['details'];
    const milestone: TimelineMilestone = {
      kind: 'action_assigned',
      record_type: 'action_assigned',
      record_id: '0190a1b2-7777-7000-8000-000000000001',
      chain_sequence: 1,
      at: '2026-12-14T15:00:00.000Z',
      elapsed_ms_since_previous: null,
      actor: { role_in_use: 'coordinator_sst', display_name: seeded('coordinator_sst') },
      details,
      deadline: null,
      photos: [],
      process: [],
      attachments: [],
    };
    const timeline: FindingTimeline = {
      finding_state_id: '0190a1b2-2222-7000-8000-000000000001',
      subject_kind: 'finding',
      plant_id: '0190a1b2-0000-7000-8000-000000000001',
      zone_id: '0190a1b2-1111-7000-8000-000000000001',
      family: 'coexistence',
      lifecycle_state: 'action_assigned',
      occurred_at: '2026-12-14T14:00:00.000Z',
      time_aggregated: false,
      aggregation_window_minutes: null,
      truncated: false,
      summary: {
        received_at: '2026-12-14T14:00:00.000Z',
        closed_at: null,
        business_days_to_close: null,
        every_day_counted: false,
        classification_met: null,
        action_met: null,
      },
      milestones: [milestone],
    };
    render(
      <MemoryRouter>
        <TimelineView
          timeline={timeline}
          timeZone="America/Bogota"
          canViewPhoto={false}
          canReadAttachments={false}
          clock={systemClock}
        />
      </MemoryRouter>,
    );
    expect(document.body.textContent).toContain(shown('plant_manager'));
    expect(document.body.textContent).toContain(shown('coordinator_sst'));
    expect(document.body.textContent).not.toMatch(RAW);
  });
});
