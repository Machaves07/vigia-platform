/**
 * A-141 · La observación en cuatro pasos: acción, evidencia, cierre y firma, y reapertura. Todo lo
 * que se registra es irreversible: cada envío se prueba con doble clic, red lenta, respuesta perdida,
 * irse y volver, y otra persona que se adelanta. Cada garantía lleva el nombre de su mutación.
 */
import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { axe } from 'vitest-axe';

import { fill } from '@/pages/scr13/metrics/format';
import { stateName } from '@/pages/scr13/metrics/marks';
import { text } from '@/texts';
import { changeDateTime } from '../../support/dateFields';
import { findingId, MEASURED_DAY, type Seen } from '../../support/measured';
import { USER_B } from '../../support/session';
import { fakeLoop } from '../scr11/support';
import { ACTION_BODY, ASSIGNEES, EVIDENCE_BODY } from './loop_server';
import {
  beat,
  COORDINATOR,
  gate,
  LICENSE,
  need,
  one,
  part,
  press,
  ready,
  respond,
  reviewing,
  scene,
  search,
  SENTENCE,
  shown,
  submit,
  textarea,
  title,
  ZONE_DAY,
  type Scene,
  type View,
} from './review_support';
import { WAIT, ZONE } from './support';

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});

const ID = findingId(2);
const DONE = 'Se escribió el paso a paso y se probó con la máquina detenida.';
const step = (view: View, name: string) => one(view, `button[data-step="${name}"]`);
const status = (view: View, name: string) => step(view, name).dataset.status;
const pressed = (view: View, selector: string) =>
  one(view, selector).getAttribute('aria-pressed') === 'true';
const picker = (view: View) => one(view, 'select[name="assignee_user_id"]') as HTMLSelectElement;

/** Espera a que lleguen las personas que pueden responder. */
async function people(view: View) {
  await waitFor(() => {
    expect([...picker(view).options].map((option) => option.value)).toContain(ASSIGNEES[1].user_id);
  }, WAIT);
}

async function fillAction(view: View) {
  fireEvent.click(one(view, '[data-action-type="process"]'));
  fireEvent.click(need(part(view, 'suggestion')));
  await waitFor(() => {
    fireEvent.click(one(view, '[data-days="15"]'));
  }, WAIT);
  await people(view);
  fireEvent.change(picker(view), { target: { value: ASSIGNEES[1].user_id } });
}
function fillEvidence(view: View) {
  fireEvent.change(textarea(view), { target: { value: DONE } });
  fireEvent.change(one(view, 'input[name="performed_by_role"]'), {
    target: { value: 'Mantenimiento' },
  });
}

type Loop = View['loop'];
interface Flow {
  readonly kind: 'action' | 'evidence' | 'closure' | 'reopening';
  /** Lo que ya tiene la observación al abrirla. */
  readonly before: (loop: Loop) => void;
  readonly open?: (view: View) => void;
  readonly write: (view: View) => Promise<void> | void;
  /** Otra persona se adelanta mientras se escribe. */
  readonly rival: (loop: Loop) => void;
  /** Lo que escribió la persona. */
  readonly written: string;
}
const acted = (loop: Loop) => loop.assign(ID, ACTION_BODY, USER_B);
const proven = (loop: Loop) => {
  acted(loop);
  loop.prove(ID, EVIDENCE_BODY, USER_B);
};
const CLOSURE = { closure_description: EVIDENCE_BODY.description, professional_license: 'OTRA' };
const FLOWS: readonly Flow[] = [
  {
    kind: 'action',
    before: () => undefined,
    write: fillAction,
    rival: acted,
    written: text('scr13_steps.action.process_suggestion'),
  },
  {
    kind: 'evidence',
    before: acted,
    write: fillEvidence,
    rival: (loop) => {
      loop.prove(ID, EVIDENCE_BODY, USER_B);
      loop.close(ID, CLOSURE, USER_B);
    },
    written: DONE,
  },
  {
    kind: 'closure',
    before: proven,
    write: (view) => {
      fireEvent.change(textarea(view), { target: { value: DONE } });
    },
    rival: (loop) => loop.close(ID, CLOSURE, USER_B),
    written: DONE,
  },
  {
    kind: 'reopening',
    before: (loop) => {
      proven(loop);
      loop.close(ID, CLOSURE, USER_B);
    },
    open: (view) => {
      fireEvent.click(need(part(view, 'reopen')));
    },
    write: async (view) => {
      fireEvent.change(one(view, 'textarea[name="reason_text"]'), { target: { value: SENTENCE } });
      await fillAction(view);
    },
    rival: (loop) => loop.assign(ID, ACTION_BODY, USER_B),
    written: SENTENCE,
  },
];

async function start(flow: Flow, options: Scene = {}) {
  const view = await scene({ route: reviewing(2), before: flow.before, ...options });
  await ready(view, 2);
  await waitFor(() => {
    expect(part(view, 'panel')?.querySelector('[data-text-key="screen_state.loading"]')).toBeNull();
    expect(
      view.container.querySelector('[data-part="panel"] :is(form, [data-part="reopen"])'),
    ).not.toBeNull();
  }, WAIT);
  flow.open?.(view);
  return view;
}
const sent = (view: View, flow: Flow) => view.loop.sentOf(flow.kind);
const landed = async (view: View, flow: Flow) => {
  await waitFor(() => {
    expect(part(view, 'registered')?.dataset.kind).toBe(flow.kind);
  }, WAIT);
};

describe.each(FLOWS)('Lo que no se deshace · $kind', { timeout: 60_000 }, (flow) => {
  it('m_doble_envio: un doble clic, o Intro repetido, registra una vez', async () => {
    const view = await start(flow);
    await flow.write(view);
    const button = submit(view);
    // Los dos clics llegan antes de que el botón se deshabilite.
    act(() => {
      button.click();
      button.click();
      button.closest('form')?.requestSubmit();
    });
    await landed(view, flow);
    expect(sent(view, flow)).toHaveLength(1);
    expect(part(view, 'unsaved')).toBeNull();
  });

  it.each(['network', 'timeout', 502] as const)(
    'm_perdida (%s): registrada y sin respuesta, no dice que no quedó ni deja repetirla',
    async (how) => {
      const view = await start(flow);
      await flow.write(view);
      const net = gate();
      view.held.details = net.wait;
      view.held.records = net.wait;
      view.lost.how = how;
      fireEvent.click(submit(view));
      await waitFor(() => {
        expect(sent(view, flow)).toHaveLength(1);
      }, WAIT);
      if (how === 'timeout')
        act(() => {
          view.clock.advance(30_000);
        });
      const doubt = await shown(view, 'doubt');
      expect(doubt.textContent).toContain(text('scr09.classify.doubt.checking'));
      expect(part(view, 'send_failed')).toBeNull();
      expect(submit(view).matches(':disabled')).toBe(true);
      fireEvent.submit(need(submit(view).closest('form')));
      net.open();
      await landed(view, flow);
      expect(sent(view, flow)).toHaveLength(1);
      expect(part(view, 'doubt')).toBeNull();
      expect(part(view, 'unsaved')).toBeNull();
    },
  );

  it('m_no_quedo: comprobado que no quedó, lo dice, lo escrito sigue y se puede registrar', async () => {
    const view = await start(flow);
    await flow.write(view);
    Object.assign(view.lost, { how: 'network', recorded: false });
    fireEvent.click(submit(view));
    await shown(view, 'send_failed');
    expect(part(view, 'panel')?.textContent).not.toContain(
      text('scr09.classify.doubt.entry_network'),
    );
    expect(one(view, '[data-part="panel"] textarea')).toHaveProperty('value', flow.written);
    view.lost.how = null;
    fireEvent.click(submit(view));
    await landed(view, flow);
    expect(sent(view, flow)).toHaveLength(2);
  });

  it('m_a_ciegas: si tampoco se puede comprobar, ofrece comprobar y no reenviar', async () => {
    const view = await start(flow);
    await flow.write(view);
    view.lost.how = 504;
    Object.assign(view.down, { detail: true, records: true });
    fireEvent.click(submit(view));
    const again = await shown(view, 'check_again');
    expect(part(view, 'doubt')?.textContent).toContain(text('scr09.classify.doubt.unchecked'));
    expect(submit(view).matches(':disabled')).toBe(true);
    expect(await axe(view.container)).toHaveNoViolations();
    Object.assign(view.down, { detail: false, records: false });
    fireEvent.click(again);
    await landed(view, flow);
    expect(sent(view, flow)).toHaveLength(1);
  });

  it('m_irse_y_volver: con el envío en camino, al volver sigue bloqueado y sale uno solo', async () => {
    const view = await start(flow);
    await flow.write(view);
    const net = gate();
    view.held.posts = net.wait;
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(sent(view, flow)).toHaveLength(1);
    }, WAIT);
    press(view, 'ArrowLeft');
    await ready(view, 1);
    expect(part(view, 'unsaved')).toBeNull();
    press(view, 'ArrowRight');
    await ready(view, 2);
    await waitFor(() => {
      expect(
        view.container.querySelector('[data-part="panel"] :is(form, [data-part="reopen"])'),
      ).not.toBeNull();
    }, WAIT);
    flow.open?.(view);
    expect(submit(view).textContent).toBe(text('scr13_review.sending.button'));
    fireEvent.click(submit(view));
    fireEvent.submit(need(submit(view).closest('form')));
    net.open();
    await landed(view, flow);
    expect(sent(view, flow)).toHaveLength(1);
    expect(search().get('ver')).toBe(ID);
    await waitFor(() => {
      expect(part(view, 'doubt')).toBeNull();
      expect(view.cache.client.isFetching()).toBe(0);
    }, WAIT);
  });

  it('m_se_adelantan: si otra persona se adelantó, se dice, se recarga y lo escrito no se pierde', async () => {
    const view = await start(flow);
    await flow.write(view);
    flow.rival(view.loop);
    fireEvent.click(submit(view));
    const clash = await shown(view, 'clash');
    expect(clash.textContent).toContain(text('scr13_steps.clash'));
    expect(clash.textContent).toContain(flow.written);
    expect(sent(view, flow)).toHaveLength(1);
    expect(part(view, 'send_failed')).toBeNull();
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_borrador: saltar, volver o irse a otra pantalla no pierde lo escrito', async () => {
    const view = await start(flow);
    await flow.write(view);
    press(view, 'Escape');
    await shown(view, 'observations');
    const note = need(part(view, 'unsaved'));
    expect(note.textContent).toContain(fill('scr13_review.unsaved', { time: '05:00' }));
    fireEvent.click(need(note.querySelector('a')));
    await ready(view, 2);
    await waitFor(() => {
      expect(
        view.container.querySelector('[data-part="panel"] :is(form, [data-part="reopen"])'),
      ).not.toBeNull();
    }, WAIT);
    flow.open?.(view);
    expect(one(view, '[data-part="panel"] textarea')).toHaveProperty('value', flow.written);
    expect([localStorage.length, sessionStorage.length]).toEqual([0, 0]);
    expect(view.loop.posted).toEqual([]);
  });

  it('cabe en axe', async () => {
    const view = await start(flow);
    await flow.write(view);
    expect(await axe(view.container)).toHaveNoViolations();
  });
});

describe('Los pasos', { timeout: 60_000 }, () => {
  const open = (view: View) =>
    ['answer', 'action', 'evidence', 'closure'].filter(
      (name) => !step(view, name).matches(':disabled'),
    );

  it('m_paso_adelantado: solo se abre el que toca o uno ya hecho', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    expect(open(view)).toEqual(['answer']);
    expect(status(view, 'action')).toBe('after_confirming');
    press(view, 'ArrowRight');
    await ready(view, 2);
    expect(open(view)).toEqual(['answer', 'action']);
    expect(step(view, 'action').getAttribute('aria-current')).toBe('step');
    press(view, 'ArrowLeft');
    await ready(view, 1);
    press(view, 'ArrowLeft');
    await ready(view, 0);
    // Una falsa alarma no necesita nada más.
    expect(open(view)).toEqual(['answer']);
    expect(status(view, 'closure')).toBe('not_needed');
  });

  it('m_salta: abrir otro paso no mueve la pantalla ni pierde el foco', async () => {
    const moves: unknown[] = [];
    const view = await scene({ route: reviewing(2), before: proven });
    await ready(view, 2);
    await waitFor(() => {
      expect(status(view, 'evidence')).toBe('recorded');
    }, WAIT);
    Element.prototype.scrollIntoView = (...args) => {
      moves.push(args);
    };
    for (const name of ['evidence', 'action', 'answer', 'closure']) {
      step(view, name).focus();
      fireEvent.click(step(view, name));
      expect(document.activeElement).toBe(step(view, name));
      expect(part(view, 'panel')?.dataset.step).toBe(name);
    }
    expect(moves).toEqual([]);
  });

  it('recorre los cuatro: acción, evidencia y firma, con una sola lectura del detalle por apertura', async () => {
    const view = await scene({ route: reviewing(2) });
    await ready(view, 2);
    await fillAction(view);
    fireEvent.click(submit(view));
    // Era la única sin acción de ese día: se vuelve a él, a su fila.
    await shown(view, 'observations');
    expect((await shown(view, 'registered')).textContent).toContain(
      fill('scr13_steps.done.action', { where: fill('scr13_steps.done.where', { time: '05:00' }) }),
    );
    // El plazo, por su último día: la medianoche que da el servidor ya es del siguiente.
    expect(part(view, 'done_due')?.textContent).toContain('24/03/2026');
    fireEvent.click(need(part(view, 'change_answer')));
    await ready(view, 2);
    await shown(view, 'attachments').catch(() => null);
    expect(title(view)).toBe(text('scr13_steps.evidence.title_todo'));
    fillEvidence(view);
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(title(view)).toBe(text('scr13_steps.closure.title_todo'));
    }, WAIT);
    expect(document.activeElement).toBe(part(view, 'panel'));
    // La evidencia no cambia el hallazgo: el detalle no se vuelve a pedir.
    expect(view.asked.detail).toEqual([ID, ID]);
    // El cierre viene escrito con lo que dice la evidencia, a la vista.
    expect(textarea(view).value).toBe(DONE);
    fireEvent.click(submit(view));
    await shown(view, 'observations');
    expect(part(view, 'registered')?.dataset.kind).toBe('closure');
    expect(view.loop.posted.map(({ kind }) => kind)).toEqual(['action', 'evidence', 'closure']);
    expect(view.loop.sentOf('closure')[0]?.body).toEqual({
      closure_description: DONE,
      verification_note: null,
      professional_license: LICENSE,
    });
    expect(one(view, '[data-index="2"]').dataset.state).toBe('confirmed');
  });
});

describe('Paso 2 · la acción', { timeout: 60_000 }, () => {
  it('m_fila_que_miente: en el día, la confirmada sin acción la ofrece a quien puede comprometerla', async () => {
    const says = async (permissions: readonly string[]) => {
      const view = await scene({ route: ZONE_DAY, permissions });
      await shown(view, 'observations');
      const said = one(view, '[data-index="2"] [data-strong]').firstChild?.textContent;
      view.unmount();
      return said;
    };
    expect(await says(COORDINATOR)).toBe(text('scr13_steps.to_action'));
    expect(await says(COORDINATOR.filter((key) => key !== 'actions.manage'))).toBe(
      text('scr13_day.list.adjust'),
    );
  });

  it('m_elegido_solo: el plazo y quién responde no vienen elegidos, y su aviso se va al elegirlos', async () => {
    const view = await scene({ route: reviewing(2) });
    await ready(view, 2);
    fireEvent.click(one(view, '[data-action-type="engineering"]'));
    await people(view);
    expect(picker(view).value).toBe('');
    expect(view.container.querySelector('[data-days][aria-pressed="true"]')).toBeNull();
    fireEvent.click(need(part(view, 'suggestion')));
    fireEvent.click(submit(view));
    expect(part(view, 'missing_days')?.textContent).toBe(text('scr13_steps.action.missing_days'));
    expect(part(view, 'missing_assignee')).not.toBeNull();
    fireEvent.click(one(view, '[data-days="15"]'));
    expect(part(view, 'missing_days')).toBeNull();
    fireEvent.change(picker(view), { target: { value: ASSIGNEES[0].user_id } });
    expect(part(view, 'missing_assignee')).toBeNull();
    await beat();
    expect(view.loop.posted).toEqual([]);
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.loop.sentOf('action')[0]?.body).toEqual({
        action_type: 'engineering',
        action_description: text('scr13_steps.action.engineering_suggestion'),
        expected_outcome: null,
        assignee_user_id: ASSIGNEES[0].user_id,
        deadline_days: 15,
      });
    }, WAIT);
  });

  it('m_dias_naturales: el plazo son días hábiles de la planta y se ve su último día antes', async () => {
    const view = await scene({ route: reviewing(2) });
    await ready(view, 2);
    fireEvent.click(one(view, '[data-action-type="process"]'));
    // Los de siempre dentro de los límites de la planta (5 a 45).
    await waitFor(() => {
      expect(
        [...view.container.querySelectorAll<HTMLElement>('[data-days]')].map(
          (each) => each.dataset.days,
        ),
      ).toEqual(['7', '15', '30']);
    }, WAIT);
    fireEvent.click(one(view, '[data-days="15"]'));
    // Desde el miércoles 11 de marzo, sin fines de semana ni el festivo del 23.
    expect(part(view, 'due')?.textContent).toBe(
      fill('scr13_steps.action.due', { amount: '15 días hábiles', day: 'jueves 2 de abril' }),
    );
  });

  it('m_accion_sola: «Usar esa acción» copia la última de la zona, y se registra aparte', async () => {
    const view = await scene({
      route: reviewing(2),
      before: (loop) => {
        loop.assign(findingId(6), ACTION_BODY, USER_B);
        loop.close(findingId(6), CLOSURE, USER_B);
      },
    });
    await ready(view, 2);
    const offer = await shown(view, 'last_action');
    expect(offer.textContent).toContain(ACTION_BODY.action_description);
    expect(view.loop.asked.lastAction).toBe(1);
    expect(view.container.querySelector('textarea')).toBeNull();
    fireEvent.click(need(part(view, 'use_last_action')));
    expect(textarea(view).value).toBe(ACTION_BODY.action_description);
    expect(pressed(view, '[data-action-type="engineering"]')).toBe(true);
    expect(pressed(view, '[data-days="30"]')).toBe(true);
    await people(view);
    expect(picker(view).value).toBe(ACTION_BODY.assignee_user_id);
    expect(view.loop.posted).toEqual([]);
    expect(part(view, 'last_action')).toBeNull();
  });

  it('m_17_sin_accion: las 17 seguidas, una por una, con la última comprometida a mano', async () => {
    const seen: readonly Seen[] = Array.from({ length: 17 }, (_, n) => ({
      at: 60 + n * 45,
      state: 'confirmed',
      seconds: 5 + n,
    }));
    const view = await scene({ route: ZONE_DAY, seen });
    await shown(view, 'observations');
    fireEvent.click(need(part(view, 'act')));
    for (let n = 0; n < 17; n += 1) {
      await ready(view, n);
      expect(part(view, 'left')?.dataset.value).toBe(String(17 - n));
      if (n === 0) await fillAction(view);
      else {
        // La de la sesión: no hay que volver a pedir la de la zona.
        fireEvent.click(await shown(view, 'use_last_action'));
        await people(view);
      }
      expect(submit(view).textContent).toBe(
        text(n < 16 ? 'scr13_steps.action.next' : 'scr13_steps.action.submit'),
      );
      fireEvent.click(submit(view));
      await waitFor(() => {
        expect(view.loop.sentOf('action')).toHaveLength(n + 1);
      }, WAIT);
    }
    await shown(view, 'observations');
    const ids = view.loop.sentOf('action').map(({ id }) => id);
    expect(new Set(ids).size).toBe(17);
    // Una lectura por apertura y ninguna por adelantado.
    expect(view.asked.detail).toEqual(ids);
    expect(view.loop.asked.lastAction).toBe(1);
  });

  it.each([
    ['loop_action_on_person_forbidden', 'textarea'],
    ['loop_deadline_out_of_range', '[data-days="15"]'],
  ])(
    'un rechazo del servidor (%s) va junto a su campo y se va al corregirlo',
    async (code, field) => {
      const view = await scene({ route: reviewing(2) });
      await ready(view, 2);
      await fillAction(view);
      Object.assign(view.refuse, { code, status: 400 });
      fireEvent.click(submit(view));
      const notice = await waitFor(() => {
        const found = [...view.container.querySelectorAll('[data-part="fields"] [role="alert"]')];
        expect(found).toHaveLength(1);
        return need(found[0]);
      }, WAIT);
      expect(notice.closest('div')).not.toBeNull();
      if (field === 'textarea')
        fireEvent.change(textarea(view), { target: { value: `${textarea(view).value} Más.` } });
      else fireEvent.click(one(view, '[data-days="30"]'));
      expect(view.container.querySelector('[data-part="fields"] [role="alert"]')).toBeNull();
      expect(part(view, 'clash')).toBeNull();
    },
  );

  it('sin actions.manage, el paso se ve pero no se registra', async () => {
    const view = await scene({
      route: reviewing(2),
      permissions: COORDINATOR.filter((key) => key !== 'actions.manage'),
    });
    await ready(view, 2);
    expect(part(view, 'not_yours')).not.toBeNull();
    expect(view.container.querySelector('[data-part="panel"] form')).toBeNull();
  });
});

describe('Cambiar una confirmada con acción', { timeout: 60_000 }, () => {
  it('m_pausa_muda: avisa antes, la acción se ve en pausa y al confirmar otra vez se retoma', async () => {
    const view = await scene({ route: reviewing(2), before: acted });
    await ready(view, 2);
    fireEvent.click(step(view, 'answer'));
    fireEvent.click(need(part(view, 'change')));
    expect(part(view, 'suspends')?.textContent).toBe(text('scr13_steps.answer.pauses'));
    respond(view, 'false_positive', 2);
    fireEvent.click(one(view, 'input[name="reinforced_reason"]'));
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(status(view, 'action')).toBe('paused');
    }, WAIT);
    fireEvent.click(step(view, 'action'));
    expect(part(view, 'paused')?.textContent).toBe(text('scr13_steps.action.paused'));
    expect(part(view, 'action_read')?.textContent).toContain(ACTION_BODY.action_description);
    fireEvent.click(step(view, 'answer'));
    fireEvent.click(need(part(view, 'change')));
    expect(part(view, 'resumes')?.textContent).toBe(text('scr13_steps.answer.resumes'));
    respond(view);
    fireEvent.click(one(view, 'input[name="reinforced_reason"]'));
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(status(view, 'action')).toBe('committed');
      expect(status(view, 'evidence')).toBe('todo');
    }, WAIT);
    expect(view.loop.sentOf('action')).toEqual([]);
  });
});

describe('Paso 3 · la evidencia', { timeout: 60_000 }, () => {
  it('m_fecha_futura: lo que falta se dice junto a su campo, y una fecha futura, en vivo', async () => {
    const view = await scene({ route: reviewing(2), before: acted });
    await ready(view, 2);
    fireEvent.click(await waitFor(() => submit(view), WAIT));
    expect(part(view, 'missing_role')).not.toBeNull();
    expect(part(view, 'local_error')).not.toBeNull();
    fillEvidence(view);
    expect(part(view, 'missing_role')).toBeNull();
    expect(part(view, 'local_error')).toBeNull();
    changeDateTime(one(view, 'input[inputmode="numeric"]'), '2026-03-12T10:00');
    expect(part(view, 'future')).not.toBeNull();
    fireEvent.click(submit(view));
    await beat();
    expect(view.loop.posted).toEqual([]);
    changeDateTime(one(view, 'input[inputmode="numeric"]'), '2026-03-11T09:30');
    expect(part(view, 'future')).toBeNull();
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.loop.sentOf('evidence')[0]?.body).toEqual({
        description: DONE,
        performed_at: '2026-03-11T14:30:00.000Z',
        performed_by_role: 'Mantenimiento',
        verification_note: null,
        attachments: [],
      });
    }, WAIT);
  });

  it('m_evidencia_otra_vez: registrada, pasa a la firma aunque el expediente no se pueda releer', async () => {
    const view = await scene({ route: reviewing(2), before: acted });
    await ready(view, 2);
    await waitFor(() => submit(view), WAIT);
    fillEvidence(view);
    view.down.records = true;
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(title(view)).toBe(text('scr13_steps.closure.title_todo'));
    }, WAIT);
    expect(status(view, 'evidence')).toBe('recorded');
    fireEvent.click(step(view, 'evidence'));
    expect(view.container.querySelector('[data-part="panel"] form')).toBeNull();
    expect(part(view, 'evidence_read')?.textContent).toContain(DONE);
    expect(view.loop.sentOf('evidence')).toHaveLength(1);
  });

  it('m_foto_sin_declarar: una foto elegida y sin declarar no deja registrar, o se quita', async () => {
    const view = await scene({ route: reviewing(2), before: acted });
    await ready(view, 2);
    await waitFor(() => submit(view), WAIT);
    fillEvidence(view);
    fireEvent.change(one(view, 'input[type="file"]'), {
      target: { files: [new File(['abc'], 'mejora.png', { type: 'image/png' })] },
    });
    fireEvent.click(submit(view));
    expect(part(view, 'undeclared_photo')).not.toBeNull();
    await beat();
    expect(view.loop.posted).toEqual([]);
    fireEvent.click(need(part(view, 'remove_chosen')));
    expect(part(view, 'undeclared_photo')).toBeNull();
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.loop.sentOf('evidence')).toHaveLength(1);
    }, WAIT);
  });

  it('m_sin_politica: sin la política de la planta dice por qué y no ofrece el formulario', async () => {
    const view = await scene({ route: reviewing(2), before: acted, policy: false });
    await ready(view, 2);
    fireEvent.click(await shown(view, 'cannot_close_open'));
    expect((await shown(view, 'no_policy')).textContent).toContain(
      text('scr13_steps.cannot_close.no_policy'),
    );
    expect(view.container.querySelector('[data-part="cannot_close"] textarea')).toBeNull();
    fireEvent.click(need(part(view, 'back_to_evidence')));
    expect(title(view)).toBe(text('scr13_steps.evidence.title_todo'));
  });

  it('con la política, la declaración de siempre, con su medida y su fecha', async () => {
    const view = await scene({ route: reviewing(2), before: acted });
    await ready(view, 2);
    fireEvent.click(await shown(view, 'cannot_close_open'));
    await waitFor(() => {
      expect(view.container.querySelector('[data-part="cannot_close"] textarea')).not.toBeNull();
    }, WAIT);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_expediente_mudo: si el expediente no llega, lo dice y no da la evidencia por hecha', async () => {
    const view = await scene({
      route: reviewing(2),
      before: proven,
      down: { records: true },
    });
    await waitFor(() => {
      expect(part(view, 'panel')?.querySelector('button')).not.toBeNull();
      expect(status(view, 'evidence')).toBe('unknown');
    }, WAIT);
    expect(step(view, 'closure').matches(':disabled')).toBe(true);
    expect(view.container.querySelector('[data-part="panel"] form')).toBeNull();
  });
});

describe('Paso 4 · cierre y firma', { timeout: 60_000 }, () => {
  it('m_licencia_escrita: la licencia es la del perfil; sin ella no se firma y dice cómo tenerla', async () => {
    const view = await scene({ route: reviewing(2), before: proven, license: null });
    await ready(view, 2);
    await waitFor(() => {
      expect(title(view)).toBe(text('scr13_steps.closure.title_todo'));
    }, WAIT);
    expect(view.container.querySelector('[data-part="panel"] input')).toBeNull();
    fireEvent.click(submit(view));
    expect(part(view, 'no_license')?.getAttribute('role')).toBe('alert');
    expect(part(view, 'no_license')?.textContent).toBe(
      text('components_forms.signature.guide_license_missing'),
    );
    await beat();
    expect(view.loop.posted).toEqual([]);
  });

  it('m_duda_sin_rastro: firmada sin tocar el texto y en duda, fuera de ella se sigue diciendo', async () => {
    const view = await scene({ route: reviewing(2), before: proven });
    await ready(view, 2);
    await waitFor(() => submit(view), WAIT);
    view.lost.how = 'network';
    Object.assign(view.down, { records: true });
    fireEvent.click(submit(view));
    await shown(view, 'check_again');
    press(view, 'Escape');
    await shown(view, 'observations');
    expect(part(view, 'doubtful')?.textContent).toContain(
      fill('scr13_review.doubtful', { time: '05:00' }),
    );
    expect(part(view, 'unsaved')).toBeNull();
    Object.assign(view.down, { records: false });
    fireEvent.click(need(part(view, 'doubtful')?.querySelector('a')));
    await waitFor(() => {
      expect(part(view, 'registered')?.dataset.kind).toBe('closure');
    }, WAIT);
    expect(view.loop.sentOf('closure')).toHaveLength(1);
  });

  it('sin findings.close_and_sign, el resumen no ofrece firmar', async () => {
    const view = await scene({
      route: reviewing(2),
      before: proven,
      permissions: COORDINATOR.filter((key) => key !== 'findings.close_and_sign'),
    });
    await ready(view, 2);
    expect(await shown(view, 'not_yours')).not.toBeNull();
  });

  it('reabierta con una acción nueva, conserva el cierre y vuelve al paso de la evidencia', async () => {
    const flow = need(FLOWS[3]);
    const view = await start(flow);
    await flow.write(view);
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(title(view)).toBe(text('scr13_steps.evidence.title_todo'));
    }, WAIT);
    expect(view.loop.sentOf('reopening')[0]?.body).toMatchObject({
      reason_text: SENTENCE,
      action_type: 'process',
      deadline_days: 15,
    });
    expect(view.loop.records.filter((each) => each.record_type === 'closure')).toHaveLength(1);
    // La evidencia del cierre anterior era de la otra acción.
    expect(status(view, 'evidence')).toBe('todo');
  });
});

describe('De dónde se abre', { timeout: 60_000 }, () => {
  const OTHER_DAY = '2026-03-09';
  const stop = (id: number, day = MEASURED_DAY) => ({ id: findingId(id), zoneId: ZONE, day });

  it('m_vuelve_a_metricas: desde Pendientes, «volver a…» lo dice y lleva allí, y la cola es la suya', async () => {
    const view = await scene({
      route: reviewing(4),
      state: {
        origin: {
          from: 'pending',
          queue: { kind: 'pending', stops: [stop(4), stop(1), stop(3, OTHER_DAY)] },
        },
      },
    });
    await ready(view, 4);
    expect(part(view, 'back')?.textContent).toContain(text('coordinator.menu.pending'));
    expect(part(view, 'left')?.dataset.value).toBe('3');
    respond(view);
    fireEvent.click(submit(view));
    // El orden es el de la cola, no el del día.
    await ready(view, 1);
    expect(part(view, 'left')?.dataset.value).toBe('2');
    fireEvent.click(need(part(view, 'skip')));
    await ready(view, 3);
    expect(search().get('d')).toBe(OTHER_DAY);
    expect(part(view, 'left')?.dataset.value).toBe('2');
    fireEvent.click(need(part(view, 'back')));
    await screen.findByTestId('elsewhere');
    expect(screen.getByTestId('where').textContent).toBe('/pending');
  });

  it('un origen que no se entiende no cuenta: se vuelve al día', async () => {
    const view = await scene({ route: reviewing(1), state: { origin: { from: 'otro' } } });
    await ready(view, 1);
    expect(part(view, 'back')?.textContent).toContain('Zona sintética 1');
    fireEvent.click(need(part(view, 'back')));
    await shown(view, 'observations');
  });
});

describe('«Es lo mismo»', { timeout: 60_000 }, () => {
  const NEAR: readonly Seen[] = [
    { at: 470, state: 'confirmed', seconds: 10 },
    { at: 485, state: 'false_alarm', seconds: 10 },
    { at: 500, state: 'pending', seconds: 12 },
    { at: 521, state: 'pending', seconds: 12 },
  ];

  it('m_se_aplica_sola: ofrece la última de los 20 min de antes; pulsarla escribe, no registra', async () => {
    const view = await scene({ route: reviewing(2), seen: NEAR });
    await ready(view, 2);
    const offer = need(part(view, 'same_as'));
    expect(offer.textContent).toContain('15 min antes hubo otra');
    expect(offer.textContent).toContain(stateName('false_alarm'));
    // Lo que se respondió allí no se pide hasta que la persona lo quiere.
    expect(view.asked.detail).toEqual([findingId(2)]);
    expect(view.container.querySelector('textarea')).toBeNull();
    fireEvent.click(need(part(view, 'same')));
    await waitFor(() => {
      expect(textarea(view).value).toBe('Motivo sintético número 1 con detalle suficiente');
    }, WAIT);
    expect(view.asked.detail).toEqual([findingId(2), findingId(1)]);
    expect(pressed(view, '[data-answer="false_positive"]')).toBe(true);
    expect(view.posted).toEqual([]);
    fireEvent.click(submit(view));
    await ready(view, 3);
    expect(view.posted[0]?.body).toMatchObject({
      outcome: 'false_positive',
      reason_category: 'reflection_or_glare',
    });
    // La siguiente está a 21 minutos de la recién respondida: no se ofrece.
    expect(part(view, 'same_as')).toBeNull();
  });

  it('m_pide_lo_que_sabe: la respondida en esta sesión no se vuelve a pedir', async () => {
    const seen = NEAR.map((each, n) => (n === 3 ? { ...each, at: 510 } : each));
    const view = await scene({ route: reviewing(2), seen });
    await ready(view, 2);
    respond(view);
    fireEvent.click(submit(view));
    await ready(view, 3);
    expect(part(view, 'same_as')?.textContent).toContain(SENTENCE);
    fireEvent.click(need(part(view, 'same')));
    expect(textarea(view).value).toBe(SENTENCE);
    expect(view.asked.detail).toEqual([findingId(2), findingId(3)]);
  });

  it('si no se puede leer la otra, lo dice y la persona responde', async () => {
    const view = await scene({ route: reviewing(2), seen: NEAR });
    await ready(view, 2);
    view.down.detail = true;
    fireEvent.click(need(part(view, 'same')));
    await shown(view, 'same_failed');
    expect(view.container.querySelectorAll('[data-answer]')).toHaveLength(3);
  });
});

describe('Buscar la causa raíz', { timeout: 60_000 }, () => {
  const why = (view: View) => one(view, '[data-part="cause"] textarea');

  it('m_causa_fuera: se hace dentro del paso, al firmar vuelve a la acción y no promete un enlace', async () => {
    const view = await scene({ route: reviewing(2) });
    const loop = fakeLoop();
    loop.install(view.clock);
    await ready(view, 2);
    fireEvent.click(one(view, '[data-action-type="process"]'));
    fireEvent.change(textarea(view), { target: { value: DONE } });
    fireEvent.click(need(part(view, 'cause_open')));
    fireEvent.click(await screen.findByRole('button', { name: text('scr11.start') }, WAIT));
    await waitFor(() => why(view), WAIT);
    // Sigue en la observación, con sus datos y su foto a la vista.
    expect(search().get('ver')).toBe(ID);
    expect(part(view, 'facts')).not.toBeNull();
    expect(screen.getAllByRole('main')).toHaveLength(1);
    expect(await axe(view.container)).toHaveNoViolations();
    const next = () => {
      fireEvent.click(
        screen.getByRole('button', { name: text('components_structure.wizard.next') }),
      );
    };
    fireEvent.change(why(view), { target: { value: 'Primer porqué sintético de la zona.' } });
    fireEvent.click(screen.getByRole('button', { name: text('scr11.save_step') }));
    await screen.findByText(
      text('scr11.step_saved'),
      { selector: '[data-part="step-sync"]' },
      WAIT,
    );
    next();
    next();
    fireEvent.change(screen.getByRole('combobox', { name: text('scr11.root_category') }), {
      target: { value: 'engineering' },
    });
    const root = 'No hay una barrera física que impida el acceso.';
    for (const [key, value] of [
      ['scr11.root_statement', root],
      ['scr11.conclusion', 'Conclusión sintética del análisis de la zona.'],
    ] as const)
      fireEvent.change(
        screen.getByRole('textbox', {
          name: `${text(key)} (${text('components_forms.reason.required')})`,
        }),
        { target: { value } },
      );
    next();
    const sign = await screen.findByRole(
      'button',
      { name: text('components_forms.signature.sign') },
      WAIT,
    );
    fireEvent.click(sign);
    fireEvent.click(sign);
    await waitFor(() => {
      expect(title(view)).toBe(text('scr13_steps.action.title_todo'));
    }, WAIT);
    expect(loop.calls.signatures).toHaveLength(1);
    expect(loop.calls.start).toBe(1);
    // La categoría de la causa elige el tipo; lo ya escrito sigue.
    expect(pressed(view, '[data-action-type="engineering"]')).toBe(true);
    expect(textarea(view).value).toBe(DONE);
    expect(view.loop.posted).toEqual([]);
  });

  it('m_causa_obligatoria: es opcional; sin el permiso no se ofrece y la acción se compromete igual', async () => {
    const view = await scene({
      route: reviewing(2),
      permissions: COORDINATOR.filter((key) => key !== 'root_cause.analyze'),
    });
    await ready(view, 2);
    expect(part(view, 'cause_open')).toBeNull();
    await fillAction(view);
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.loop.sentOf('action')).toHaveLength(1);
    }, WAIT);
  });
});

describe('Sin conexión', { timeout: 60_000 }, () => {
  it('m_sin_conexion: lo que no salió lo dice, sin comprobar nada, y conserva lo escrito', async () => {
    const view = await scene({ route: reviewing(2), before: acted });
    await ready(view, 2);
    await waitFor(() => submit(view), WAIT);
    fillEvidence(view);
    const writes = vi.spyOn(view.connection, 'canWrite').mockReturnValue(false);
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(part(view, 'panel')?.textContent).toContain(text('scr13_steps.offline'));
    }, WAIT);
    expect(part(view, 'doubt')).toBeNull();
    expect(textarea(view).value).toBe(DONE);
    expect(view.loop.posted).toEqual([]);
    writes.mockRestore();
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.loop.sentOf('evidence')).toHaveLength(1);
    }, WAIT);
  });
});
