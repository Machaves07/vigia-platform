/**
 * SCR-08, ficha de vida del hallazgo (TASK-585; O-11 y O-12; BR-APP-54, 77; UI-19 y UI-25).
 *
 * Con MSW y un hallazgo **sintético** que recorre todo el ciclo (recibido, clasificación, acción,
 * dos evidencias, vencimiento, cierre firmado, causa raíz y reapertura con su acción nueva). Las
 * aserciones comparan claves del catálogo, etiquetas de las unidades dueñas, `data-part` y textos
 * exactos; nunca subcadenas de texto con datos (VIG-194).
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { axe } from 'vitest-axe';
import Timeline from '@/pages/scr08/timeline';
import { createPortConnection, createTransport, installTransport } from '@/ports/base';
import type { FindingTimeline, TimelineMilestone } from '@/ports/scr08Timeline';
import { createScreenQueryCache, ScreenQueryProvider } from '@/state/query';
import { createSessionStore, SessionProvider } from '@/state/session';
import { loadObservationWords, sayObservation, text } from '@/texts';
import { formatDuration } from '@/texts/duration';
import { label, labelInline } from '@/texts/labels';
import { exampleFor } from '../../msw/handlers';
import { server } from '../../msw/server';
import { FakeClock } from '../../support/fakeClock';
import { processSummary, requestsSeen, SUMMARY_LINE } from '../../support/processContext';
import { settle } from '../../support/queryCache';
import { meResponse } from '../../support/session';
import { apiError, fixture as detailFixture, ZONE, ZONE_NAME } from './detail_support';

const WAIT = { timeout: 10_000 };
const PLANT = '0190a1b2-0000-7000-8000-000000000001';
const FINDING = '0190a1b2-2222-7000-8000-000000000585';
const START = Date.parse('2026-03-02T15:07:00.000Z');
const MINUTE = 60_000;

type Details = TimelineMilestone['details'];

const NO_DETAILS: Details = {
  outcome: null,
  reason_category: null,
  reason_text: null,
  action_type: null,
  description: null,
  expected_outcome: null,
  assignee_display_name: null,
  due_at: null,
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
};

const ACTOR = { role_in_use: 'coordinator_sst', display_name: 'Coordinación SST sintética' };

function iso(offsetMinutes: number): string {
  return new Date(START + offsetMinutes * MINUTE).toISOString();
}

function milestone(
  index: number,
  kind: TimelineMilestone['kind'],
  offsetMinutes: number,
  previousMinutes: number | null,
  changes: Partial<TimelineMilestone> = {},
  details: Partial<Details> = {},
): TimelineMilestone {
  return {
    kind,
    record_type: kind === 'other' ? 'export_produced' : kind,
    record_id: `0190a1b2-7777-7000-8000-${String(index).padStart(12, '0')}`,
    chain_sequence: 100 + index,
    at: iso(offsetMinutes),
    elapsed_ms_since_previous:
      previousMinutes === null ? null : (offsetMinutes - previousMinutes) * MINUTE,
    actor: null,
    details: { ...NO_DETAILS, ...details },
    deadline: null,
    photos: [],
    process: [],
    attachments: [],
    ...changes,
  };
}

/** El ciclo completo, con una reapertura y un vencimiento (datos sintéticos). */
function cycle(): TimelineMilestone[] {
  const at = [0, 37, 71, 1500, 1650, 3200, 4400, 4520, 5900, 5901];
  return [
    milestone(1, 'finding_received', at[0] ?? 0, null, {}, {}),
    milestone(
      2,
      'classification',
      at[1] ?? 0,
      at[0] ?? 0,
      { actor: ACTOR, deadline: { due_at: iso(4000), met: true } },
      {
        outcome: 'confirmed',
        reason_category: 'guard_bypassed',
        reason_text: 'Motivo sintético de la clasificación de la zona.',
      },
    ),
    milestone(
      3,
      'action_assigned',
      at[2] ?? 0,
      at[1] ?? 0,
      { actor: ACTOR, deadline: { due_at: iso(3000), met: false } },
      {
        action_type: 'engineering',
        description: 'Descripción sintética de la acción sobre la guarda.',
        assignee_display_name: 'Mantenimiento sintético',
        due_at: iso(3000),
      },
    ),
    milestone(
      4,
      'action_evidence_added',
      at[3] ?? 0,
      at[2] ?? 0,
      { actor: ACTOR },
      {
        description: 'Evidencia sintética de lo ejecutado en la guarda.',
        performed_at: iso(1400),
        performed_by_role: 'Técnico de mantenimiento',
      },
    ),
    milestone(
      5,
      'action_evidence_added',
      at[4] ?? 0,
      at[3] ?? 0,
      { actor: ACTOR },
      { description: 'Segunda evidencia sintética de la guarda.' },
    ),
    milestone(
      6,
      'action_overdue',
      at[5] ?? 0,
      at[4] ?? 0,
      {},
      { due_at: iso(3000), days_overdue: 1, escalation_level: 'coordinator' },
    ),
    milestone(
      7,
      'closure',
      at[6] ?? 0,
      at[5] ?? 0,
      { actor: ACTOR },
      {
        action_type: 'engineering',
        description: 'Cierre sintético verificado en el acceso.',
        professional_license: 'LIC-SINTETICA-01',
      },
    ),
    milestone(
      8,
      'root_cause_analysis',
      at[7] ?? 0,
      at[6] ?? 0,
      { actor: ACTOR },
      {
        root_cause_category: 'engineering',
        root_cause_statement: 'Enunciado sintético de la causa raíz.',
        conclusion: 'Conclusión sintética del análisis.',
      },
    ),
    milestone(
      9,
      'reopening',
      at[8] ?? 0,
      at[7] ?? 0,
      { actor: ACTOR },
      { from_state: 'closed', reason_text: 'Motivo sintético de la reapertura de la zona.' },
    ),
    milestone(
      10,
      'action_assigned',
      at[9] ?? 0,
      at[8] ?? 0,
      { actor: ACTOR, deadline: { due_at: iso(9000), met: null } },
      { action_type: 'process', description: 'Acción sintética nueva tras la reapertura.' },
    ),
  ];
}

const EMPTY_INBOX = {
  ...(exampleFor('list_findings_loop_findings_get') as object),
  items: [],
  next_cursor: null,
};
const EMPTY_CLOSED = {
  ...(exampleFor('list_closed_findings_loop_closed_findings_get') as object),
  items: [],
  partitions: [],
  next_cursor: null,
};

function timeline(changes: Partial<FindingTimeline> = {}): FindingTimeline {
  return {
    finding_state_id: FINDING,
    subject_kind: 'finding',
    plant_id: PLANT,
    zone_id: ZONE,
    family: 'coexistence',
    lifecycle_state: 'action_assigned',
    occurred_at: '2026-01-01T12:00:00.000Z',
    time_aggregated: false,
    aggregation_window_minutes: null,
    truncated: false,
    trial: false,
    summary: {
      received_at: iso(0),
      closed_at: null,
      business_days_to_close: null,
      every_day_counted: false,
      classification_met: true,
      action_met: null,
    },
    milestones: cycle(),
    ...changes,
  };
}

const disposers: (() => void)[] = [];
afterEach(() => {
  cleanup();
  for (const dispose of disposers.splice(0)) dispose();
  installTransport(null);
});

async function fixture(permissions: readonly string[] = ['findings.read']) {
  const path = `/findings/${FINDING}/timeline`;
  const clock = new FakeClock(START + 10_000 * MINUTE);
  const connection = createPortConnection(clock);
  const cache = createScreenQueryCache({
    clock,
    gates: {
      isVisible: () => document.visibilityState === 'visible',
      canReadPlatform: () => connection.canRead('platform'),
      isActive: () => true,
    },
  });
  const me = meResponse({
    idleExpiresAt: clock.now() + 1_800_000,
    absoluteExpiresAt: clock.now() + 8 * 3_600_000,
    permissions: [...permissions],
  });
  const session = createSessionStore({
    clock,
    port: { me: { read: () => Promise.resolve(me) }, logout: { write: () => Promise.resolve() } },
    cache,
    clearPreferences: () => undefined,
    currentRoute: () => path,
    navigate: () => undefined,
    storages: [],
  });
  await session.load();
  installTransport(createTransport({ clock, connection, origin: 'http://localhost' }));
  const calls = { timeline: 0, lists: 0 };
  // La hoja de vida lee la exposición y lo posterior a la firma de las listas, sin auditoría
  // (BR-LAZ-09): por defecto, vacías.
  const responses: {
    timeline: () => Response;
    inbox: (url: URL) => Response;
    closed: (url: URL) => Response;
  } = {
    timeline: () => HttpResponse.json(timeline()),
    inbox: () => HttpResponse.json({ ...EMPTY_INBOX }),
    closed: () => HttpResponse.json({ ...EMPTY_CLOSED }),
  };
  server.use(
    http.get('http://localhost/hierarchy', () =>
      HttpResponse.json({
        organization: me.organization,
        plants: [
          {
            plant_id: PLANT,
            code: 'PLANTA-SINT',
            name: 'Planta sintética',
            timezone: 'America/Bogota',
            country: 'CO',
            status: 'active',
            data_region: 'co',
            zones: [
              { zone_id: ZONE, plant_id: PLANT, code: 'Z-1', name: ZONE_NAME, node_id: null },
            ],
          },
        ],
        nodes: [],
      }),
    ),
    http.get('http://localhost/loop/findings/:id/timeline', () => {
      calls.timeline++;
      return responses.timeline();
    }),
    http.get('http://localhost/loop/findings', ({ request }) => {
      calls.lists++;
      return responses.inbox(new URL(request.url));
    }),
    http.get('http://localhost/loop/closed-findings', ({ request }) => {
      calls.lists++;
      return responses.closed(new URL(request.url));
    }),
  );
  disposers.push(() => {
    session.dispose();
    cache.dispose();
  });
  function Wrapper({ children }: { readonly children: ReactNode }) {
    return (
      <SessionProvider store={session}>
        <ScreenQueryProvider cache={cache}>
          <MemoryRouter initialEntries={[path]}>{children}</MemoryRouter>
        </ScreenQueryProvider>
      </SessionProvider>
    );
  }
  const view = () =>
    render(
      <Routes>
        <Route path="/findings/:finding_state_id/timeline" element={<Timeline />} />
        <Route path="/findings/:finding_state_id" element={<p>detalle</p>} />
      </Routes>,
      { wrapper: Wrapper },
    );
  return { clock, cache, calls, responses, view };
}

async function opened(env: Awaited<ReturnType<typeof fixture>>) {
  const view = env.view();
  await screen.findByRole('region', { name: text('scr08.timeline.milestones') }, WAIT);
  await waitFor(() => {
    expect(env.cache.client.isFetching()).toBe(0);
  }, WAIT);
  return view;
}

function items(): HTMLElement[] {
  return [...document.querySelectorAll<HTMLElement>('[data-part="milestone"]')];
}

function part(element: Element, name: string): Element | null {
  return element.querySelector(`[data-part="${name}"]`);
}

describe('SCR-08 ficha de vida del hallazgo (TASK-585)', { timeout: 60_000 }, () => {
  it('se pide una vez por apertura y nunca por refresco en 5 minutos simulados', async () => {
    const env = await fixture();
    await opened(env);
    expect(env.calls.timeline).toBe(1);
    for (let minute = 0; minute < 5; minute += 1) {
      await act(async () => {
        env.clock.advance(MINUTE);
        await settle();
      });
    }
    expect(env.calls.timeline).toBe(1);
  });

  it('un hito por registro, en el orden del servidor, con icono, título por clave y sello', async () => {
    const env = await fixture();
    await opened(env);
    const expected = cycle();
    const shown = items();
    expect(shown.map((li) => li.getAttribute('data-kind'))).toEqual(expected.map((m) => m.kind));
    expect(shown.map((li) => part(li, 'milestone_title')?.textContent)).toEqual(
      expected.map((m) => label('milestone_kind', m.kind)),
    );
    // El sello de cada hito, en «Para auditoría», en el mismo orden y con su paso (A-141, R-6).
    const seals = [...document.querySelectorAll('[data-part="audit"] [data-part="seal"]')];
    expect(
      seals.map((row) => [
        row.querySelector('th')?.textContent,
        part(row, 'record_id')?.textContent,
      ]),
    ).toEqual(expected.map((m) => [label('milestone_kind', m.kind), m.record_id]));
    expect(shown.every((li) => part(li, 'record_id') === null)).toBe(true);
    expect(shown.every((li) => part(li, 'icon')?.getAttribute('aria-hidden') === 'true')).toBe(
      true,
    );
    // «+2 h 10 min desde el paso anterior», con la duración del servidor; el primero no lo lleva.
    expect(shown.map((li) => part(li, 'elapsed')?.textContent ?? null)).toEqual(
      expected.map((m) =>
        m.elapsed_ms_since_previous === null
          ? null
          : ` · +${formatDuration(m.elapsed_ms_since_previous) ?? ''} ${text('scr08.timeline.elapsed')}`,
      ),
    );
    // La hora en la zona de la planta (UI-25): el instante del servidor, sin recalcular.
    expect(
      shown.map((li) => part(li, 'at')?.querySelector('time')?.getAttribute('dateTime')),
    ).toEqual(expected.map((m) => m.at));
  });

  it('m_motivo_de_dudosa: la respuesta de una dudosa se lee entera, sea falsa alarma o autorizada', async () => {
    const answers = [
      [
        'other_false_positive',
        'reason_category_false_positive',
        text('scr13_doubt.unseen_sentence'),
      ],
      [
        'cleaning_or_setup',
        'reason_category_authorized',
        'Estaban limpiando, con la zona bloqueada.',
      ],
    ] as const;
    const env = await fixture();
    env.responses.timeline = () =>
      HttpResponse.json(
        timeline({
          milestones: answers.map(([reason_category, , reason_text], index) =>
            milestone(
              index + 1,
              'review_resolution',
              index,
              null,
              { actor: ACTOR },
              { outcome: 'review_discarded', reason_category, reason_text },
            ),
          ),
        }),
      );
    await opened(env);
    expect(items()).toHaveLength(2);
    for (const [index, [category, list, sentence]] of answers.entries())
      expect(items()[index]?.textContent).toContain(`${label(list, category)} · ${sentence}`);
  });

  it('el plazo se dice con texto (a tiempo, fuera de plazo, en curso), no solo con color', async () => {
    const env = await fixture();
    await opened(env);
    const deadlines = items()
      .map((li) => part(li, 'deadline'))
      .filter((node): node is Element => node !== null);
    expect(deadlines.map((node) => node.getAttribute('data-state'))).toEqual([
      'met',
      'late',
      'pending',
    ]);
    expect(deadlines.map((node) => part(node, 'deadline_state')?.textContent)).toEqual([
      text('scr08.timeline.deadline_met'),
      text('scr08.timeline.deadline_late'),
      text('scr08.timeline.deadline_pending'),
    ]);
  });

  it('quién: el usuario de la plataforma y su rol etiquetado, solo donde el registro lo trae', async () => {
    const env = await fixture();
    await opened(env);
    const expected = cycle();
    const shown = items();
    expect(shown.map((li) => part(li, 'actor') !== null)).toEqual(
      expected.map((m) => m.actor !== null),
    );
    const roles = shown
      .map((li) => part(li, 'actor_role'))
      .filter((node): node is Element => node !== null);
    expect(new Set(roles.map((node) => node.textContent))).toEqual(
      new Set([labelInline('role', 'coordinator_sst')]),
    );
    // El responsable de la acción es la instantánea al asignar, en su campo.
    const action = shown[2];
    expect(action && part(action, 'detail_assignee')?.querySelector('dd')?.textContent).toBe(
      'Mantenimiento sintético',
    );
    expect(action && part(action, 'detail_action_type')?.querySelector('dd')?.textContent).toBe(
      label('action_type', 'engineering'),
    );
  });

  it('TASK-623: «Riesgo controlado» con su chip, nunca «Descartado», y el paso del sistema con el tratamiento', async () => {
    const env = await fixture();
    env.responses.timeline = () =>
      HttpResponse.json(
        timeline({
          lifecycle_state: 'controlled_risk',
          summary: {
            received_at: iso(0),
            closed_at: null,
            business_days_to_close: null,
            every_day_counted: false,
            classification_met: null,
            action_met: null,
          },
          milestones: [
            milestone(1, 'finding_received', 0, null),
            milestone(
              2,
              'controlled_risk_classification',
              0,
              0,
              {},
              {
                outcome: 'controlled_risk',
                reason_category: 'standard_treatment',
                treatment: 'controlled_risk',
                treatment_version: 4,
              },
            ),
          ],
        }),
      );
    const { container } = await opened(env);
    const chip = document.querySelector('[data-part="status_chip"]');
    expect(chip?.getAttribute('data-state')).toBe('controlled_risk');
    expect(chip?.textContent).toBe(text('status_chip.controlled_risk'));
    expect(chip?.textContent).not.toBe(text('status_chip.discarded'));
    const step = items()[1];
    if (step === undefined) throw new Error('falta el paso del sistema');
    expect(part(step, 'milestone_title')?.textContent).toBe(
      label('milestone_kind', 'controlled_risk_classification'),
    );
    expect(part(step, 'actor')?.getAttribute('data-actor')).toBe('system');
    expect(part(step, 'actor_name')?.textContent).toBe(text('scr08.timeline.system_actor'));
    expect(part(step, 'actor_role')).toBeNull();
    expect(part(step, 'detail_outcome')?.querySelector('dd')?.textContent).toBe(
      label('classification_outcome', 'controlled_risk'),
    );
    expect(part(step, 'detail_reason')?.querySelector('dd')?.textContent).toBe(
      label('reason_category_controlled_risk', 'standard_treatment'),
    );
    expect(part(step, 'detail_treatment')?.querySelector('dd')?.textContent).toBe(
      label('standard_treatment', 'controlled_risk'),
    );
    expect(part(step, 'detail_treatment_version')?.querySelector('dd')?.textContent).toBe('4');
    // Ningún otro hito sin autor se atribuye al sistema.
    const received = items()[0];
    if (received === undefined) throw new Error('falta la recepción');
    expect(part(received, 'actor')).toBeNull();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('resumen de un hallazgo cerrado: «Recibido → cerrado en N días hábiles · a tiempo · fuera de plazo»', async () => {
    const env = await fixture();
    env.responses.timeline = () =>
      HttpResponse.json(
        timeline({
          lifecycle_state: 'closed',
          milestones: cycle().slice(0, 8),
          summary: {
            received_at: iso(0),
            closed_at: iso(4400),
            business_days_to_close: 3,
            every_day_counted: false,
            classification_met: true,
            action_met: false,
          },
        }),
      );
    await opened(env);
    const summary = screen.getByRole('region', { name: text('scr08.timeline.summary') });
    expect(part(summary, 'summary_closed')?.textContent).toBe(
      `${text('scr08.timeline.summary_closed')} 3 ${text('scr08.timeline.business_days')}`,
    );
    expect(part(summary, 'summary_classification')?.textContent).toBe(
      text('scr08.timeline.classification_met'),
    );
    expect(part(summary, 'summary_action')?.textContent).toBe(text('scr08.timeline.action_late'));
    expect(part(summary, 'summary_action')?.getAttribute('data-state')).toBe('late');
  });

  it('m_cerrada_en_dias: si se contaron todos los días, la hoja dice «días»', async () => {
    const env = await fixture();
    env.responses.timeline = () =>
      HttpResponse.json(
        timeline({
          lifecycle_state: 'closed',
          milestones: cycle().slice(0, 8),
          summary: {
            received_at: iso(0),
            closed_at: iso(4400),
            business_days_to_close: 1,
            every_day_counted: true,
            classification_met: true,
            action_met: true,
          },
        }),
      );
    await opened(env);
    const summary = screen.getByRole('region', { name: text('scr08.timeline.summary') });
    expect(part(summary, 'summary_closed')?.textContent).toBe(
      `${text('scr08.timeline.summary_closed')} 1 ${text('scr08.timeline.calendar_day')}`,
    );
  });

  it('resumen de un hallazgo abierto: «sigue abierto» y sin plazo de acción desconocido', async () => {
    const env = await fixture();
    await opened(env);
    const summary = screen.getByRole('region', { name: text('scr08.timeline.summary') });
    expect(part(summary, 'summary_open')?.textContent).toBe(text('scr08.timeline.summary_open'));
    expect(part(summary, 'summary_closed')).toBeNull();
    expect(part(summary, 'summary_action')).toBeNull();
  });

  it('zona unipersonal: la nota de horas redondeadas con su ventana; truncado: lo dice', async () => {
    const env = await fixture();
    env.responses.timeline = () =>
      HttpResponse.json(
        timeline({ time_aggregated: true, aggregation_window_minutes: 60, truncated: true }),
      );
    await opened(env);
    expect(document.querySelector('[data-part="aggregated"]')?.textContent).toBe(
      `${text('scr08.timeline.aggregated')} 60 ${text('scr08.timeline.aggregated_minutes')}`,
    );
    expect(document.querySelector('[data-part="truncated"]')?.textContent).toBe(
      text('scr08.timeline.truncated'),
    );
  });

  it('copia los sellos del expediente, cada uno con su paso', async () => {
    const writeText = vi.fn(() => Promise.resolve());
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    disposers.push(() => Reflect.deleteProperty(navigator, 'clipboard'));
    const env = await fixture();
    await opened(env);
    const audit = document.querySelector('[data-part="audit"]');
    if (audit === null) throw new Error('sin «Para auditoría»');
    const button = part(audit, 'copy_seals');
    if (!(button instanceof HTMLElement)) throw new Error('sin botón de copiar');
    fireEvent.click(button);
    await waitFor(() => {
      expect(part(audit, 'copied')?.textContent).toBe(text('scr08.timeline.copied'));
    }, WAIT);
    expect(writeText).toHaveBeenCalledWith(
      cycle()
        .map((m) => `${label('milestone_kind', m.kind)}: ${m.record_id}`)
        .join('\n'),
    );
  });

  it('fuera de alcance o inexistente: la pantalla uniforme (BR-APP-77)', async () => {
    const env = await fixture();
    env.responses.timeline = () => apiError('not_found', 404);
    env.view();
    await screen.findByText(text('errors.not_available_in_scope'), {}, WAIT);
    expect(items()).toEqual([]);
  });

  it('sin compuerta legible: la sección degradada del detalle con reintentar', async () => {
    const env = await fixture();
    env.responses.timeline = () =>
      apiError('temporarily_unavailable', 503, 'loop_gate_state_unavailable');
    env.view();
    const alert = await screen.findByRole('alert', {}, WAIT);
    expect(alert.getAttribute('data-part')).toBe('gate_state_unavailable');
    expect(within(alert).getByText(text('scr08.detail.gate_unavailable'))).toBeDefined();
    expect(items()).toEqual([]);
  });

  it('un fallo transitorio va por UI-19 y «Repetir» vuelve a pedir la ficha', async () => {
    const env = await fixture();
    env.responses.timeline = () => apiError('internal_error', 500);
    env.view();
    const notice = await waitFor(() => {
      const found = document.querySelector('[data-kind][data-code]');
      if (found === null) throw new Error('sin aviso');
      return found;
    }, WAIT);
    expect(notice.getAttribute('data-code')).toBe('internal_error');
    const before = env.calls.timeline;
    env.responses.timeline = () => HttpResponse.json(timeline());
    const retry = notice.querySelector('[data-part="retry"]');
    if (!(retry instanceof HTMLElement)) throw new Error('sin «Repetir»');
    fireEvent.click(retry);
    await screen.findByRole('region', { name: text('scr08.timeline.milestones') }, WAIT);
    expect(env.calls.timeline).toBeGreaterThan(before);
    expect(items()).toHaveLength(cycle().length);
  });

  it('axe sin violaciones en la ficha completa', async () => {
    const env = await fixture();
    const view = await opened(env);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('desde el detalle se llega con el enlace «Ver la ficha de vida»', async () => {
    const env = await detailFixture();
    env.view();
    const link = await waitFor(() => {
      const found = document.querySelector('[data-part="timeline_link"]');
      if (found === null) throw new Error('sin enlace');
      return found;
    }, WAIT);
    expect(link.textContent).toBe(text('scr08.timeline.link'));
    expect(link.getAttribute('href')).toBe(
      '/findings/0190a1b2-2222-7000-8000-000000000001/timeline',
    );
  });
});

describe(
  'SCR-08 ficha de vida: valores de proceso en la detección (TASK-596)',
  { timeout: 60_000 },
  () => {
    function withSummary(): FindingTimeline {
      const [received, ...rest] = cycle();
      if (received === undefined) throw new Error('Sin hito de detección.');
      return timeline({ milestones: [{ ...received, process: processSummary() }, ...rest] });
    }

    it('una línea de resumen en el hito de detección, sin horas; los demás hitos sin ella', async () => {
      const env = await fixture();
      env.responses.timeline = () => HttpResponse.json(withSummary());
      const view = await opened(env);
      const found = items();
      expect(found.map((item) => part(item, 'process_summary')?.textContent ?? null)).toEqual([
        SUMMARY_LINE,
        ...found.slice(1).map(() => null),
      ]);
      expect(part(found[0] ?? view.container, 'process_summary')?.querySelector('time')).toBeNull();
      expect(await axe(view.container)).toHaveNoViolations();
    });

    it('sin lectura nueva: con el resumen, las mismas peticiones que sin él', async () => {
      const before = requestsSeen();
      const plain = await opened(await fixture());
      const baseline = before.sorted();
      plain.unmount();
      const after = requestsSeen();
      const env = await fixture();
      env.responses.timeline = () => HttpResponse.json(withSummary());
      await opened(env);
      expect(document.querySelector('[data-part="process_summary"]')).not.toBeNull();
      expect(after.sorted()).toEqual(baseline);
      // Y lo de siempre, nombrado: una lectura que se hiciera con o sin bloque también caería aquí.
      // La exposición, de la lista sin auditoría de consulta (BR-LAZ-09, A-141 R-6).
      expect(baseline).toEqual([
        'GET /hierarchy',
        'GET /loop/findings',
        `GET /loop/findings/${FINDING}/timeline`,
      ]);
      expect(env.calls.timeline).toBe(1);
    });
  },
);

describe(
  'SCR-08 ficha de vida: adjuntos del cierre y «Descripción del cierre» (TASK-609)',
  { timeout: 60_000 },
  () => {
    const READ_URL = 'http://localhost/loop/attachments/:attachment_id/read-url';
    const STORE = 'https://vigia-evidence-000000000000-us-east-1.s3.us-east-1.amazonaws.com';
    const JPG = {
      attachment_id: '0192d3e4-5f60-7a1b-8c2d-000000000001',
      content_type: 'image/jpeg',
      size_bytes: 2048,
    } as const;
    const PDF = {
      attachment_id: '0192d3e4-5f60-7a1b-8c2d-000000000002',
      content_type: 'application/pdf',
      size_bytes: 4096,
    } as const;
    const READER = ['findings.read', 'closure_attachments.read'];

    /** El ciclo con un JPG y un PDF en la primera evidencia y los dos en el cierre. */
    function withAttachments(): FindingTimeline {
      return timeline({
        milestones: cycle().map((m, index) =>
          index === 3 || m.kind === 'closure' ? { ...m, attachments: [JPG, PDF] } : m,
        ),
      });
    }

    /** Las URL pedidas y lo que llega al almacén; los bytes, sintéticos y generados aquí. */
    function serve() {
      const requested: string[] = [];
      const fetched: string[] = [];
      server.use(
        http.post(READ_URL, ({ params }) => {
          const id = String(params.attachment_id);
          requested.push(id);
          return HttpResponse.json({
            attachment_id: id,
            url: `${STORE}/closure/${id}.jpg?X-Amz-Signature=${String(requested.length)}`,
            expires_at: new Date(START + 20_000 * MINUTE).toISOString(),
            content_disposition: 'attachment',
          });
        }),
        http.get(`${STORE}/closure/:name`, ({ request }) => {
          fetched.push(request.url);
          return new HttpResponse(new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 1, 2, 3, 4]), {
            headers: { 'Content-Type': 'image/jpeg' },
          });
        }),
      );
      return { requested, fetched };
    }

    function attachmentsOf(kind: TimelineMilestone['kind']): HTMLElement[] {
      return items()
        .filter((item) => item.getAttribute('data-kind') === kind)
        .flatMap((item) => [...item.querySelectorAll<HTMLElement>('[data-part="attachment"]')]);
    }

    it('las referencias en el orden del servidor, con el aviso fijo, y nada pedido al montar', async () => {
      const seen = serve();
      const env = await fixture(READER);
      env.responses.timeline = () => HttpResponse.json(withAttachments());
      await opened(env);
      for (const kind of ['action_evidence_added', 'closure'] as const) {
        expect(
          attachmentsOf(kind).map((li) => [
            li.getAttribute('data-attachment-id'),
            li.getAttribute('data-content-type'),
          ]),
        ).toEqual([
          [JPG.attachment_id, 'image/jpeg'],
          [PDF.attachment_id, 'application/pdf'],
        ]);
      }
      const notices = [...document.querySelectorAll('[data-part="attachment_declared"]')];
      expect(notices.map((n) => n.textContent)).toEqual([
        text('scr08.timeline.attachment_declared'),
        text('scr08.timeline.attachment_declared'),
      ]);
      // m_pide_al_montar: ninguna URL ni ningún objeto sin gesto, tampoco en 5 minutos.
      for (let minute = 0; minute < 5; minute += 1) {
        await act(async () => {
          env.clock.advance(MINUTE);
          await settle();
        });
      }
      expect(seen.requested).toEqual([]);
      expect(seen.fetched).toEqual([]);
      expect(document.querySelectorAll('canvas, img')).toHaveLength(0);
    });

    it('«Ver foto» pide una sola URL, la del adjunto pulsado; el PDF se descarga por su enlace', async () => {
      const seen = serve();
      const env = await fixture(READER);
      env.responses.timeline = () => HttpResponse.json(withAttachments());
      await opened(env);
      const [photo, pdf] = attachmentsOf('action_evidence_added');
      if (photo === undefined || pdf === undefined) throw new Error('sin adjuntos');
      expect(part(photo, 'attachment_kind')?.textContent).toBe(
        text('scr08.timeline.attachment_photo'),
      );
      expect(part(pdf, 'attachment_kind')?.textContent).toBe(text('scr08.timeline.attachment_pdf'));
      // El PDF: el enlace de descarga de «Evidencia y cierre», que no pide nada hasta el gesto.
      expect(
        within(pdf).getByRole('button', { name: text('media.attachment.prepare') }),
      ).toBeDefined();
      expect(part(pdf, 'show_attachment')).toBeNull();
      fireEvent.click(
        within(photo).getByRole('button', { name: text('media.attachment.show_photo') }),
      );
      await waitFor(() => {
        expect(seen.requested).toEqual([JPG.attachment_id]);
      }, WAIT);
      // jsdom no decodifica la foto: el lienzo existe con su rol y su nombre, aunque siga oculto.
      const canvas = part(photo, 'attachment_canvas');
      expect(canvas?.getAttribute('role')).toBe('img');
      expect(canvas?.getAttribute('aria-label')).toBe(text('scr08.timeline.attachment_photo'));
      expect(canvas?.tagName).toBe('CANVAS');
      expect(document.querySelectorAll('img')).toHaveLength(0);
    });

    it('sin closure_attachments.read: el aviso del rol y ninguna petición (m_sin_comprobar_permiso)', async () => {
      const seen = serve();
      const env = await fixture(['findings.read', 'evidence.read']);
      env.responses.timeline = () => HttpResponse.json(withAttachments());
      await opened(env);
      const blocks = [...document.querySelectorAll('[data-part="attachments"]')];
      expect(blocks).toHaveLength(2);
      for (const block of blocks) {
        expect(part(block, 'attachment_no_permission')?.textContent).toBe(
          text('scr08.timeline.attachment_no_permission'),
        );
        expect(block.querySelectorAll('button, a, canvas, [data-part="attachment"]')).toHaveLength(
          0,
        );
      }
      expect(seen.requested).toEqual([]);
    });

    it('un hito sin adjuntos no pinta el bloque', async () => {
      const env = await fixture(READER);
      await opened(env);
      expect(document.querySelectorAll('[data-part="attachments"]')).toHaveLength(0);
    });

    it('en «Cierre firmado», «Descripción del cierre» y sin el tipo de la acción', async () => {
      const env = await fixture(READER);
      await opened(env);
      const closure = items().find((item) => item.getAttribute('data-kind') === 'closure');
      if (closure === undefined) throw new Error('sin cierre');
      const row = part(closure, 'detail_closure_description');
      expect(row?.querySelector('dt')?.textContent).toBe(
        text('scr08.timeline.closure_description'),
      );
      expect(row?.querySelector('dd')?.textContent).toBe(
        'Cierre sintético verificado en el acceso.',
      );
      expect(part(closure, 'detail_description')).toBeNull();
      expect(part(closure, 'detail_action_type')).toBeNull();
      // Los demás hitos siguen con su etiqueta de siempre.
      const assigned = items().find((item) => item.getAttribute('data-kind') === 'action_assigned');
      if (assigned === undefined) throw new Error('sin acción');
      expect(part(assigned, 'detail_description')?.querySelector('dt')?.textContent).toBe(
        text('scr08.timeline.description'),
      );
      expect(part(assigned, 'detail_action_type')).not.toBeNull();
    });

    it('axe sin violaciones en la ficha con adjuntos, con y sin permiso', async () => {
      serve();
      const env = await fixture(READER);
      env.responses.timeline = () => HttpResponse.json(withAttachments());
      const view = await opened(env);
      expect(await axe(view.container)).toHaveNoViolations();
      view.unmount();
      const other = await fixture(['findings.read']);
      other.responses.timeline = () => HttpResponse.json(withAttachments());
      const denied = await opened(other);
      expect(await axe(denied.container)).toHaveNoViolations();
    });
  },
);

describe('SCR-08 hoja de vida (A-141, R-6)', { timeout: 60_000 }, () => {
  const COORDINATOR = ['findings.read', 'findings.classify', 'metrics.read', 'actions.manage'];
  const CLOSED_SUMMARY = {
    received_at: iso(0),
    closed_at: iso(4400),
    business_days_to_close: 3,
    every_day_counted: false,
    classification_met: true,
    action_met: false,
  };
  const closed = (changes: Partial<FindingTimeline> = {}) =>
    timeline({
      lifecycle_state: 'closed',
      milestones: cycle().slice(0, 7),
      summary: CLOSED_SUMMARY,
      ...changes,
    });
  const steps = () =>
    [...document.querySelectorAll<HTMLButtonElement>('[data-part="life_steps"] button')].map(
      (button) => [button.getAttribute('data-step'), button.disabled, button.textContent],
    );
  const said = () => document.querySelector('[data-part="result_said"]')?.textContent;
  /** Una fila de lista sintética, de la forma del contrato. */
  function row(id: string, changes: Record<string, unknown> = {}) {
    const example = (exampleFor('list_findings_loop_findings_get') as { items: object[] }).items[0];
    if (example === undefined) throw new Error('el contrato no trae ejemplo de fila');
    return { ...example, finding_state_id: id, zone_id: ZONE, ...changes };
  }
  const other = (n: number) => `0190a1b2-3333-7000-8000-${String(n).padStart(12, '0')}`;

  it('los cuatro pasos con su tiempo, el resultado, y lo que pasó junto a lo que se mejoró', async () => {
    const env = await fixture();
    env.responses.timeline = () => HttpResponse.json(closed());
    await opened(env);
    const took = (minutes: number) => ` · ${formatDuration(minutes * MINUTE) ?? ''}`;
    expect(steps()).toEqual([
      [
        'answer',
        false,
        `1. ${text('scr13_steps.step.answer')}✓ ${text('scr08_life.step.answer_done')}${took(37)}`,
      ],
      [
        'action',
        false,
        `2. ${text('scr13_steps.step.action')}✓ ${text('scr08_life.step.action_done')}${took(34)}`,
      ],
      [
        'evidence',
        false,
        `3. ${text('scr13_steps.step.evidence')}✓ ${text('scr08_life.step.evidence_done')} · ${text('scr08_life.times_other').replace('{count}', '2')}${took(1429)}`,
      ],
      [
        'closure',
        false,
        `4. ${text('scr13_steps.step.closure')}✓ ${text('scr08_life.step.closure_done')}${took(2900)}`,
      ],
    ]);
    expect(said()).toBe(
      `${text('scr08_life.closed_in').replace('{took}', formatDuration(4400 * MINUTE) ?? '')}. ${text('scr08_life.some_late')}`,
    );
    // El paso más largo, con el mismo tiempo que dice su paso.
    expect(document.querySelector('[data-part="result_longest"]')?.textContent).toBe(
      `${text('scr08_life.longest')} ${text('scr08_life.longest.closure')}: ${formatDuration(2900 * MINUTE) ?? ''}.`,
    );
    const improved = document.querySelector('[data-part="what_improved"]');
    if (improved === null) throw new Error('sin «Lo que se mejoró»');
    expect(part(improved, 'improved_action')?.textContent).toBe(
      'Descripción sintética de la acción sobre la guarda.',
    );
    // El cargo de la última evidencia que lo dice, aunque la última no lo diga.
    expect(part(improved, 'improved_by')?.textContent).toBe('Técnico de mantenimiento');
    expect(part(improved, 'signed_by')?.textContent).toBe(ACTOR.display_name);
    expect(document.querySelector('[data-part="what_happened"]')).not.toBeNull();
    // El título: la zona, el día y la hora en la de la planta.
    expect(screen.getByRole('heading', { level: 1 }).textContent).toMatch(
      new RegExp(`^${ZONE_NAME}, jueves 1 de enero, 07:00$`),
    );
  });

  it('m_foto_como_mejora: la foto de un control temporal no es un paso hecho ni lo que se mejoró', async () => {
    const photo = (id: number, minutes: number, hidden: string) =>
      milestone(
        id,
        'interim_control_photo',
        minutes,
        71,
        {
          record_type: 'action_evidence_added',
          attachments: [
            {
              attachment_id: `0190a1b2-5555-7000-8000-${String(id).padStart(12, '0')}`,
              content_type: 'image/png',
              size_bytes: 10,
            },
          ],
        },
        { description: hidden, performed_by_role: 'Coordinación SST' },
      );
    const env = await fixture(['findings.read', 'evidence.read', 'closure_attachments.read']);
    env.responses.timeline = () =>
      HttpResponse.json(
        timeline({
          lifecycle_state: 'action_assigned',
          milestones: [
            ...cycle().slice(0, 3),
            photo(20, 90, 'Control temporal sintético'),
            milestone(
              22,
              'interim_control_recorded',
              90,
              90,
              {},
              {
                protection: 'restricted_access',
                missing: 'other',
                missing_detail: 'Contratista externo',
                review_due_at: '2026-01-16T05:00:00.000Z',
              },
            ),
          ],
        }),
      );
    await opened(env);
    expect(steps()[2]?.slice(0, 2)).toEqual(['evidence', true]);
    expect(steps()[2]?.[2]).toContain(text('scr08_life.step.missing'));
    const improved = () => document.querySelector('[data-part="what_improved"]');
    expect(improved()?.querySelector('img, [data-part="preview"]')).toBeNull();
    expect(improved()?.textContent).not.toContain('Coordinación SST');
    // En la historia sí está, con su nombre.
    expect(document.body.textContent).toContain(label('milestone_kind', 'interim_control_photo'));
    // m_mismo_icono: la acción, el control y su foto, cada uno con el suyo.
    const icon = (kind: string) =>
      document.querySelector(`[data-kind="${kind}"] [data-part="icon"]`)?.textContent;
    const icons = ['action_assigned', 'interim_control_recorded', 'interim_control_photo'].map(
      icon,
    );
    expect(icons.every((each) => (each ?? '') !== '')).toBe(true);
    expect(new Set(icons).size).toBe(3);
    // Y el control dice qué protege, qué falta y qué día se revisa, sin una hora que no tiene.
    expect(document.body.textContent).toContain(label('interim_protection', 'restricted_access'));
    expect(document.body.textContent).toContain('Contratista externo');
    expect(document.body.textContent).toContain('viernes, 16 de enero de 2026');
    // Igual tras el cierre, aunque lo último antes de firmar fuera la revisión del control.
    cleanup();
    const after = await fixture(['findings.read', 'evidence.read', 'closure_attachments.read']);
    after.responses.timeline = () =>
      HttpResponse.json(
        closed({
          milestones: [
            ...cycle().slice(0, 6),
            photo(21, 3300, 'Control temporal sintético'),
            ...cycle().slice(6, 7),
          ],
        }),
      );
    await opened(after);
    expect(steps()[2]?.[2]).toContain(text('scr08_life.times_other').replace('{count}', '2'));
    expect(improved()?.querySelector('[data-part="improved_by"]')?.textContent).toBe(
      'Técnico de mantenimiento',
    );
  });

  it('tocar un paso lleva a su hito, con el foco en él', async () => {
    const scroll = vi.fn();
    Object.defineProperty(Element.prototype, 'scrollIntoView', {
      value: scroll,
      configurable: true,
    });
    disposers.push(() => Reflect.deleteProperty(Element.prototype, 'scrollIntoView'));
    const env = await fixture();
    env.responses.timeline = () => HttpResponse.json(closed());
    await opened(env);
    const closure = document.querySelector<HTMLElement>(
      '[data-part="life_steps"] [data-step="closure"]',
    );
    if (closure === null) throw new Error('sin el paso del cierre');
    fireEvent.click(closure);
    const target = cycle()[6];
    expect(document.activeElement?.id).toBe(`hito-${target?.record_id ?? ''}`);
    expect(document.activeElement?.getAttribute('data-kind')).toBe('closure');
    expect(scroll).toHaveBeenCalledTimes(1);
  });

  it('con corrección y reapertura, la frase lo dice; un paso sin hacer no se toca', async () => {
    const env = await fixture();
    const correction = milestone(
      11,
      'classification',
      60,
      37,
      { actor: ACTOR },
      { outcome: 'confirmed' },
    );
    const again = milestone(
      12,
      'closure',
      6200,
      5901,
      { actor: ACTOR },
      { description: 'Segundo cierre sintético.' },
    );
    env.responses.timeline = () =>
      HttpResponse.json(
        closed({
          milestones: [...cycle().slice(0, 2), correction, ...cycle().slice(2), again],
          summary: { ...CLOSED_SUMMARY, closed_at: iso(6200), action_met: true },
        }),
      );
    await opened(env);
    expect(said()).toBe(
      `${text('scr08_life.closed_in').replace('{took}', formatDuration(6200 * MINUTE) ?? '')}, ${text('scr08_life.after_correcting')} ${text('scr08_life.and_reopening_one').replace('{count}', '1')}. ${text('scr08_life.all_in_time')}`,
    );
    expect(steps()[0]?.[2]).toContain(text('scr08_life.times_other').replace('{count}', '2'));
    // Solo la reapertura: «después de reabrirla».
    cleanup();
    const reopenedOnly = await fixture();
    reopenedOnly.responses.timeline = () =>
      HttpResponse.json(
        closed({
          milestones: [...cycle(), again],
          summary: { ...CLOSED_SUMMARY, closed_at: iso(6200), action_met: true },
        }),
      );
    await opened(reopenedOnly);
    expect(said()).toContain(
      `, ${text('scr08_life.after_reopening_one').replace('{count}', '1')}.`,
    );
    // Abierta, sin acción: los pasos que faltan, deshabilitados y «Sin hacer».
    cleanup();
    const fresh = await fixture();
    fresh.responses.timeline = () =>
      HttpResponse.json(timeline({ lifecycle_state: 'open', milestones: cycle().slice(0, 2) }));
    await opened(fresh);
    expect(steps().map(([step, disabled]) => [step, disabled])).toEqual([
      ['answer', false],
      ['action', true],
      ['evidence', true],
      ['closure', true],
    ]);
    expect(steps()[1]?.[2]).toContain(text('scr08_life.step.missing'));
    expect(said()).toBe(
      `${text('scr08_life.open')} ${label('finding_lifecycle_state', 'open').toLocaleLowerCase('es-CO')}.`,
    );
    expect(document.querySelector('[data-part="what_improved"]')?.textContent).toContain(
      text('scr08_life.no_action'),
    );
  });

  it('«No se puede cerrar todavía» con las palabras del coordinador', async () => {
    await loadObservationWords();
    sayObservation(true);
    disposers.push(() => {
      sayObservation(false);
    });
    const env = await fixture();
    env.responses.timeline = () =>
      HttpResponse.json(
        timeline({ lifecycle_state: 'unclosable', milestones: cycle().slice(0, 3) }),
      );
    await opened(env);
    expect(said()).toBe(`${text('scr08_life.open')} no se puede cerrar todavía.`);
  });

  it('zona unipersonal (BR-LAZ-06): la ventana en el título, ningún tiempo entre pasos ni exposición', async () => {
    const env = await fixture();
    env.responses.timeline = () =>
      HttpResponse.json(closed({ time_aggregated: true, aggregation_window_minutes: 15 }));
    env.responses.inbox = () =>
      HttpResponse.json({ ...EMPTY_INBOX, items: [row(FINDING, { exposure_ms: 90_000 })] });
    await opened(env);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toMatch(/, 07:00–07:15$/);
    for (const [, , shown] of steps()) expect(shown).not.toMatch(/\d\s*(min|h|s)\b/);
    expect(document.querySelector('[data-part="result_longest"]')).toBeNull();
    expect(document.querySelector('[data-part="exposure"]')).toBeNull();
    expect(said()).toBe(`${text('scr08_life.closed')}. ${text('scr08_life.some_late')}`);
  });

  it('la exposición, de la fila de la lista; sin fila, no se dice', async () => {
    const env = await fixture();
    const asked: URL[] = [];
    env.responses.inbox = (url) => {
      asked.push(url);
      return HttpResponse.json({
        ...EMPTY_INBOX,
        items: [
          row(other(1), { exposure_ms: 5_000 }),
          row(FINDING, {
            exposure_ms: 90_000,
            time_aggregated: false,
            time_in_zone_ms: 120_000,
            time_in_zone_approximate: false,
            counted_status: 'counts',
            shared_ms: 0,
            uncovered_ms: 0,
          }),
        ],
      });
    };
    await opened(env);
    // La cifra es su tiempo en zona (A-154, E6); lo visto en marcha, aparte y con su nombre.
    expect(document.querySelector('[data-part="in_zone"] dd')?.textContent).toBe(
      formatDuration(120_000),
    );
    expect(document.querySelector('[data-part="exposure"] dd')?.textContent).toBe(
      formatDuration(90_000),
    );
    expect(asked).toHaveLength(1);
    expect(asked[0]?.searchParams.get('zone_id')).toBe(ZONE);
    expect(asked[0]?.searchParams.get('from')).toBe(timeline().occurred_at);
    cleanup();
    const none = await fixture();
    await opened(none);
    expect(document.querySelector('[data-part="exposure"]')).toBeNull();
    expect(document.querySelector('[data-part="in_zone"] dd')).toBeNull();
  });

  it('desde que se firmó: las otras confirmadas de la zona, como dato y sin conclusión (P2)', async () => {
    const env = await fixture(COORDINATOR);
    const asked: string[] = [];
    env.responses.timeline = () => HttpResponse.json(closed());
    env.responses.inbox = (url) => {
      asked.push(url.search);
      // La propia (la exposición) y dos confirmadas después de la firma.
      return HttpResponse.json({
        ...EMPTY_INBOX,
        items: url.searchParams.has('lifecycle_state')
          ? [row(other(1)), row(other(2))]
          : [row(FINDING, { exposure_ms: 90_000 })],
      });
    };
    env.responses.closed = (url) => {
      asked.push(url.search);
      return HttpResponse.json({
        ...EMPTY_CLOSED,
        items:
          url.searchParams.get('lifecycle_state') === 'closed' &&
          url.searchParams.get('from') === iso(4400)
            ? [{ ...row(FINDING) }]
            : [],
      });
    };
    await opened(env);
    const since = document.querySelector('[data-part="since"]');
    if (since === null) throw new Error('sin «Desde que se firmó»');
    const now = START + 10_000 * MINUTE;
    expect(part(since, 'since_count')?.textContent).toBe(
      `${text('scr08_life.since_count_other').replace('{count}', '2')} ${text('scr08_life.in')} ${formatDuration(now - Date.parse(iso(4400))) ?? ''}.`,
    );
    expect(since.textContent).toContain(text('scr08_life.since_note'));
    // Ninguna lista enseña exactamente lo contado (bandeja y cerrado juntos): no hay «Verlas».
    expect(part(since, 'see_them')).toBeNull();
    expect(since.querySelectorAll('a')).toHaveLength(1);
    // Solo cuentan las confirmadas: una suspendida por reclasificación ya no lo es.
    const live = asked
      .map((search) => new URLSearchParams(search))
      .filter((query) => query.has('lifecycle_state') && !query.has('cursor'))
      .map((query) => query.getAll('lifecycle_state'));
    expect(live).toContainEqual(['open', 'action_assigned', 'overdue', 'unclosable']);
    expect(live.flat()).not.toContain('suspended_by_reclassification');
    const reopen = part(since, 'reopen_case')?.getAttribute('href') ?? '';
    expect(reopen.startsWith('/metrics?')).toBe(true);
    expect(reopen).toContain(FINDING);
    // P2: nada dice que la mejora funcionó ni que la zona es segura.
    expect(document.body.textContent.toLocaleLowerCase('es-CO')).not.toMatch(
      /segur|funcionó|eficaz|resuelto/,
    );
    expect(asked.some((search) => search.includes(`from=${encodeURIComponent(iso(4400))}`))).toBe(
      true,
    );
  });

  it('sin los pasos ni actions.manage: sin «Reabrir este caso»', async () => {
    const env = await fixture();
    env.responses.timeline = () => HttpResponse.json(closed());
    env.responses.inbox = (url) =>
      HttpResponse.json({
        ...EMPTY_INBOX,
        items: url.searchParams.has('lifecycle_state') ? [row(other(1))] : [],
      });
    await opened(env);
    const since = document.querySelector('[data-part="since"]');
    expect(since?.textContent).toContain(
      text('scr08_life.since_count_one').replace('{count}', '1'),
    );
    expect(document.querySelector('[data-part="see_them"]')).toBeNull();
    expect(document.querySelector('[data-part="reopen_case"]')).toBeNull();
  });

  it('m_hoja_completa: cada dato que enseñaba la hoja anterior sigue en la nueva', async () => {
    const env = await fixture(['findings.read', 'evidence.read', 'closure_attachments.read']);
    env.responses.timeline = () =>
      HttpResponse.json(closed({ milestones: cycle(), summary: CLOSED_SUMMARY }));
    await opened(env);
    const page = document.body.textContent;
    const FREE_TEXT = [
      'reason_text',
      'description',
      'expected_outcome',
      'assignee_display_name',
      'performed_by_role',
      'verification_note',
      'professional_license',
      'root_cause_statement',
      'conclusion',
      'compensatory_measure',
      'review_note',
    ] as const;
    for (const each of cycle()) {
      // Cada hito con su título, su autor y sus textos registrados.
      expect(page).toContain(label('milestone_kind', each.kind));
      if (each.actor !== null) expect(page).toContain(each.actor.display_name);
      for (const field of FREE_TEXT) {
        const value = each.details[field];
        if (typeof value === 'string') expect(page, `${each.kind}.${field}`).toContain(value);
      }
      // Su sello, en «Para auditoría».
      expect(document.querySelector('[data-part="audit"]')?.textContent, each.record_id).toContain(
        each.record_id,
      );
    }
    expect(items()).toHaveLength(cycle().length);
    // El resumen de siempre, también.
    expect(screen.getByRole('region', { name: text('scr08.timeline.summary') })).toBeDefined();
  });

  it('«Imprimir la hoja» abre la impresión; la auditoría, plegada; axe sin violaciones', async () => {
    const print = vi.fn();
    vi.stubGlobal('print', print);
    disposers.push(() => vi.unstubAllGlobals());
    const env = await fixture();
    env.responses.timeline = () => HttpResponse.json(closed());
    const view = await opened(env);
    const button = screen.getByRole('button', { name: text('scr08_life.print') });
    fireEvent.click(button);
    expect(print).toHaveBeenCalledTimes(1);
    const audit = document.querySelector('details[data-part="audit"]');
    expect(audit?.hasAttribute('open')).toBe(false);
    expect(await axe(view.container)).toHaveNoViolations();
  });
});
