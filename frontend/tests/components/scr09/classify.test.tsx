import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import {
  CLASSIFICATION_REASON_LIMITS,
  type ClassificationBody,
  type ClassificationItem,
  type FindingDetail,
} from '@/ports/scr09Classify';
import { RESUMING_STATE as RESUMING } from '@/pages/shared/FindingActions';
import { recordedIn } from '@/pages/scr09/classify/useClassification';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { apiError } from '../../msw/handlers';
import { server } from '../../msw/server';
import { openApiValidators, readAppYaml } from '../../support/openapiAjv';
import {
  analogParts,
  processContext,
  READ_AT,
  requestsSeen,
  STATES_LINE,
} from '../../support/processContext';
import {
  classification,
  detail,
  FINDING,
  history,
  INSTANT,
  renderScreen,
  USER,
  WAIT,
} from './classify_support';

const REASON = 'Reflejo del sol sobre la guarda en la tarde, revisado en el clip';
const REASON_NAME = `${text('scr09.classify.reason_text')} (${text('components_forms.reason.required')})`;
const validators = openApiValidators(
  (readAppYaml().components as { schemas: Record<string, unknown> }).schemas,
);

/** Servidor con historial propio: cada POST aceptado añade un registro nuevo al final. */
function loopServer(initial: ClassificationItem[], state = 'open') {
  const items = [...initial];
  const bodies: unknown[] = [];
  const reads = { detail: 0, history: 0 };
  /** El envío pierde su respuesta (`recorded`: aun así quedó) y la comprobación puede fallar. */
  const trouble = { lost: false, recorded: true, failing: false };
  const held: { detail: Promise<void> | null } = { detail: null };
  server.use(
    http.get(`http://localhost/loop/findings/${FINDING}`, async () => {
      reads.detail++;
      if (held.detail !== null) await held.detail;
      if (trouble.failing) return apiError('internal_error', 500);
      return HttpResponse.json(
        detail({
          lifecycle_state: state,
          classifications: items,
          classification_count: items.length,
        }),
      );
    }),
    http.get(`http://localhost/loop/findings/${FINDING}/classifications`, () => {
      reads.history++;
      return HttpResponse.json(history(items));
    }),
    http.post(`http://localhost/loop/findings/${FINDING}/classifications`, async ({ request }) => {
      const body = (await request.json()) as ClassificationBody;
      bodies.push(body);
      const validate = validators.component('ClassificationBody');
      if (!validate(body)) return apiError('invalid_request', 400);
      if (trouble.lost && !trouble.recorded) return HttpResponse.error();
      const next = classification(items.length + 1, body.outcome ?? '');
      items.push({
        ...next,
        reason_category: body.reason_category ?? '',
        reason_text: body.reason_text ?? '',
        reinforced_reason: body.reinforced_reason,
      });
      if (trouble.lost) return HttpResponse.error();
      return HttpResponse.json(
        {
          finding_state_id: FINDING,
          classification_id: next.classification_id,
          record_id: next.record_id,
          sequence_in_subject: next.sequence_in_subject,
          outcome: next.outcome,
          reason_category: next.reason_category,
          is_reclassification: next.is_reclassification,
          reinforced_reason: body.reinforced_reason,
          effect_on_loop: 'loop_suspended',
          lifecycle_state: 'suspended_by_reclassification',
          classification_count: items.length,
          closed_with_later_different_classification: false,
          classified_at: INSTANT,
          time_aggregated: false,
        },
        { status: 201 },
      );
    }),
  );
  return {
    items,
    bodies,
    reads,
    held,
    lose: (recorded: boolean) => {
      Object.assign(trouble, { lost: true, recorded });
    },
    fail: (failing: boolean) => {
      trouble.failing = failing;
    },
    found: (name: string) => document.querySelector<HTMLElement>(`[data-part="${name}"]`),
  };
}

/**
 * La pantalla abre cargada (VIG-365). La primera clasificación (o la cola, en revisión) muestra el
 * formulario; cualquier otro estado es una reclasificación, que se abre a propósito con su botón.
 */
async function load() {
  const user = userEvent.setup();
  const toggle = text('scr09.classify.open_reclassification');
  const ready = await waitFor(() => {
    const form = screen.queryByRole('form', { name: text('scr09.classify.form') });
    const button = screen.queryByRole('button', { name: toggle });
    if (form === null && button === null) throw new Error('La pantalla sigue cargando.');
    return button;
  }, WAIT);
  if (ready !== null) await user.click(ready);
  await screen.findByRole('form', { name: text('scr09.classify.form') }, WAIT);
  return user;
}

describe('SCR-09 clasificación', { timeout: 40_000 }, () => {
  it('los límites del motivo son los de classification/reason_text del corpus exportado', () => {
    const path = resolve(
      dirname(fileURLToPath(import.meta.url)),
      '../../../../backend/openapi/u05-fixtures.json',
    );
    const fixtures = JSON.parse(readFileSync(path, 'utf8')) as {
      free_text: { routes: { route: string; min_length: number; max_length: number }[] };
    };
    const route = fixtures.free_text.routes.find(
      (item) => item.route === 'classification/reason_text',
    );
    expect(CLASSIFICATION_REASON_LIMITS).toEqual({
      minLength: route?.min_length,
      maxLength: route?.max_length,
    });
  });

  it('abrir la pantalla pide lo auditado una sola vez, sin botón de consultar (VIG-365)', async () => {
    const { reads } = loopServer([classification(1)]);
    const { cache } = await renderScreen('classify');
    await screen.findByRole('list', { name: text('scr09.classify.history') }, WAIT);
    await waitFor(() => {
      expect(cache.client.isFetching()).toBe(0);
    }, WAIT);
    expect(reads).toEqual({ detail: 1, history: 1 });
    expect(screen.queryByRole('button', { name: text('scr09.classify.load') })).toBeNull();
    expect(
      screen.getAllByRole('button', { name: text('components_status.refresh.button') }),
    ).toHaveLength(1);
  });

  it('TASK-619: «Riesgo controlado» no es una salida que elija una persona', async () => {
    loopServer([], 'received');
    await renderScreen('classify', {
      permissions: ['findings.read', 'findings.classify', 'actions.manage', 'hierarchy.read'],
    });
    await load();
    expect(
      screen.queryByRole('radio', { name: label('classification_outcome', 'controlled_risk') }),
    ).toBeNull();
    expect(
      screen
        .getAllByRole('radio')
        .filter((radio) => radio.getAttribute('name') === 'outcome')
        .map((radio) => radio.getAttribute('value')),
    ).toEqual(['confirmed', 'authorized_operation', 'false_positive']);
  });

  it('TASK-623: un «Riesgo controlado» se abre en lectura, dice quién lo clasificó y por qué no se clasifica', async () => {
    const RECORD = '0190a1b2-7777-7000-8000-0000000000c1';
    server.use(
      http.get(`http://localhost/loop/findings/${FINDING}`, () =>
        HttpResponse.json(
          detail({
            lifecycle_state: 'controlled_risk',
            classification_outcome: 'controlled_risk',
            classification_count: 0,
            classifications: [],
            applied_treatment: {
              treatment: 'controlled_risk',
              version: 3,
              effective_from: INSTANT,
              record_id: RECORD,
            },
          }),
        ),
      ),
      http.get(`http://localhost/loop/findings/${FINDING}/classifications`, () =>
        HttpResponse.json(history([])),
      ),
    );
    const { container } = await renderScreen('classify');
    const note = await waitFor(() => {
      const found = document.querySelector('[data-part="controlled_risk_classification"]');
      if (found === null) throw new Error('sin la clasificación del sistema');
      return found;
    }, WAIT);
    expect(note.getAttribute('role')).toBe('note');
    expect(note.querySelector('[data-part="classified_by_system"]')?.textContent).toBe(
      `${text('scr09.classify.controlled_risk.by_system')} (${text('scr09.classify.controlled_risk.treatment')} v3 ${text('scr09.classify.controlled_risk.of_standard')})`,
    );
    expect(
      note.querySelector('[data-part="applied_treatment_version"]')?.getAttribute('data-value'),
    ).toBe('3');
    expect(
      note.querySelector('[data-part="controlled_risk_why"]')?.getAttribute('data-text-key'),
    ).toBe('scr09.classify.controlled_risk.why');
    await waitFor(() => {
      expect(screen.queryByRole('region', { name: text('scr09.classify.history') })).not.toBeNull();
    }, WAIT);
    // Sin clasificar ni reclasificar: ningún formulario, ninguna salida, ningún botón.
    expect(screen.queryByRole('form', { name: text('scr09.classify.form') })).toBeNull();
    expect(screen.queryAllByRole('radio')).toEqual([]);
    expect(
      screen.queryByRole('button', { name: text('scr09.classify.open_reclassification') }),
    ).toBeNull();
    expect(screen.queryByRole('button', { name: text('scr09.classify.submit') })).toBeNull();
    // La clasificación del sistema no es «aún no tiene clasificaciones».
    expect(screen.queryByText(text('scr09.classify.history_empty'))).toBeNull();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('VIG-365 (S3-20): tras clasificar, recibo con «Ir al lazo» y ningún formulario abierto', async () => {
    const { bodies } = loopServer([], 'received');
    const { container } = await renderScreen('classify', {
      permissions: ['findings.read', 'findings.classify', 'actions.manage', 'hierarchy.read'],
    });
    const user = await load();
    await user.click(
      screen.getByRole('radio', { name: label('classification_outcome', 'confirmed') }),
    );
    await user.selectOptions(
      screen.getByRole('combobox', { name: text('scr09.classify.reason_category') }),
      'procedure_gap',
    );
    await user.type(screen.getByRole('textbox', { name: REASON_NAME }), REASON);
    await user.click(screen.getByRole('button', { name: text('scr09.classify.submit') }));
    const go = await screen.findByRole('link', { name: text('scr09.classify.go_to_loop') }, WAIT);
    expect(go.getAttribute('href')).toBe(`/findings/${FINDING}/loop`);
    expect(go.getAttribute('data-primary')).toBe('true');
    expect(bodies).toHaveLength(1);
    // Registrada, el formulario se pliega: ningún error a la vista ni campo marcado.
    expect(screen.queryByRole('form', { name: text('scr09.classify.form') })).toBeNull();
    expect(container.querySelectorAll('[aria-invalid="true"]')).toHaveLength(0);
    expect(screen.queryAllByRole('alert')).toHaveLength(0);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('AngeLIA: la respuesta llega marcada y nada se registra hasta dar categoría y motivo', async () => {
    const { bodies } = loopServer([], 'received');
    await renderScreen('classify', { navigation: { answer: 'false_positive' } });
    const user = await load();
    const radio = screen.getByRole<HTMLInputElement>('radio', {
      name: label('classification_outcome', 'false_positive'),
    });
    expect(radio.checked).toBe(true);
    await user.click(screen.getByRole('button', { name: text('scr09.classify.submit') }));
    expect(bodies).toHaveLength(0);
    await user.selectOptions(
      screen.getByRole('combobox', { name: text('scr09.classify.reason_category') }),
      'reflection_or_glare',
    );
    await user.type(screen.getByRole('textbox', { name: REASON_NAME }), REASON);
    await user.click(screen.getByRole('button', { name: text('scr09.classify.submit') }));
    await waitFor(() => {
      expect(bodies).toHaveLength(1);
    }, WAIT);
    expect(bodies[0]).toMatchObject({
      outcome: 'false_positive',
      reason_category: 'reflection_or_glare',
    });
  });

  it('m_doble_envio: un doble clic en «Registrar» envía una sola vez', async () => {
    const { bodies } = loopServer([], 'received');
    await renderScreen('classify');
    await load();
    const form = screen.getByRole('form', { name: text('scr09.classify.form') });
    fireEvent.click(within(form).getByDisplayValue('confirmed'));
    fireEvent.change(within(form).getByRole('combobox'), {
      target: { value: 'real_coexistence' },
    });
    fireEvent.change(within(form).getByRole('textbox'), {
      target: { value: 'Motivo sintético con detalle suficiente.' },
    });
    const button = within(form).getByRole('button', { name: text('scr09.classify.submit') });
    fireEvent.click(button);
    fireEvent.click(button);
    fireEvent.submit(form);
    await waitFor(() => {
      expect(screen.queryByRole('form', { name: text('scr09.classify.form') })).toBeNull();
    }, WAIT);
    expect(bodies).toHaveLength(1);
  });

  describe('no se sabe si quedó registrada', () => {
    /** Escribe una primera respuesta y la envía con la respuesta del servidor perdida. */
    async function send(recorded: boolean, wait: Promise<void> | null = null) {
      const sent = loopServer([], 'received');
      await renderScreen('classify');
      await load();
      const form = screen.getByRole('form', { name: text('scr09.classify.form') });
      fireEvent.click(within(form).getByDisplayValue('confirmed'));
      fireEvent.change(within(form).getByRole('combobox'), {
        target: { value: 'real_coexistence' },
      });
      fireEvent.change(within(form).getByRole('textbox'), { target: { value: REASON } });
      sent.lose(recorded);
      sent.held.detail = wait;
      fireEvent.click(within(form).getByRole('button', { name: text('scr09.classify.submit') }));
      return { ...sent, form };
    }

    it('m_quedo_y_dice_que_no: lo comprueba y enseña su comprobante', async () => {
      let open: () => void = () => undefined;
      const wait = new Promise<void>((resolve) => {
        open = resolve;
      });
      const { bodies, found, form } = await send(true, wait);
      await waitFor(() => {
        expect(found('doubt')?.textContent).toContain(text('scr09.classify.doubt.checking'));
      }, WAIT);
      const button = within(form).getByRole('button', { name: text('scr09.classify.submit') });
      expect(button.hasAttribute('disabled')).toBe(true);
      fireEvent.submit(form);
      open();
      await waitFor(() => {
        expect(found('classification_receipt')).not.toBeNull();
      }, WAIT);
      expect(bodies).toHaveLength(1);
      expect(found('doubt')).toBeNull();
    });

    it('m_no_quedo: comprobado que no quedó, lo escrito sigue y se puede registrar', async () => {
      const { form, found, bodies } = await send(false);
      await waitFor(() => {
        expect(found('send_failed')?.textContent).toBe(text('scr09.classify.doubt.absent'));
      }, WAIT);
      expect(within(form).getByRole<HTMLTextAreaElement>('textbox').value).toBe(REASON);
      await waitFor(() => {
        expect(
          within(form)
            .getByRole('button', { name: text('scr09.classify.submit') })
            .hasAttribute('disabled'),
        ).toBe(false);
      }, WAIT);
      expect(bodies).toHaveLength(1);
    });

    it('m_reenvia_a_ciegas: si tampoco se puede comprobar, ofrece comprobar y no reenviar', async () => {
      const sent = loopServer([], 'received');
      await renderScreen('classify');
      await load();
      const form = screen.getByRole('form', { name: text('scr09.classify.form') });
      fireEvent.click(within(form).getByDisplayValue('confirmed'));
      fireEvent.change(within(form).getByRole('combobox'), {
        target: { value: 'real_coexistence' },
      });
      fireEvent.change(within(form).getByRole('textbox'), { target: { value: REASON } });
      sent.lose(true);
      sent.fail(true);
      fireEvent.click(within(form).getByRole('button', { name: text('scr09.classify.submit') }));
      const again = await waitFor(() => {
        const button = sent.found('check_again');
        if (button === null) throw new Error('Aún no ofrece comprobar.');
        return button;
      }, WAIT);
      expect(sent.found('doubt')?.textContent).toContain(text('scr09.classify.doubt.network'));
      fireEvent.submit(form);
      sent.fail(false);
      fireEvent.click(again);
      await waitFor(() => {
        expect(sent.found('classification_receipt')).not.toBeNull();
      }, WAIT);
      expect(sent.bodies).toHaveLength(1);
    });

    it('m_no_es_la_suya: solo la reconoce si es de la misma persona, igual y posterior', () => {
      const body = {
        outcome: 'confirmed',
        reason_category: 'real_coexistence',
        reason_text: 'Revisión con tilde, en el minuto que dice la cámara.',
        reinforced_reason: true,
      };
      const mine = { ...classification(2), reason_text: body.reason_text.normalize('NFD') };
      const sent = { body, before: 1, why: 'network' as const };
      const inDetail = (...items: ClassificationItem[]) =>
        recordedIn(detail({ classifications: items }), sent, USER);
      expect(inDetail(classification(1), mine)).toMatchObject({
        classification_id: mine.classification_id,
        sequence_in_subject: 2,
        overtaken: false,
      });
      // La de otra persona, otra salida, otra categoría, otro texto o la de antes: no.
      for (const not of [
        { ...mine, classified_by: { ...mine.classified_by, user_id: FINDING } },
        { ...mine, outcome: 'false_positive' },
        { ...mine, reason_category: 'guard_bypassed' },
        { ...mine, reason_text: `${body.reason_text} Y algo más.` },
        { ...mine, sequence_in_subject: 1 },
      ])
        expect(inDetail(classification(1), not)).toBeNull();
      // Otra persona respondió antes o después: sigue siendo la suya, y solo lo primero se dice.
      const other = {
        ...classification(2, 'false_positive'),
        classified_by: { ...mine.classified_by, user_id: FINDING },
      };
      const third = { ...mine, sequence_in_subject: 3 };
      expect(inDetail(classification(1), other, third)).toMatchObject({ overtaken: true });
      // Lo que se adelantó era suyo: nadie más respondió.
      expect(inDetail(classification(1), classification(2, 'false_positive'), third)).toMatchObject(
        { sequence_in_subject: 3, overtaken: false },
      );
      expect(inDetail(classification(1), mine, { ...other, sequence_in_subject: 3 })).toMatchObject(
        { overtaken: false },
      );
    });
  });

  it('AngeLIA: una reclasificación no hereda la respuesta de la navegación', async () => {
    loopServer([classification(1)], 'open');
    await renderScreen('classify', { navigation: { answer: 'false_positive' } });
    await userEvent
      .setup()
      .click(
        await screen.findByRole(
          'button',
          { name: text('scr09.classify.open_reclassification') },
          WAIT,
        ),
      );
    const form = await screen.findByRole('form', { name: text('scr09.classify.form') }, WAIT);
    expect(form.querySelectorAll('input[name="outcome"]:checked')).toHaveLength(0);
  });

  it('VIG-365: la reclasificación se abre a propósito, limpia y con su aviso (BR-LAZ-24)', async () => {
    loopServer([classification(1)], 'open');
    const { container } = await renderScreen('classify');
    const toggle = await screen.findByRole(
      'button',
      { name: text('scr09.classify.open_reclassification') },
      WAIT,
    );
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByRole('form', { name: text('scr09.classify.form') })).toBeNull();
    await userEvent.setup().click(toggle);
    const form = await screen.findByRole('form', { name: text('scr09.classify.form') }, WAIT);
    expect(form.querySelector('[data-part="suspends"]')?.textContent).toBe(
      text('scr09.classify.suspends'),
    );
    expect(form.querySelectorAll('[aria-invalid="true"]')).toHaveLength(0);
    expect(within(form).queryAllByRole('alert')).toHaveLength(0);
    expect(
      screen.getByRole('button', { name: text('scr09.classify.close_reclassification') }),
    ).toBeDefined();
    expect(
      container.querySelector('[data-part="reclassify_toggle"]')?.getAttribute('aria-expanded'),
    ).toBe('true');
  });

  it('reclasificar con el lazo abierto avisa la suspensión, pide el motivo reforzado y registra uno nuevo sin borrar el anterior', async () => {
    const { bodies } = loopServer([classification(1)], 'action_assigned');
    const { container, cache } = await renderScreen('classify');
    const user = await load();
    const list = screen.getByRole('list', { name: text('scr09.classify.history') });
    expect(within(list).getAllByRole('listitem')).toHaveLength(1);
    expect(container.querySelector('[data-part="suspends"]')?.textContent).toBe(
      text('scr09.classify.suspends'),
    );
    await user.click(
      screen.getByRole('radio', { name: label('classification_outcome', 'false_positive') }),
    );
    await user.selectOptions(
      screen.getByRole('combobox', { name: text('scr09.classify.reason_category') }),
      'reflection_or_glare',
    );
    await user.type(screen.getByRole('textbox', { name: REASON_NAME }), REASON);
    await user.click(screen.getByRole('checkbox', { name: text('scr09.classify.reinforced') }));
    await user.click(screen.getByRole('button', { name: text('scr09.classify.submit') }));
    await waitFor(() => {
      expect(within(list).getAllByRole('listitem')).toHaveLength(2);
    }, WAIT);
    expect(bodies).toEqual([
      {
        outcome: 'false_positive',
        reason_category: 'reflection_or_glare',
        reason_text: REASON,
        reinforced_reason: true,
      },
    ]);
    const items = within(list).getAllByRole('listitem');
    expect(
      items.map((item) => item.querySelector('[data-part="reason_text"]')?.textContent),
    ).toEqual([classification(1).reason_text, REASON]);
    const receipt = await screen.findByText(
      `${text('scr09.classify.receipt')} 2: ${label('classification_outcome', 'false_positive')}`,
      { selector: '[data-part="record"]' },
      WAIT,
    );
    expect(receipt.closest('[role="status"]')?.getAttribute('data-role-in-use')).toBe(
      'coordinator_sst',
    );
    await waitFor(() => {
      expect(cache.client.isFetching()).toBe(0);
    }, WAIT);
    // Registrada, la reclasificación se pliega (VIG-365): volver a reclasificar exige abrirla.
    expect(screen.queryByRole('form', { name: text('scr09.classify.form') })).toBeNull();
    // BR-APP-24: los únicos controles son actualizar y abrir la reclasificación; ningún editar o
    // borrar. Los enlaces, la navegación del hallazgo e «Ir al lazo». El bloque de la foto del
    // hallazgo (TASK-590) solo ofrece gestos de lectura: ver, navegar y volver a pedir la imagen;
    // se nombran aquí uno a uno, así que un editar o borrar en el bloque también haría caer esto.
    const allowed = new Set([
      text('scr09.classify.open_reclassification'),
      text('components_status.refresh.button'),
      text('episode_photo_panel.finding.show'),
      text('episode_photo_panel.finding.hide'),
      text('episode_photo_panel.finding.previous'),
      text('episode_photo_panel.finding.next'),
      text('media.episode_photo.request_again'),
    ]);
    for (const button of screen.getAllByRole('button')) {
      expect(allowed.has(button.textContent)).toBe(true);
    }
    for (const link of screen.getAllByRole('link'))
      expect([
        text('scr09.classify.title'),
        text('scr09.loop.title'),
        text('scr09.classify.go_to_loop'),
      ]).toContain(link.textContent);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('un motivo rechazado por el servidor se ancla al campo y conserva lo escrito', async () => {
    // Primera clasificación: solo existe desde `received` (T03/T04), sin motivo reforzado.
    loopServer([], 'received');
    server.use(
      http.post(`http://localhost/loop/findings/${FINDING}/classifications`, () =>
        apiError('invalid_request', 400, { detailCode: 'loop_person_attribution_detected' }),
      ),
    );
    await renderScreen('classify');
    const user = await load();
    expect(screen.queryByRole('checkbox')).toBeNull();
    await user.click(
      screen.getByRole('radio', { name: label('classification_outcome', 'confirmed') }),
    );
    await user.selectOptions(
      screen.getByRole('combobox', { name: text('scr09.classify.reason_category') }),
      'procedure_gap',
    );
    const field = screen.getByRole<HTMLTextAreaElement>('textbox', { name: REASON_NAME });
    await user.type(field, REASON);
    await user.click(screen.getByRole('button', { name: text('scr09.classify.submit') }));
    await waitFor(() => {
      expect(field.getAttribute('aria-invalid')).toBe('true');
    }, WAIT);
    const notice = document.getElementById(
      field.getAttribute('aria-describedby')?.split(' ')[1] ?? '',
    );
    expect(notice?.getAttribute('data-code')).toBe('invalid_request');
    expect(notice?.querySelector('[data-part="message"]')?.textContent).toBe(
      label('loop_detail_code', 'loop_person_attribution_detected'),
    );
    expect(field.value).toBe(REASON);
    const category = screen.getByRole<HTMLSelectElement>('combobox', {
      name: text('scr09.classify.reason_category'),
    });
    expect(category.value).toBe('procedure_gap');
  });

  // --- VIG-359: aviso previo por estado y resolución de la cola en el historial ----------------

  const DETECTION = '0190a1b2-4444-7000-8000-000000000359';

  /** La parte `data-part` del formulario; falla (y `waitFor` reintenta) mientras no está. */
  function part(form: HTMLElement, name: string): HTMLElement {
    const found = form.querySelector<HTMLElement>(`[data-part="${name}"]`);
    if (found === null) throw new Error(`Falta la parte ${name} del formulario.`);
    return found;
  }

  function describedBy(form: HTMLElement): string[] {
    return (form.getAttribute('aria-describedby') ?? '').split(' ').filter(Boolean);
  }

  it('VIG-359: en revisión avisa antes de enviar y enlaza esa detección en la cola, sin 409', async () => {
    const { bodies } = loopServer([], 'in_review');
    server.use(
      http.get(`http://localhost/loop/findings/${FINDING}`, () =>
        HttpResponse.json(
          detail({
            lifecycle_state: 'in_review',
            subject_kind: 'detection',
            subject_id: DETECTION,
            classifications: [],
            classification_count: 0,
          }),
        ),
      ),
    );
    const { container } = await renderScreen('classify');
    await load();
    const form = screen.getByRole('form', { name: text('scr09.classify.form') });
    const note = await waitFor(() => part(form, 'in_review'), WAIT);
    expect(note.getAttribute('role')).toBe('note');
    expect(describedBy(form)).toContain(note.id);
    expect(note.querySelector('p')?.textContent).toBe(text('finding_journey.in_review'));
    const link = within(note).getByRole('link', { name: text('finding_journey.review_queue') });
    // La detección viaja en el estado de la navegación (lo comprueban el detalle y FindingActions).
    expect(link.getAttribute('href')).toBe('/review-queue');
    // El aviso llega antes de enviar nada: el servidor sigue siendo quien decide.
    expect(bodies).toHaveLength(0);
    expect(screen.getByRole('button', { name: text('scr09.classify.submit') })).toBeDefined();
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('VIG-359: confirmado en la cola (abierto sin clasificaciones) es una reclasificación que suspende el lazo', async () => {
    const { bodies } = loopServer([], 'open');
    await renderScreen('classify');
    const user = await load();
    const form = screen.getByRole('form', { name: text('scr09.classify.form') });
    const state = await waitFor(() => part(form, 'reclassification'), WAIT);
    expect(describedBy(form)).toContain(state.id);
    expect(state.querySelector('p')?.textContent).toBe(text('finding_journey.reclassification'));
    expect(state.querySelector('[data-part="suspends"]')?.textContent).toBe(
      text('scr09.classify.suspends'),
    );
    expect(form.querySelector('[data-part="in_review"]')).toBeNull();
    await user.click(
      screen.getByRole('radio', { name: label('classification_outcome', 'false_positive') }),
    );
    await user.selectOptions(
      screen.getByRole('combobox', { name: text('scr09.classify.reason_category') }),
      'reflection_or_glare',
    );
    await user.type(screen.getByRole('textbox', { name: REASON_NAME }), REASON);
    await user.click(screen.getByRole('checkbox', { name: text('scr09.classify.reinforced') }));
    await user.click(screen.getByRole('button', { name: text('scr09.classify.submit') }));
    await waitFor(() => {
      expect(bodies).toHaveLength(1);
    }, WAIT);
    expect(bodies[0]).toEqual({
      outcome: 'false_positive',
      reason_category: 'reflection_or_glare',
      reason_text: REASON,
      reinforced_reason: true,
    });
  });

  it('VIG-359: un lazo suspendido avisa de que confirmar lo reanuda', async () => {
    loopServer([classification(1), classification(2, 'false_positive')], RESUMING);
    await renderScreen('classify');
    await load();
    const form = screen.getByRole('form', { name: text('scr09.classify.form') });
    const resumes = await waitFor(() => part(form, 'resumes'), WAIT);
    expect(resumes.textContent).toBe(text('finding_journey.resumes'));
    expect(form.querySelector('[data-part="suspends"]')).toBeNull();
  });

  it('VIG-359: el historial muestra la resolución de la cola aparte de las clasificaciones', async () => {
    loopServer([], 'open');
    const resolution = {
      resolution_id: '0190a1b2-cccc-7000-8000-000000000011',
      record_id: '0190a1b2-cccc-7000-8000-000000000012',
      outcome: 'review_confirmed',
      reason_category: 'real_coexistence',
      reason_text: 'Coexistencia sintética confirmada en el clip de la detección revisada.',
      resolved_at: INSTANT,
      resolved_by: {
        user_id: '0190a1b2-8888-7000-8000-000000000011',
        display_name: 'Revisión sintética',
        role_in_use: 'coordinator_sst',
      },
    };
    server.use(
      http.get(`http://localhost/loop/findings/${FINDING}/classifications`, () =>
        HttpResponse.json({ ...history([]), review_resolutions: [resolution] }),
      ),
    );
    const { container } = await renderScreen('classify');
    await load();
    const historyRegion = screen.getByRole('region', { name: text('scr09.classify.history') });
    const section = within(historyRegion).getByRole('region', {
      name: text('finding_journey.resolution'),
    });
    const item = section.querySelector<HTMLElement>('[data-part="review_resolution"]');
    expect(item?.getAttribute('data-outcome')).toBe('review_confirmed');
    expect(item?.querySelector('strong')?.textContent).toBe(
      `${text('finding_journey.resolution_outcome')}: ${label('review_resolution_outcome', 'review_confirmed')}`,
    );
    expect(item?.querySelector('[data-part="reason_text"]')?.textContent).toBe(
      resolution.reason_text,
    );
    expect(item?.querySelector('[data-role-in-use]')?.getAttribute('data-role-in-use')).toBe(
      'coordinator_sst',
    );
    expect(historyRegion.querySelectorAll('[data-part="classification"]')).toHaveLength(0);
    expect(within(historyRegion).getByText(text('scr09.classify.history_empty'))).toBeDefined();
    expect(await axe(container)).toHaveNoViolations();
  });
});

describe('SCR-09 clasificar con la evidencia a la vista (VIG-363)', { timeout: 40_000 }, () => {
  const EVIDENCE = '0190a1b2-5555-7000-8000-000000000363';

  function serveEvidence() {
    const reads = { readUrl: 0 };
    server.use(
      http.get(`http://localhost/loop/findings/${FINDING}`, () =>
        HttpResponse.json(
          detail({
            lifecycle_state: 'received',
            classifications: [],
            classification_count: 0,
            records: [
              {
                record_id: '0190a1b2-6666-7000-8000-000000000363',
                record_type: 'finding',
                chain_sequence: 7,
                content_hash: 'b'.repeat(64),
                segment_index: 0,
                received_at: INSTANT,
                occurred_at: INSTANT,
                signals: [],
                clips: [
                  {
                    evidence_id: EVIDENCE,
                    clip_id: '0190a1b2-5555-7000-8000-000000000364',
                    camera_id: '0190a1b2-5555-7000-8000-000000000365',
                    segment: 'full',
                    media_kind: 'video',
                    content_type: 'video/mp4',
                    size_bytes: 1024,
                    sha256: 'c'.repeat(64),
                    duration_ms: 5000,
                    starts_at: INSTANT,
                    ends_at: INSTANT,
                    read_url: null,
                  },
                ],
                photos: [],
                process_context: null,
              },
            ],
          }),
        ),
      ),
      http.get(`http://localhost/loop/findings/${FINDING}/classifications`, () =>
        HttpResponse.json(history([])),
      ),
      http.post('http://localhost/evidence/:id/read-url', () => {
        reads.readUrl++;
        return HttpResponse.json({
          evidence_id: EVIDENCE,
          url: 'https://evidencia.example/clip-sintetico.mp4',
          expires_at: '2026-01-01T12:05:00.000Z',
        });
      }),
    );
    return reads;
  }

  async function consult(permissions: string[]) {
    const reads = serveEvidence();
    const rendered = await renderScreen('classify', { permissions });
    // La pantalla abre cargada (VIG-365): el resumen llega con la lectura de la apertura.
    await load();
    const summary = await screen.findByRole('region', { name: text('scr08.detail.summary') }, WAIT);
    return { ...rendered, reads, summary };
  }

  it('el resumen y el clip aparecen con el hallazgo consultado; la URL solo al pulsar', async () => {
    const { reads, summary, container } = await consult([
      'findings.read',
      'findings.classify',
      'evidence.read',
      'hierarchy.read',
    ]);
    expect([...summary.querySelectorAll('dt')].map((node) => node.textContent)).toEqual([
      text('scr08.labels.zone'),
      text('scr08.detail.family'),
      text('scr08.detail.tier'),
      text('scr08.detail.state'),
      text('scr08.detail.occurred_at'),
      text('scr08.detail.standard'),
    ]);
    // Los clips van en la galería (VIG-366, S3-16): un reproductor y, con uno solo, sin miniaturas.
    const clips = summary.querySelector<HTMLElement>('[data-part="clip_gallery"]');
    if (clips === null) throw new Error('El resumen no tiene clips.');
    const play = within(clips).getByRole('button', { name: text('media.clip.play') });
    // El resumen va antes del formulario de la clasificación.
    const form = await screen.findByRole('form', { name: text('scr09.classify.form') }, WAIT);
    expect(summary.compareDocumentPosition(form) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(reads.readUrl).toBe(0);
    await userEvent.setup().click(play);
    await waitFor(() => {
      expect(reads.readUrl).toBe(1);
    }, WAIT);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('sin evidence.read, el resumen sin clips ni petición de URL', async () => {
    const { reads, summary } = await consult([
      'findings.read',
      'findings.classify',
      'hierarchy.read',
    ]);
    expect(summary.querySelector('[data-part="clip_gallery"]')).toBeNull();
    expect(within(summary).queryByRole('button', { name: text('media.clip.play') })).toBeNull();
    expect(reads.readUrl).toBe(0);
  });
});

describe(
  'SCR-09 clasificar con las señales del episodio (TASK-587, O-2 paso a)',
  { timeout: 40_000 },
  () => {
    /** Dos tramos (llegan en desorden) y tres señales: una no válida y otra sin `read_at`. */
    function signalRecord(
      segment: number | null,
      signals: FindingDetail['records'][number]['signals'],
    ): FindingDetail['records'][number] {
      const tag = String(segment ?? 9);
      return {
        record_id: `0190a1b2-6666-7000-8000-00000000058${tag}`,
        record_type: 'finding',
        chain_sequence: 10 + (segment ?? 9),
        content_hash: tag.repeat(64),
        segment_index: segment,
        received_at: INSTANT,
        occurred_at: INSTANT,
        signals,
        clips: [],
        photos: [],
        process_context: null,
      };
    }

    function serveSignals(aggregated: boolean, records?: FindingDetail['records']) {
      const reads = { detail: 0, history: 0 };
      server.use(
        http.get(`http://localhost/loop/findings/${FINDING}`, () => {
          reads.detail++;
          return HttpResponse.json(
            detail({
              lifecycle_state: 'received',
              classifications: [],
              classification_count: 0,
              time_aggregated: aggregated,
              records: records ?? [
                signalRecord(1, [
                  {
                    signal_id: null,
                    role: 'start_command',
                    value: 'asserted',
                    valid: true,
                    read_at: null,
                    code: null,
                    description_es: null,
                  },
                ]),
                signalRecord(0, [
                  {
                    signal_id: '0190a1b2-7777-7000-8000-000000000587',
                    role: 'energy',
                    value: 'asserted',
                    valid: true,
                    read_at: aggregated ? '2026-01-01T12:00:00.000Z' : '2026-01-01T12:00:07.000Z',
                    code: null,
                    description_es: null,
                  },
                  {
                    signal_id: null,
                    role: 'guard',
                    value: 'deasserted',
                    valid: false,
                    read_at: aggregated ? '2026-01-01T12:00:00.000Z' : '2026-01-01T12:00:09.250Z',
                    code: null,
                    description_es: null,
                  },
                ]),
              ],
            }),
          );
        }),
        http.get(`http://localhost/loop/findings/${FINDING}/classifications`, () => {
          reads.history++;
          return HttpResponse.json(history([]));
        }),
      );
      return reads;
    }

    async function open(aggregated = false, records?: FindingDetail['records']) {
      const reads = serveSignals(aggregated, records);
      const rendered = await renderScreen('classify', {
        permissions: ['findings.read', 'findings.classify', 'hierarchy.read'],
      });
      await load();
      const section = await screen.findByRole(
        'region',
        { name: text('scr09.classify.signals') },
        WAIT,
      );
      await waitFor(() => {
        expect(reads.history).toBe(1);
        expect(rendered.cache.client.isFetching()).toBe(0);
      }, WAIT);
      return { ...rendered, reads, section };
    }

    function rows(section: HTMLElement): HTMLElement[] {
      return [...section.querySelectorAll<HTMLElement>('[data-part="signal"]')];
    }

    function part(row: Element, name: string): string | null {
      return row.querySelector(`[data-part="${name}"]`)?.textContent ?? null;
    }

    it('las tres señales con rol y valor etiquetados, la marca de no válida y la hora o su ausencia, en orden de tramo', async () => {
      const { section, container } = await open();
      const record = text('scr08.detail.record');
      expect([...section.querySelectorAll('h3')].map((node) => node.textContent)).toEqual([
        `${record} 1`,
        `${record} 2`,
      ]);
      const found = rows(section);
      expect(found.map((row) => [part(row, 'signal_role'), part(row, 'signal_value')])).toEqual([
        [label('signal_role', 'energy'), label('signal_value', 'asserted')],
        [label('signal_role', 'guard'), label('signal_value', 'deasserted')],
        [label('signal_role', 'start_command'), label('signal_value', 'asserted')],
      ]);
      expect(found.map((row) => part(row, 'signal_invalid'))).toEqual([
        null,
        text('signal_readings.invalid'),
        null,
      ]);
      expect(found.map((row) => part(row, 'signal_read_at_unavailable'))).toEqual([
        null,
        null,
        text('signal_readings.read_at_unavailable'),
      ]);
      // La hora de `read_at`, en la zona de la planta (America/Bogota), sin recalcular ni redondear.
      expect(
        found.map((row) => row.querySelector('time')?.getAttribute('dateTime') ?? null),
      ).toEqual(['2026-01-01T12:00:07.000Z', '2026-01-01T12:00:09.250Z', null]);
      expect(found.map((row) => row.querySelector('time')?.textContent ?? null)).toEqual([
        '01/01/2026, 07:00:07',
        '01/01/2026, 07:00:09',
        null,
      ]);
      expect(found.map((row) => part(row, 'zone'))).toEqual([
        '(America/Bogota, UTC-05:00)',
        '(America/Bogota, UTC-05:00)',
        null,
      ]);
      expect(found.map((row) => part(row, 'signal_aggregated'))).toEqual([null, null, null]);
      // Junto al resumen y antes de las tres salidas.
      const summary = screen.getByRole('region', { name: text('scr08.detail.summary') });
      const form = screen.getByRole('form', { name: text('scr09.classify.form') });
      expect(
        summary.compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
      expect(section.compareDocumentPosition(form) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(await axe(container)).toHaveNoViolations();
    });

    it('sin lectura nueva: el detalle se pide una sola vez, como antes', async () => {
      const { reads, section } = await open();
      expect(rows(section)).toHaveLength(3);
      // Una lectura de más llegaría después de pintar: se espera a que la red quede quieta.
      await new Promise((resolve) => {
        setTimeout(resolve, 200);
      });
      expect(reads).toEqual({ detail: 1, history: 1 });
    });

    it('en una zona unipersonal la hora es la agregada que da el servidor, marcada como tal', async () => {
      const { section } = await open(true);
      const found = rows(section);
      expect(
        found.map((row) => row.querySelector('time')?.getAttribute('dateTime') ?? null),
      ).toEqual(['2026-01-01T12:00:00.000Z', '2026-01-01T12:00:00.000Z', null]);
      expect(found.map((row) => part(row, 'signal_aggregated'))).toEqual([
        text('signal_readings.aggregated'),
        text('signal_readings.aggregated'),
        null,
      ]);
    });

    it('un hallazgo sin tramos lo dice, sin lista', async () => {
      const { section } = await open(false, []);
      expect(rows(section)).toHaveLength(0);
      expect(part(section, 'no_records')).toBe(text('scr09.classify.signals_none'));
    });

    it('un registro sin tramo va después de los tramos, con su nombre, y sin señales lo dice', async () => {
      const { section } = await open(false, [
        signalRecord(null, []),
        signalRecord(0, [
          {
            signal_id: null,
            role: 'energy',
            value: 'asserted',
            valid: true,
            read_at: INSTANT,
            code: null,
            description_es: null,
          },
        ]),
      ]);
      const record = text('scr08.detail.record');
      expect([...section.querySelectorAll('h3')].map((node) => node.textContent)).toEqual([
        `${record} 1`,
        record,
      ]);
      const groups = [...section.querySelectorAll('[data-part="signal_record"]')];
      expect(groups.map((group) => group.querySelectorAll('[data-part="signal"]').length)).toEqual([
        1, 0,
      ]);
      expect(groups.map((group) => part(group, 'no_signals'))).toEqual([
        null,
        text('signal_readings.none'),
      ]);
      expect(part(section, 'no_records')).toBeNull();
    });

    // --- TASK-596: valores de proceso del episodio --------------------------------------------

    /** Un tramo con señales y con el bloque de valores de proceso (o sin él). */
    function processRecord(
      context: FindingDetail['records'][number]['process_context'] = processContext(),
    ): FindingDetail['records'][number] {
      return {
        ...signalRecord(0, [
          {
            signal_id: null,
            role: 'energy',
            value: 'asserted',
            valid: true,
            read_at: INSTANT,
            code: 'JUMBO-POS',
            description_es: 'Jumbo en posición',
          },
        ]),
        process_context: context,
      };
    }

    function processSection(): HTMLElement {
      return screen.getByRole('region', { name: text('process_values.title') });
    }

    it('valores del proceso: línea analógica con la hora del servidor y estados, tras las señales y antes de las tres salidas', async () => {
      const { section, container } = await open(false, [processRecord()]);
      const values = processSection();
      expect(within(values).getByRole('heading', { level: 2 }).textContent).toBe(
        text('process_values.title'),
      );
      // Un solo tramo: sin subtítulo de tramo, que sería ruido.
      expect(values.querySelectorAll('h3')).toHaveLength(0);
      expect(analogParts(values)).toEqual([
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
      // La hora es `read_at` tal cual, en la zona de la planta; no el inicio del tramo más nada.
      expect(READ_AT).not.toBe(INSTANT);
      expect(values.querySelector('[data-part="process_at"] [data-part="zone"]')?.textContent).toBe(
        '(America/Bogota, UTC-05:00)',
      );
      expect(values.querySelector('[data-part="process_states"]')?.textContent).toBe(STATES_LINE);
      // La señal se lee por su nombre del catálogo; el rol queda como texto secundario.
      const signal = section.querySelector('[data-part="signal"]');
      expect(part(signal ?? section, 'signal_name')).toBe('Jumbo en posición');
      expect(part(signal ?? section, 'signal_role')).toBe(label('signal_role', 'energy'));
      const form = screen.getByRole('form', { name: text('scr09.classify.form') });
      expect(
        section.compareDocumentPosition(values) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
      expect(values.compareDocumentPosition(form) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
      expect(await axe(container)).toHaveNoViolations();
    });

    it('zona unipersonal: la hora de los valores es la agregada del servidor, marcada', async () => {
      const aggregatedAt = '2026-01-01T12:00:00.000Z';
      await open(true, [processRecord(processContext(aggregatedAt))]);
      const [speed] = analogParts(processSection());
      expect(speed?.at).toBe(aggregatedAt);
      expect(speed?.aggregated).toBe(text('process_values.aggregated'));
    });

    it('sin bloque de valores de proceso no hay sección', async () => {
      await open(false, [processRecord(null)]);
      expect(screen.queryByRole('region', { name: text('process_values.title') })).toBeNull();
      expect(document.querySelector('[data-part="process_values"]')).toBeNull();
    });

    it('sin lectura nueva: con valores de proceso, las mismas peticiones que sin ellos', async () => {
      const before = requestsSeen();
      const plain = await open(false, [processRecord(null)]);
      const baseline = before.sorted();
      plain.unmount();
      const after = requestsSeen();
      const withValues = await open(false, [processRecord()]);
      expect(processSection()).toBeDefined();
      await new Promise((resolve) => {
        setTimeout(resolve, 200);
      });
      expect(after.sorted()).toEqual(baseline);
      // Y lo de siempre, nombrado: una lectura que se hiciera con o sin bloque también caería aquí.
      expect(baseline).toEqual([
        'GET /hierarchy',
        `GET /loop/findings/${FINDING}`,
        `GET /loop/findings/${FINDING}/classifications`,
      ]);
      expect(withValues.reads).toEqual({ detail: 1, history: 1 });
    });
  },
);
