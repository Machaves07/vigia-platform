/**
 * SCR-08, detalle auditado del hallazgo (IF-08 pasos 1 y 2; RV-12; BR-APP-36, 40, 54, 58 y 64).
 * Las aserciones comparan claves del catálogo, etiquetas de las unidades dueñas, códigos,
 * atributos y nombres accesibles exactos; nunca subcadenas de texto con datos (VIG-194).
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import { text } from '@/texts';
import { formatDuration } from '@/texts/duration';
import { label } from '@/texts/labels';
import {
  analogParts,
  processContext,
  READ_AT,
  requestsSeen,
  STATES_LINE,
} from '../../support/processContext';
import { settle } from '../../support/queryCache';
import {
  action,
  apiError,
  classification,
  detail,
  fixture,
  history,
  signedAnalysis,
  STANDARD_TEXT,
  validFinding,
  WAIT,
  ZONE,
  ZONE_NAME,
} from './detail_support';

async function opened(env: Awaited<ReturnType<typeof fixture>>) {
  const view = env.view();
  await screen.findByRole('region', { name: text('scr08.detail.summary') }, WAIT);
  await waitFor(() => {
    expect(env.cache.client.isFetching()).toBe(0);
  }, WAIT);
  return view;
}

function circuit(env: Awaited<ReturnType<typeof fixture>>) {
  return env.connection.getSnapshot().circuits.platform.state;
}

describe('SCR-08 detalle del hallazgo', { timeout: 60_000 }, () => {
  it('se pide una vez por apertura y nunca por refresco en 5 minutos simulados', async () => {
    const env = await fixture();
    await opened(env);
    expect(env.calls.detail).toBe(1);
    expect(env.calls.history).toBe(1);
    expect(env.calls.record).toBe(1);
    expect(env.calls.coverage).toHaveLength(1);
    for (let minute = 0; minute < 5; minute += 1) {
      await act(async () => {
        env.clock.advance(60_000);
        await settle();
      });
    }
    expect(env.calls.detail).toBe(1);
    expect(env.calls.history).toBe(1);
    expect(env.calls.record).toBe(1);
    expect(env.calls.coverage).toHaveLength(1);
    // El reproductor no pide su URL al montar: solo al pulsar reproducir (BR-APP-58).
    expect(env.calls.readUrl).toBe(0);
  });

  it('VIG-365: el único «Actualizar» vuelve a pedir las lecturas auditadas y «ahora» en el instante de pulsar', async () => {
    const env = await fixture();
    const { container } = await opened(env);
    expect(
      screen.getAllByRole('button', { name: text('components_status.refresh.button') }),
    ).toHaveLength(1);
    expect(container.querySelector('[data-policy]')?.getAttribute('data-policy')).toBe('on_demand');
    const first = env.calls.coverage[0]?.searchParams.get('instant');
    env.clock.advance(5_000);
    fireEvent.click(screen.getByRole('button', { name: text('components_status.refresh.button') }));
    await waitFor(() => {
      expect(env.calls.coverage).toHaveLength(2);
      expect(env.cache.client.isFetching()).toBe(0);
    }, WAIT);
    expect([env.calls.detail, env.calls.history, env.calls.record]).toEqual([2, 2, 2]);
    expect(env.calls.coverage.map((url) => url.searchParams.get('instant'))).toEqual([
      first,
      new Date(Date.parse(first ?? '') + 5_000).toISOString(),
    ]);
  });

  it('una apertura nueva vuelve a pedir el detalle una vez', async () => {
    const env = await fixture();
    const first = await opened(env);
    first.unmount();
    await opened(env);
    expect(env.calls.detail).toBe(2);
    expect(env.calls.history).toBe(2);
  });

  it('pinta el Finding validado: hora del nodo con desfase, cámara originaria y duración', async () => {
    const env = await fixture();
    await opened(env);
    const contract = await screen.findByText(
      text('scr08.detail.condition_duration'),
      { selector: '[data-part="contract"] dt' },
      WAIT,
    );
    const list = contract.closest('dl');
    expect(list).not.toBeNull();
    const finding = validFinding();
    // La duración se muestra en segundos o minutos, nunca en milisegundos (VIG-366).
    expect(contract.nextElementSibling?.textContent).toBe(
      formatDuration(finding.condition_duration_ms),
    );
    expect(
      within(list as HTMLElement).queryByText(String(finding.condition_duration_ms)),
    ).toBeNull();
    const timestamp = (list as HTMLElement).querySelector('[data-part="timestamp"]');
    expect(timestamp?.querySelector('[data-part="node"]')).not.toBeNull();
    expect(timestamp?.querySelector('[data-part="offset"]')).not.toBeNull();
    const cameras = (list as HTMLElement).querySelectorAll('[data-part="camera"]');
    expect(cameras).toHaveLength(finding.cameras.length);
    expect(cameras[0]?.getAttribute('data-originating')).toBe('true');
    expect(
      [...cameras].filter((camera) => camera.getAttribute('data-originating') === 'true'),
    ).toHaveLength(1);
    expect(screen.getByRole('region', { name: text('scr08.detail.summary') })).toBeDefined();
    expect(screen.getByText(ZONE_NAME)).toBeDefined();
    // TASK-584: las señales del tramo con el componente compartido de TASK-587.
    const signal = document.querySelector('[data-part="record"] [data-part="signal"]');
    expect([
      signal?.querySelector('[data-part="signal_role"]')?.textContent,
      signal?.querySelector('[data-part="signal_value"]')?.textContent,
      signal?.querySelector('[data-part="signal_read_at"] time')?.getAttribute('dateTime'),
    ]).toEqual([
      label('signal_role', 'energy'),
      label('signal_value', 'asserted'),
      '2026-01-01T12:00:00.000Z',
    ]);
    // Un solo clip: la galería muestra su reproductor y ninguna miniatura (VIG-366, S3-16).
    const galleries = document.querySelectorAll('[data-part="clip_gallery"]');
    expect(galleries).toHaveLength(1);
    expect(galleries[0]?.querySelectorAll('figure')).toHaveLength(1);
    expect(document.querySelectorAll('[data-part="clip"]')).toHaveLength(0);
  });

  it('un Finding con un campo inyectado no se pinta y la sección muestra el error de contrato', async () => {
    const env = await fixture();
    const injected = 'valor-inyectado-que-no-debe-verse-327';
    env.responses.record = () =>
      HttpResponse.json({ content: { ...validFinding(), person_label: injected } });
    const view = await opened(env);
    const error = await screen.findByText(text('scr08.detail.contract_error'), {}, WAIT);
    expect(error.getAttribute('role')).toBe('alert');
    expect(error.getAttribute('data-code')).toBe('contract_violation');
    expect(view.container.querySelector('[data-part="contract"]')).toBeNull();
    expect(view.container.querySelector('[data-part="camera"]')).toBeNull();
    expect(screen.queryByText(injected, { exact: false })).toBeNull();
    // El resto del detalle sigue: resumen, estándar e historial.
    expect(screen.getByText(STANDARD_TEXT)).toBeDefined();
    expect(screen.getByRole('region', { name: text('scr08.detail.history') })).toBeDefined();
  });

  it('muestra los dos semáforos, «en el momento» y «ahora», cuando difieren (BR-APP-36)', async () => {
    const env = await fixture();
    await opened(env);
    const atEvent = screen.getByRole('group', { name: text('scr08.detail.at_event') });
    const now = await screen.findByRole('group', { name: text('scr08.detail.now') }, WAIT);
    await waitFor(() => {
      expect(now.querySelector('[data-state]')?.getAttribute('data-state')).toBe('observable');
    }, WAIT);
    expect(atEvent.querySelector('[data-state]')?.getAttribute('data-state')).toBe('degraded');
    expect(within(atEvent).getByRole('heading').textContent).toBe(text('scr08.detail.at_event'));
    expect(within(now).getByRole('heading').textContent).toBe(text('scr08.detail.now'));
    // «Ahora» es el instante de la apertura según el reloj inyectado.
    expect(env.calls.coverage[0]?.searchParams.get('instant')).toBe('2026-01-01T12:00:00.000Z');
  });

  it('sin coverage.read no pide ni muestra «ahora»; «en el momento» sigue', async () => {
    const env = await fixture({ permissions: ['findings.read', 'evidence.read'] });
    await opened(env);
    expect(env.calls.coverage).toHaveLength(0);
    expect(screen.queryByRole('group', { name: text('scr08.detail.now') })).toBeNull();
    expect(screen.getByRole('group', { name: text('scr08.detail.at_event') })).toBeDefined();
  });

  it('aviso standard_text_unavailable: el resto se pinta, el circuito sigue cerrado y axe sin violaciones', async () => {
    const env = await fixture();
    env.responses.detail = () => {
      const value = detail();
      value.standard.declared_text = null;
      value.notices = [{ code: 'standard_text_unavailable', since: null, cause: null }];
      return HttpResponse.json(value);
    };
    const view = await opened(env);
    const standard = screen.getByRole('region', { name: text('scr08.detail.standard') });
    expect(standard.querySelector('[data-part="standard_unavailable"]')?.textContent).toBe(
      text('scr08.detail.standard_unavailable'),
    );
    expect(standard.querySelector('[data-part="declared_text"]')).toBeNull();
    expect(screen.getByRole('region', { name: text('scr08.detail.summary') })).toBeDefined();
    expect(screen.getAllByText(label('predicate_family', 'coexistence'))).not.toHaveLength(0);
    expect(document.querySelectorAll('[data-part="classification"]')).toHaveLength(2);
    expect(circuit(env)).toBe('closed');
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('503 loop_standard_text_unavailable degrada su sección sin abrir el circuito; el historial se pinta', async () => {
    const env = await fixture();
    env.responses.detail = () =>
      apiError('temporarily_unavailable', 503, 'loop_standard_text_unavailable');
    const view = env.view();
    const alert = await screen.findByRole('alert', {}, WAIT);
    expect(alert.getAttribute('data-part')).toBe('standard_text_unavailable');
    expect(within(alert).getByText(text('scr08.detail.standard_unavailable'))).toBeDefined();
    await waitFor(() => {
      expect(document.querySelectorAll('[data-part="classification"]')).toHaveLength(2);
    }, WAIT);
    expect(env.calls.detail).toBe(1);
    expect(circuit(env)).toBe('closed');
    expect(await axe(view.container)).toHaveNoViolations();
    env.responses.detail = () => HttpResponse.json(detail());
    fireEvent.click(within(alert).getByRole('button', { name: text('scr08.detail.retry') }));
    await screen.findByRole('region', { name: text('scr08.detail.summary') }, WAIT);
    expect(env.calls.detail).toBe(2);
  });

  it('503 loop_gate_state_unavailable: fallo cerrado, el hallazgo no se muestra y el circuito sigue cerrado', async () => {
    const env = await fixture();
    env.responses.detail = () =>
      apiError('temporarily_unavailable', 503, 'loop_gate_state_unavailable');
    env.view();
    const alert = await screen.findByRole('alert', {}, WAIT);
    expect(alert.getAttribute('data-part')).toBe('gate_state_unavailable');
    expect(within(alert).getByText(text('scr08.detail.gate_unavailable'))).toBeDefined();
    expect(screen.queryByRole('region', { name: text('scr08.detail.summary') })).toBeNull();
    await waitFor(() => {
      expect(document.querySelectorAll('[data-part="classification"]')).toHaveLength(2);
    }, WAIT);
    expect(env.calls.record).toBe(0);
    expect(circuit(env)).toBe('closed');
  });

  it('un hallazgo fuera del alcance muestra la pantalla uniforme', async () => {
    const env = await fixture();
    env.responses.detail = () => apiError('not_found', 404);
    env.view();
    await screen.findByText(text('errors.not_available_in_scope'), {}, WAIT);
  });

  it('historial completo en el orden del servidor con motivo, autor, rol y fecha', async () => {
    const env = await fixture();
    env.responses.history = () =>
      HttpResponse.json(history([classification(1), classification(2), classification(3)]));
    await opened(env);
    const items = document.querySelectorAll('[data-part="classification"]');
    expect(items).toHaveLength(3);
    const first = items[0] as HTMLElement;
    expect(within(first).getByText(text('scr08.detail.classified_by'))).toBeDefined();
    expect(within(first).getByText('Coordinación sintética')).toBeDefined();
    expect(within(first).getByText(label('role', 'coordinator_sst'))).toBeDefined();
    expect(first.querySelector('[data-part="reason_text"]')?.textContent).toBe(
      classification(1).reason_text,
    );
    expect(first.querySelector('time')).not.toBeNull();
    expect([...items].map((item) => item.querySelector('strong')?.textContent)).toEqual(
      [1, 2, 3].map(
        (n) =>
          `${text('scr08.detail.sequence')} ${String(n)}: ${label('classification_outcome', 'confirmed')}`,
      ),
    );
  });

  it('TASK-623: un «Riesgo controlado» lleva su etiqueta y el paso del sistema con el tratamiento; nunca «Descartado»', async () => {
    const env = await fixture();
    const value = {
      ...detail(),
      lifecycle_state: 'controlled_risk',
      classification_outcome: 'controlled_risk',
      classification_count: 0,
      applied_treatment: {
        treatment: 'controlled_risk',
        version: 2,
        effective_from: '2025-12-01T00:00:00.000Z',
        record_id: '0190a1b2-4444-7000-8000-0000000000c2',
      },
    };
    env.responses.detail = () => HttpResponse.json(value);
    env.responses.history = () => HttpResponse.json(history([]));
    const { container } = await opened(env);
    // El chip y el resumen: la etiqueta propia, nunca la de descartado.
    const chip = document.querySelector('[data-part="status_chip"]');
    expect(chip?.getAttribute('data-state')).toBe('controlled_risk');
    expect(chip?.textContent).toBe(text('status_chip.controlled_risk'));
    expect(chip?.textContent).not.toBe(text('status_chip.discarded'));
    const summary = screen.getByRole('region', { name: text('scr08.detail.summary') });
    expect(
      within(summary).getByText(text('scr08.detail.state')).nextElementSibling?.textContent,
    ).toBe(label('finding_lifecycle_state', 'controlled_risk'));
    expect(within(summary).queryByText(label('finding_lifecycle_state', 'discarded'))).toBeNull();
    // El paso de clasificación: actor «sistema» y el tratamiento aplicado con su versión.
    const step = document.querySelector('[data-part="system_classification"]');
    expect(step?.querySelector('[data-part="system_outcome"]')?.textContent).toBe(
      label('classification_outcome', 'controlled_risk'),
    );
    expect(step?.querySelector('[data-part="system_actor"]')?.textContent).toBe(
      text('scr08.detail.system_actor'),
    );
    expect(step?.querySelector('[data-part="applied_treatment"]')?.textContent).toBe(
      label('standard_treatment', 'controlled_risk'),
    );
    expect(step?.querySelector('[data-part="applied_treatment_version"]')?.textContent).toBe(
      `${text('scr08.detail.treatment_version')} 2`,
    );
    expect(step?.querySelector('time')).not.toBeNull();
    expect(screen.queryByText(text('scr08.detail.history_empty'))).toBeNull();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('aviso «acuerdo revocado desde <fecha>» y versión posterior del estándar', async () => {
    const env = await fixture();
    env.responses.detail = () => {
      const value = detail();
      value.notices = [
        { code: 'agreement_revoked', since: '2026-01-02T08:00:00.000Z', cause: null },
        { code: 'later_standard_version', since: null, cause: null },
      ];
      value.standard.superseded_since = '2026-01-03T00:00:00.000Z';
      value.standard.superseded_in_catalog_version = 9;
      return HttpResponse.json(value);
    };
    await opened(env);
    const revoked = document.querySelector('[data-notice="agreement_revoked"]');
    expect(revoked?.firstChild?.textContent).toBe(text('scr08.detail.agreement_revoked'));
    expect(revoked?.querySelector('time')?.getAttribute('dateTime')).not.toBeNull();
    expect(document.querySelector('[data-notice="later_standard_version"]')?.textContent).toBe(
      label('finding_detail_notice', 'later_standard_version'),
    );
    expect(document.querySelector('[data-part="superseded"] time')).not.toBeNull();
  });

  it('zona unipersonal: marca redondeada declarada y sin hora del nodo', async () => {
    const env = await fixture();
    env.responses.detail = () => {
      const value = detail();
      value.time_aggregated = true;
      value.aggregation_window_minutes = 60;
      return HttpResponse.json(value);
    };
    await opened(env);
    await waitFor(() => {
      expect(document.querySelector('[data-part="contract"]')).not.toBeNull();
    }, WAIT);
    expect(document.querySelector('[data-part="node"]')).toBeNull();
    expect(
      screen.getAllByText(`(${text('scr08.detail.aggregated')})`, { exact: false }),
    ).not.toHaveLength(0);
    expect(document.querySelector('[data-part="window"]')?.textContent).toBe(
      ` · 60 ${text('scr08.detail.aggregated_minutes')}`,
    );
  });

  it('sin el registro del expediente el resto del detalle sigue', async () => {
    const env = await fixture();
    env.responses.record = () => apiError('not_found', 404);
    await opened(env);
    await screen.findByText(text('scr08.detail.contract_unavailable'), {}, WAIT);
    expect(screen.getByText(STANDARD_TEXT)).toBeDefined();
    expect(document.querySelector('[data-part="contract"]')).toBeNull();
  });

  // --- VIG-359: recorrido guiado por el estado y resolución de la cola en el historial ---------

  // VIG-365: las claves del coordinador (las del servidor para el rol) para abrir cada paso.
  const COORDINATOR = [
    'findings.read',
    'evidence.read',
    'coverage.read',
    'findings.classify',
    'review_queue.resolve',
    'actions.manage',
    'closure_attachments.read',
    'findings.close_and_sign',
  ];

  /** [acceso, href, principal] de cada control del panel «Siguiente paso», en orden. */
  function panelControls() {
    const panel = document.querySelector('[data-part="next_step"]');
    return [...(panel?.querySelectorAll('[data-access]') ?? [])].map((node) => [
      node.getAttribute('data-access'),
      node.getAttribute('href'),
      node.getAttribute('data-primary'),
    ]);
  }

  it.each([
    { state: 'in_review', kind: 'detection', expected: () => [['review_queue', '/review-queue']] },
    {
      state: 'received',
      kind: 'finding',
      // «¿Pasó de verdad?»: las tres salidas abren el mismo formulario.
      expected: (id: string) =>
        ['confirmed', 'false_positive', 'authorized_operation'].map(() => [
          'classify',
          `/findings/${id}/classify`,
        ]),
    },
    {
      state: 'open',
      kind: 'finding',
      expected: (id: string) => [
        ['action', `/findings/${id}/loop`],
        ['reclassify', `/findings/${id}/classify`],
      ],
    },
    ...['action_assigned', 'overdue'].map((state) => ({
      state,
      kind: 'finding',
      expected: (id: string) => [
        ['closure', `/findings/${id}/loop/closure`],
        ['unclosable', `/findings/${id}/loop/unclosable`],
      ],
    })),
    {
      state: 'closed',
      kind: 'finding',
      expected: (id: string) => [['reopening', `/findings/${id}/loop/reopening`]],
    },
    {
      state: 'unclosable',
      kind: 'finding',
      expected: (id: string) => [['unclosable_review', `/findings/${id}/loop/unclosable`]],
    },
  ])(
    'VIG-365: en $state, el panel da una sola acción principal, sin escribir la dirección',
    async ({ state, kind, expected }) => {
      const env = await fixture({ permissions: COORDINATOR });
      const value = { ...detail(), lifecycle_state: state, subject_kind: kind };
      env.responses.detail = () => HttpResponse.json(value);
      await opened(env);
      const controls = panelControls();
      expect(controls.map(([access, href]) => [access, href])).toEqual(
        expected(value.finding_state_id),
      );
      expect(controls.map(([, , primary]) => primary)).toEqual(
        controls.map((_, index) => (index === 0 ? 'true' : null)),
      );
      const suspends = document.querySelector('[data-part="suspends"]');
      expect(suspends === null).toBe(state !== 'open');
    },
  );

  it('VIG-365: título humano, chip del estado y paso a paso del ciclo', async () => {
    const env = await fixture({ permissions: COORDINATOR });
    const value = { ...detail(), lifecycle_state: 'action_assigned' };
    env.responses.detail = () => HttpResponse.json(value);
    await opened(env);
    const heading = screen.getByRole('heading', { level: 1 });
    expect(heading.textContent).not.toBe(text('scr08.detail.title'));
    const chip = document.querySelector('[data-part="status_chip"]');
    expect(chip?.getAttribute('data-state')).toBe('action_assigned');
    const steps = screen.getByRole('list', { name: text('lifecycle_steps.label') });
    expect(steps.querySelector('[aria-current="step"]')?.getAttribute('data-step')).toBe('action');
    expect(
      screen.getAllByRole('button', { name: text('components_status.refresh.button') }),
    ).toHaveLength(1);
  });

  it.each([
    { kind: 'detection', target: (subject: string) => subject },
    { kind: 'finding', target: () => 'ninguna' },
  ])(
    'VIG-359: en revisión, la cola recibe esa detección solo si el sujeto es $kind, sin consulta en la URL',
    async ({ kind, target }) => {
      const env = await fixture({ permissions: COORDINATOR });
      const value = { ...detail(), lifecycle_state: 'in_review', subject_kind: kind };
      env.responses.detail = () => HttpResponse.json(value);
      await opened(env);
      fireEvent.click(
        within(screen.getByRole('region', { name: text('next_step.title') })).getByRole('link', {
          name: text('next_step.access.review_queue'),
        }),
      );
      const queue = await screen.findByTestId('queue', {}, WAIT);
      expect(queue.textContent).toBe(target(value.subject_id));
      expect(queue.getAttribute('data-search')).toBe('');
    },
  );

  it('VIG-359: sin findings.classify no ofrece clasificar, que la ruta no abriría', async () => {
    const env = await fixture();
    env.responses.detail = () => HttpResponse.json({ ...detail(), lifecycle_state: 'received' });
    await opened(env);
    expect(screen.queryByRole('region', { name: text('next_step.title') })).toBe(null);
  });

  it('VIG-359: el historial muestra la resolución de la cola aparte de las clasificaciones', async () => {
    const env = await fixture({ permissions: COORDINATOR });
    const resolution = {
      resolution_id: '0190a1b2-cccc-7000-8000-000000000001',
      record_id: '0190a1b2-cccc-7000-8000-000000000002',
      outcome: 'review_discarded',
      reason_category: 'reflection_or_glare',
      reason_text: 'Reflejo sintético sobre la guarda de la zona, sin coexistencia.',
      resolved_at: '2026-01-01T12:30:00.000Z',
      resolved_by: {
        user_id: '0190a1b2-8888-7000-8000-000000000002',
        display_name: 'Revisión sintética',
        role_in_use: 'coordinator_sst',
      },
    };
    env.responses.history = () =>
      HttpResponse.json({ ...history([]), review_resolutions: [resolution] });
    await opened(env);
    const historyRegion = screen.getByRole('region', { name: text('scr08.detail.history') });
    const section = within(historyRegion).getByRole('region', {
      name: text('finding_journey.resolution'),
    });
    const items = section.querySelectorAll('[data-part="review_resolution"]');
    expect(items).toHaveLength(1);
    const item = items[0] as HTMLElement;
    expect(item.getAttribute('data-outcome')).toBe('review_discarded');
    expect(item.querySelector('strong')?.textContent).toBe(
      `${text('finding_journey.resolution_outcome')}: ${label('review_resolution_outcome', 'review_discarded')}`,
    );
    expect(
      within(item).getByText(
        `${text('finding_journey.resolution_reason')}: ${label('reason_category_false_positive', 'reflection_or_glare')}`,
      ),
    ).toBeDefined();
    expect(item.querySelector('[data-part="reason_text"]')?.textContent).toBe(
      resolution.reason_text,
    );
    expect(item.querySelector('time')?.getAttribute('dateTime')).not.toBeNull();
    const author = item.querySelector('[data-role-in-use]');
    expect(author?.getAttribute('data-role-in-use')).toBe('coordinator_sst');
    expect(author?.textContent).toBe(
      `${text('finding_journey.resolved_by')}: Revisión sintética ${text('finding_journey.role')} ${label('role', 'coordinator_sst')}`,
    );
    // Distinguida de las clasificaciones: ninguna resolución cuenta como clasificación.
    expect(historyRegion.querySelectorAll('[data-part="classification"]')).toHaveLength(0);
    expect(within(historyRegion).getByText(text('scr08.detail.history_empty'))).toBeDefined();
  });
});

// --- TASK-584 (O-10, O-12): el detalle muestra lo que ya trae `FindingDetailOut` ---------------

describe('SCR-08 detalle: lo que ya existe (TASK-584)', { timeout: 60_000 }, () => {
  /** El coordinador SST: abre la causa raíz (`root_cause.analyze`). */
  const COORDINATOR = ['findings.read', 'evidence.read', 'coverage.read', 'root_cause.analyze'];
  /** El gerente de planta: lee el hallazgo, pero no abre SCR-11. */
  const PLANT_MANAGER = ['findings.read', 'evidence.read', 'coverage.read'];

  function part(root: Element, name: string): Element | null {
    return root.querySelector(`[data-part="${name}"]`);
  }

  /** El único elemento `data-part="name"` de `root`; falla si no está o si hay más de uno. */
  function only(root: ParentNode, name: string): Element {
    const found = root.querySelectorAll(`[data-part="${name}"]`);
    const [first] = found;
    if (found.length !== 1 || first === undefined) throw new Error(`Se esperaba un solo ${name}.`);
    return first;
  }

  /** Lo que sigue a la fecha dentro de `node`: la marca de agregada, o nada. */
  function afterDate(node: Element | null | undefined): string | null {
    const date = node?.querySelector('[data-part="timestamp"]')?.textContent;
    const whole = node?.textContent;
    return date === undefined || whole === undefined ? null : whole.slice(date.length);
  }

  function parts(root: Element, item: string, name: string): (string | null)[] {
    return [...root.querySelectorAll(`[data-part="${item}"]`)].map(
      (node) => part(node, name)?.textContent ?? null,
    );
  }

  async function openWith(
    change: (value: ReturnType<typeof detail>) => void,
    permissions = COORDINATOR,
  ) {
    const env = await fixture({ permissions });
    const value = detail();
    change(value);
    env.responses.detail = () => HttpResponse.json(value);
    const view = await opened(env);
    return { env, value, view };
  }

  function twoActions(value: ReturnType<typeof detail>) {
    value.lifecycle_state = 'closed';
    value.actions = [
      action(1, { action_type: 'process', state: 'superseded', expected_outcome: null }),
      action(2, {
        state: 'closed',
        assigned_at: '2026-01-04T14:15:00.000Z',
        due_at: '2026-01-11T14:15:00.000Z',
        counts_as_overdue: false,
      }),
    ];
  }

  it('acciones comprometidas: las dos en el orden del servidor, con tipo y estado etiquetados y sus fechas en la zona de la planta', async () => {
    await openWith(twoActions);
    const section = screen.getByRole('region', { name: text('scr08.detail.actions') });
    expect(within(section).getByRole('heading', { level: 2 }).textContent).toBe(
      text('scr08.detail.actions'),
    );
    const items = [...section.querySelectorAll('[data-part="action"]')];
    expect(items).toHaveLength(2);
    expect(items.map((item) => part(item, 'action_type')?.getAttribute('data-value'))).toEqual([
      'process',
      'engineering',
    ]);
    expect(parts(section, 'action', 'action_type')).toEqual([
      label('action_type', 'process'),
      label('action_type', 'engineering'),
    ]);
    expect(items.map((item) => part(item, 'action_state')?.getAttribute('data-value'))).toEqual([
      'superseded',
      'closed',
    ]);
    expect(parts(section, 'action', 'action_state')).toEqual([
      text('scr08.detail.action_state.superseded'),
      text('scr08.detail.action_state.closed'),
    ]);
    expect(parts(section, 'action', 'action_description')).toEqual([
      action(1).action_description,
      action(2).action_description,
    ]);
    expect(parts(section, 'action', 'action_expected')).toEqual([
      text('scr08.detail.action_expected_none'),
      action(2).expected_outcome,
    ]);
    // La fecha es la del servidor, sin recalcular, y se muestra en la zona de la planta (UI-25).
    expect(
      items.map((item) => [
        part(item, 'action_assigned_at')?.querySelector('time')?.getAttribute('dateTime'),
        part(item, 'action_due_at')?.querySelector('time')?.getAttribute('dateTime'),
        part(item, 'action_assigned_at')?.querySelector('[data-part="zone"]')?.textContent,
      ]),
    ).toEqual([
      ['2026-01-02T13:30:00.000Z', '2026-01-09T13:30:00.000Z', '(America/Bogota, UTC-05:00)'],
      ['2026-01-04T14:15:00.000Z', '2026-01-11T14:15:00.000Z', '(America/Bogota, UTC-05:00)'],
    ]);
    expect(
      items.map((item) => part(item, 'action_assigned_at')?.querySelector('time')?.textContent),
    ).toEqual(['02/01/2026, 08:30:00', '04/01/2026, 09:15:00']);
    expect(
      items.map((item) => part(item, 'action_due_at')?.querySelector('time')?.textContent),
    ).toEqual(['09/01/2026', '11/01/2026']);
    // Solo la que no cuenta para vencimientos lo dice.
    expect(items.map((item) => part(item, 'action_not_overdue')?.textContent ?? null)).toEqual([
      null,
      text('scr08.detail.action_not_overdue'),
    ]);
    // Sin botones de editar ni de borrar (BR-APP-24).
    expect(within(section).queryAllByRole('button')).toHaveLength(0);
  });

  it('la acción vigente de un hallazgo cerrado se presenta cerrada con el hallazgo (VIG-363)', async () => {
    await openWith((value) => {
      value.lifecycle_state = 'closed';
      value.actions = [action(1, { state: 'assigned' })];
    });
    const item = only(document, 'action');
    expect([
      part(item, 'action_state')?.getAttribute('data-value'),
      part(item, 'action_state')?.textContent,
      part(item, 'action_closed_with_finding')?.textContent,
    ]).toEqual([
      'closed',
      text('scr08.detail.action_state.closed'),
      text('scr08.detail.action_closed_with_finding'),
    ]);
  });

  it('con el lazo abierto la acción asignada sigue asignada', async () => {
    await openWith((value) => {
      value.lifecycle_state = 'action_assigned';
      value.actions = [action(1, { state: 'assigned' })];
    });
    const item = only(document, 'action');
    expect([
      part(item, 'action_state')?.getAttribute('data-value'),
      part(item, 'action_closed_with_finding'),
    ]).toEqual(['assigned', null]);
  });

  /**
   * O-16 (recorrido de cierre M10): cada acción comprometida nombra a su responsable con el
   * nombre visible del servidor, en el orden de las acciones; sin nombre, «Responsable no
   * disponible». Mutación con nombre: `m_sin_responsable_detalle`.
   */
  it('O-16: cada acción nombra a su responsable y, sin nombre, lo dice', async () => {
    await openWith((value) => {
      value.lifecycle_state = 'action_assigned';
      value.actions = [
        action(1, {
          state: 'superseded',
          assignee_display_name: 'Persona de prueba (line_manager)',
        }),
        action(2, { state: 'assigned', assignee_display_name: null }),
      ];
    });
    const section = screen.getByRole('region', { name: text('scr08.detail.actions') });
    expect(parts(section, 'action', 'action_assignee')).toEqual([
      'Persona de prueba (line_manager)',
      text('finding_journey.assignee_unavailable'),
    ]);
  });

  it('O-16: la tarjeta «Siguiente paso» nombra al responsable de la acción vigente', async () => {
    await openWith(
      (value) => {
        value.lifecycle_state = 'action_assigned';
        value.due_at = '2026-01-11T14:15:00.000Z';
        value.actions = [
          action(1, { state: 'superseded', assignee_display_name: 'Persona de prueba (A)' }),
          action(2, { state: 'assigned', assignee_display_name: 'Persona de prueba (B)' }),
        ];
      },
      // Las claves que abren los pasos del lazo (el panel solo aparece si hay alguno).
      [...COORDINATOR, 'actions.manage', 'findings.close_and_sign', 'closure_attachments.read'],
    );
    const panel = screen.getByRole('region', { name: text('next_step.title') });
    expect(panel.querySelector('[data-part="assignee"]')?.textContent).toBe(
      `${text('finding_journey.assignee')}: Persona de prueba (B)`,
    );
  });

  it('sin acciones ni análisis no hay secciones vacías', async () => {
    await openWith(() => undefined);
    expect(screen.queryByRole('region', { name: text('scr08.detail.actions') })).toBeNull();
    expect(screen.queryByRole('region', { name: text('scr08.detail.root_cause') })).toBeNull();
  });

  it('causa raíz firmada: estado, categoría etiquetada, enunciado, conclusión y fecha; enlace a SCR-11 con root_cause.analyze', async () => {
    const { value } = await openWith((detailValue) => {
      detailValue.lifecycle_state = 'closed';
      detailValue.analyses = [signedAnalysis()];
    });
    const section = screen.getByRole('region', { name: text('scr08.detail.root_cause') });
    const item = only(section, 'analysis');
    expect([
      part(item, 'analysis_state')?.textContent,
      part(item, 'analysis_category')?.textContent,
      part(item, 'analysis_statement')?.textContent,
      part(item, 'analysis_conclusion')?.textContent,
      part(item, 'analysis_signed_at')?.querySelector('time')?.getAttribute('dateTime'),
    ]).toEqual([
      label('root_cause_analysis_state', 'signed'),
      label('cause_category', 'engineering'),
      signedAnalysis().root_cause_statement,
      signedAnalysis().conclusion,
      '2026-01-03T15:45:00.000Z',
    ]);
    const link = within(section).getByRole('link', { name: text('scr08.detail.root_cause_link') });
    expect(link.getAttribute('href')).toBe(`/findings/${value.finding_state_id}/root-cause`);
    expect(within(section).queryAllByRole('button')).toHaveLength(0);
  });

  it('sin root_cause.analyze (gerente de planta) la causa raíz se lee, pero sin enlace a SCR-11', async () => {
    await openWith((value) => {
      value.analyses = [signedAnalysis()];
    }, PLANT_MANAGER);
    const section = screen.getByRole('region', { name: text('scr08.detail.root_cause') });
    expect(part(section, 'analysis_category')?.textContent).toBe(
      label('cause_category', 'engineering'),
    );
    expect(part(section, 'root_cause_link')).toBeNull();
    expect(within(section).queryAllByRole('link')).toHaveLength(0);
  });

  it('un análisis sin firmar dice que aún no está firmado ni completo', async () => {
    await openWith((value) => {
      value.analyses = [
        signedAnalysis({
          state: 'draft',
          root_cause_category: null,
          root_cause_statement: null,
          conclusion: null,
          signed_at: null,
        }),
      ];
    });
    const item = only(document, 'analysis');
    expect([
      part(item, 'analysis_state')?.textContent,
      part(item, 'analysis_category')?.textContent,
      part(item, 'analysis_statement')?.textContent,
      part(item, 'analysis_conclusion')?.textContent,
      part(item, 'analysis_signed_at')?.textContent,
    ]).toEqual([
      label('root_cause_analysis_state', 'draft'),
      text('scr08.detail.analysis_missing'),
      text('scr08.detail.analysis_missing'),
      text('scr08.detail.analysis_missing'),
      text('scr08.detail.analysis_not_signed'),
    ]);
  });

  it('la sección de tramos se titula con la clave scr08.detail.records', async () => {
    await openWith(() => undefined);
    const section = screen.getByRole('region', { name: text('scr08.detail.records') });
    expect(within(section).getByRole('heading', { level: 2 }).textContent).toBe(
      text('scr08.detail.records'),
    );
    // Las señales del tramo van con el componente compartido, nombradas por su tramo.
    const readings = section.querySelector('[data-part="signal_readings"]');
    expect(readings?.getAttribute('aria-label')).toBe(
      `${text('scr08.detail.record')} 1 · ${label('record_kind', 'finding')} · ${text('scr08.detail.signals')}`,
    );
    expect(readings?.querySelectorAll('[data-part="signal"]')).toHaveLength(1);
  });

  it('«No observable» en el instante: la explicación y las causas etiquetadas junto a la marca', async () => {
    await openWith((value) => {
      value.observability_state_at_event = 'not_observable';
      value.coverage_at_event = {
        state: 'not_observable',
        causes: ['never_reported', 'no_communication', 'causa_sintetica_sin_etiqueta'],
        layer: 'platform_communication',
      };
    });
    const atEvent = screen.getByRole('group', { name: text('scr08.detail.at_event') });
    expect(atEvent.querySelector('[data-state]')?.getAttribute('data-state')).toBe(
      'not_observable',
    );
    expect(part(atEvent, 'at_event_explained')?.textContent).toBe(
      text('scr08.detail.at_event_explained'),
    );
    const causes = within(atEvent).getByRole('list', {
      name: text('scr08.detail.at_event_causes'),
    });
    const items = [...causes.querySelectorAll('[data-part="at_event_cause"]')];
    expect(items.map((item) => item.getAttribute('data-cause'))).toEqual([
      'never_reported',
      'no_communication',
      'causa_sintetica_sin_etiqueta',
    ]);
    expect(items.map((item) => item.textContent)).toEqual([
      label('platform_cause', 'never_reported'),
      label('platform_cause', 'no_communication'),
      text('components_status.observability.cause_unknown'),
    ]);
  });

  it('sin cobertura del instante, el aviso de siempre y ninguna explicación inventada', async () => {
    await openWith((value) => {
      value.observability_state_at_event = 'not_observable';
      value.coverage_at_event = null;
      value.notices = [{ code: 'coverage_unavailable', since: null, cause: null }];
    });
    const atEvent = screen.getByRole('group', { name: text('scr08.detail.at_event') });
    expect(part(atEvent, 'at_event_explained')).toBeNull();
    expect(part(atEvent, 'at_event_causes')).toBeNull();
    expect(document.querySelector('[data-notice="coverage_unavailable"]')?.textContent).toBe(
      label('finding_detail_notice', 'coverage_unavailable'),
    );
  });

  it('con cobertura sin causas, la explicación sin lista de causas', async () => {
    await openWith((value) => {
      value.coverage_at_event = { state: 'degraded', causes: [], layer: 'node_report' };
    });
    const atEvent = screen.getByRole('group', { name: text('scr08.detail.at_event') });
    expect(part(atEvent, 'at_event_explained')?.textContent).toBe(
      text('scr08.detail.at_event_explained'),
    );
    expect(part(atEvent, 'at_event_causes')).toBeNull();
  });

  it('zona unipersonal: las fechas de las acciones y del análisis son las agregadas del servidor, marcadas como tales', async () => {
    await openWith((value) => {
      twoActions(value);
      value.time_aggregated = true;
      value.aggregation_window_minutes = 60;
      // El servidor ya da las marcas agregadas al inicio de la ventana (BR-LAZ-06).
      value.actions = value.actions.map((item) => ({
        ...item,
        assigned_at: '2026-01-02T13:00:00.000Z',
        due_at: '2026-01-09T13:00:00.000Z',
      }));
      value.analyses = [signedAnalysis({ signed_at: '2026-01-03T15:00:00.000Z' })];
    });
    const marker = ` (${text('scr08.detail.aggregated')})`;
    const items = [...document.querySelectorAll('[data-part="action"]')];
    expect(
      items.map((item) => [
        part(item, 'action_assigned_at')?.querySelector('time')?.getAttribute('dateTime'),
        afterDate(part(item, 'action_assigned_at')),
        part(item, 'action_due_at')?.querySelector('time')?.getAttribute('dateTime'),
        afterDate(part(item, 'action_due_at')),
      ]),
    ).toEqual([
      ['2026-01-02T13:00:00.000Z', marker, '2026-01-09T13:00:00.000Z', marker],
      ['2026-01-02T13:00:00.000Z', marker, '2026-01-09T13:00:00.000Z', marker],
    ]);
    const signed = document.querySelector('[data-part="analysis_signed_at"]');
    expect([signed?.querySelector('time')?.getAttribute('dateTime'), afterDate(signed)]).toEqual([
      '2026-01-03T15:00:00.000Z',
      marker,
    ]);
  });

  it('fuera de una zona unipersonal las fechas no llevan la marca de agregadas', async () => {
    await openWith((value) => {
      twoActions(value);
      value.analyses = [signedAnalysis()];
    });
    const dates = [
      ...document.querySelectorAll(
        '[data-part="action_assigned_at"], [data-part="action_due_at"], [data-part="analysis_signed_at"]',
      ),
    ];
    expect(dates).toHaveLength(5);
    expect(dates.map((node) => afterDate(node))).toEqual(dates.map(() => ''));
  });

  it('axe sin violaciones con acciones, causa raíz y las causas del instante', async () => {
    const { view } = await openWith((value) => {
      twoActions(value);
      value.analyses = [signedAnalysis()];
      value.observability_state_at_event = 'not_observable';
      value.coverage_at_event = {
        state: 'not_observable',
        causes: ['never_reported'],
        layer: 'platform_communication',
      };
    });
    expect(await axe(view.container)).toHaveNoViolations();
  });
});

describe('SCR-08 detalle: valores de proceso del tramo (TASK-596)', { timeout: 60_000 }, () => {
  async function openWith(change: (value: ReturnType<typeof detail>) => void) {
    const env = await fixture();
    const value = detail();
    change(value);
    env.responses.detail = () => HttpResponse.json(value);
    const view = await opened(env);
    return { env, view };
  }

  function withProcess(context = processContext()) {
    return (value: ReturnType<typeof detail>) => {
      const [first] = value.records;
      if (first !== undefined) first.process_context = context;
    };
  }

  it('cada tramo con bloque muestra sus valores tras las señales, con la hora del servidor', async () => {
    const { view } = await openWith(withProcess());
    const record = document.querySelector('[data-part="record"]');
    if (record === null) throw new Error('Sin tramo.');
    expect([...record.querySelectorAll('h4')].map((node) => node.textContent)).toContain(
      text('process_values.title'),
    );
    expect(analogParts(record)).toEqual([
      {
        name: 'Velocidad de la máquina',
        value: '1.350',
        unit: 'm/min',
        at: READ_AT,
        aggregated: null,
        min: '1.340',
        max: '1.360',
        noData: null,
      },
      {
        name: 'Metros del jumbo',
        value: null,
        unit: null,
        at: null,
        aggregated: null,
        min: null,
        max: null,
        noData: text('process_values.no_data'),
      },
    ]);
    expect(record.querySelector('[data-part="process_states"]')?.textContent).toBe(STATES_LINE);
    const signals = record.querySelector('[data-part="signal_readings"]');
    const values = record.querySelector('[data-part="process_values"]');
    expect(
      (signals?.compareDocumentPosition(values ?? record) ?? 0) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('zona unipersonal: la hora de los valores es la agregada del servidor, marcada', async () => {
    const aggregatedAt = '2026-01-01T12:00:00.000Z';
    await openWith((value) => {
      value.time_aggregated = true;
      value.aggregation_window_minutes = 60;
      withProcess(processContext(aggregatedAt))(value);
    });
    const [speed] = analogParts(document);
    expect(speed?.at).toBe(aggregatedAt);
    expect(speed?.aggregated).toBe(text('process_values.aggregated'));
  });

  it('sin bloque, ni título ni sección vacía', async () => {
    await openWith(() => undefined);
    const record = document.querySelector('[data-part="record"]');
    expect(
      [...(record?.querySelectorAll('h4') ?? [])].map((node) => node.textContent),
    ).not.toContain(text('process_values.title'));
    expect(document.querySelector('[data-part="process_values"]')).toBeNull();
  });

  it('sin lectura nueva: con valores de proceso, las mismas peticiones que sin ellos', async () => {
    const before = requestsSeen();
    const plain = await openWith(() => undefined);
    await waitFor(() => {
      expect(document.querySelector('[data-part="contract"]')).not.toBeNull();
    }, WAIT);
    const baseline = before.sorted();
    plain.view.unmount();
    const after = requestsSeen();
    const withValues = await openWith(withProcess());
    await waitFor(() => {
      expect(document.querySelector('[data-part="contract"]')).not.toBeNull();
    }, WAIT);
    expect(document.querySelector('[data-part="process_values"]')).not.toBeNull();
    expect(after.sorted()).toEqual(baseline);
    // Y lo de siempre, nombrado: una lectura que se hiciera con o sin bloque también caería aquí.
    const shown = detail();
    expect(baseline).toEqual([
      'GET /hierarchy',
      `GET /ledger/records/${shown.records[0]?.record_id ?? ''}`,
      `GET /loop/findings/${shown.finding_state_id}`,
      `GET /loop/findings/${shown.finding_state_id}/classifications`,
      `GET /zones/${ZONE}/coverage/at`,
    ]);
    expect([withValues.env.calls.detail, withValues.env.calls.record]).toEqual([1, 1]);
  });
});
