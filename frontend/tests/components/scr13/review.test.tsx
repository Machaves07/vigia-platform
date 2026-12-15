/**
 * A-139 y A-141 · El primer paso de la observación: «¿Pasó de verdad?», sus fotos, la cola y la vuelta
 * al mismo punto. Los demás pasos, en `steps.test.tsx`. Cada garantía lleva el nombre de su mutación.
 */
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { counted, duration, fill } from '@/pages/scr13/metrics/format';
import { stateName } from '@/pages/scr13/metrics/marks';
import { OUTCOMES, reasonCategories } from '@/ports/scr09Classify';
import { helpsFor, helpsOf } from '@/pages/shared/helps';
import { hasText, text } from '@/texts';
import { findingId, MEASURED_DAY, type Seen } from '../../support/measured';
import {
  beat,
  COORDINATOR,
  gate,
  need,
  one,
  part,
  press,
  ready,
  respond,
  reviewing,
  scene,
  search,
  SEEN,
  SENTENCE,
  shown,
  submit,
  submitTextOf,
  textarea,
  title,
  type View,
  ZONE_DAY,
} from './review_support';
import { detail } from '../scr09/classify_support';
import { WAIT, ZONE } from './support';
import { server } from '../../msw/server';

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});

const left = (count: number) => fill('scr13_steps.queue.pending', { count });
/** «La observación de las 08:20 quedó como «…».» */
const answeredAt = (time: string, state: string) =>
  fill('scr13_steps.done.answer', {
    where: fill('scr13_steps.done.where', { time }),
    state: state.toLocaleLowerCase('es-CO'),
  });
/** Abre el primer paso de una ya respondida, para cambiar la respuesta. */
const adjust = (view: Awaited<ReturnType<typeof scene>>) => {
  fireEvent.click(one(view, '[data-step="answer"]:is(button)'));
  fireEvent.click(need(part(view, 'change')));
};
const quiet = (value: string) => value.toLocaleLowerCase('es-CO');

/** Se va a otra pantalla desde «Datos técnicos»: su hoja de vida. */
async function leave(view: View) {
  fireEvent.click(one(view, '[data-part="technical"] > summary'));
  fireEvent.click(await shown(view, 'to_timeline'));
}

describe('Clasificar desde el día · responder', { timeout: 60_000 }, () => {
  it('m_precarga: abre la que se toca con una sola lectura auditada y ninguna de otra', async () => {
    const view = await scene();
    await shown(view, 'observations');
    expect(view.asked.detail).toEqual([]);
    fireEvent.click(one(view, '[data-index="1"] a'));
    await ready(view, 1);
    expect(title(view)).toBe(text('scr13_review.ask.title'));
    expect(need(part(view, 'review')).querySelector('h2')?.textContent).toBe(
      fill('scr13_review.title', {
        zone: 'Zona sintética 1',
        day: 'martes 10 de marzo',
        time: '01:22',
      }),
    );
    expect(part(view, 'condition')?.textContent).toBe(
      'Nadie dentro con la máquina en marcha (sintético).',
    );
    expect(view.asked).toEqual({ detail: [findingId(1)], history: [], day: 1 });
    expect(view.loop.asked).toEqual({ records: 0, lastAction: 0 });
    expect(part(view, 'left')?.textContent).toBe(left(3));
    expect(part(view, 'back')?.textContent).toBe(
      `‹ ${fill('scr13_steps.back', { place: 'Zona sintética 1' })}`,
    );
    expect(await axe(view.container)).toHaveNoViolations();

    fireEvent.click(need(part(view, 'skip')));
    await ready(view, 3);
    expect(view.asked.detail).toEqual([findingId(1), findingId(3)]);
  });

  it('cada categoría tiene sus palabras y cada respuesta, sus ayudas', () => {
    for (const outcome of OUTCOMES) {
      for (const category of reasonCategories(outcome).values)
        expect(hasText(`scr13_review.why.${category}`), category).toBe(true);
      expect(helpsOf(helpsFor(null), outcome).length, outcome).toBeGreaterThan(0);
    }
  });

  it('m_frase_rellenada: elegir arma la frase, que se ve y se cambia; sin elegir no hay frase', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    expect(view.container.querySelector('textarea')).toBeNull();
    fireEvent.click(one(view, '[data-answer="false_positive"]'));
    // Con la respuesta sola no hay ninguna frase escrita.
    expect(view.container.querySelector('textarea')).toBeNull();
    const helps = helpsOf(helpsFor(null), 'false_positive');
    const press_ = (name: string) => {
      fireEvent.click(one(view, `[data-help="${name}"]`));
    };
    press_(need(helps[0]).name);
    expect(textarea(view).value).toBe(need(helps[0]).sentence);
    // Otra ayuda cambia una frase que nadie tocó…
    press_(need(helps[1]).name);
    expect(textarea(view).value).toBe(need(helps[1]).sentence);
    // …pero no lo que escribió la persona.
    fireEvent.change(textarea(view), { target: { value: 'Lo escribo yo, con mis palabras.' } });
    press_(need(helps[2]).name);
    expect(textarea(view).value).toBe('Lo escribo yo, con mis palabras.');
    fireEvent.click(one(view, '[data-answer="confirmed"]'));
    expect(textarea(view).value).toBe('Lo escribo yo, con mis palabras.');
    expect(view.container.querySelector('[data-help][aria-pressed="true"]')).toBeNull();
  });

  it('m_frase_contraria: al cambiar de respuesta, la frase que armó una ayuda se va', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    fireEvent.click(one(view, '[data-answer="false_positive"]'));
    fireEvent.click(need(view.container.querySelector('[data-help]')));
    fireEvent.click(one(view, '[data-answer="confirmed"]'));
    expect(view.container.querySelector('textarea')).toBeNull();
  });

  it('m_sin_elegir: sin el porqué o con una frase corta no se envía, y el aviso se va al corregirlo', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    fireEvent.click(one(view, '[data-answer="confirmed"]'));
    fireEvent.click(submit(view));
    await beat();
    expect(view.posted).toEqual([]);
    expect(part(view, 'missing_why')?.textContent).toBe(text('scr13_steps.answer.missing_doing'));
    fireEvent.click(one(view, '[data-help="other"]'));
    expect(part(view, 'missing_why')).toBeNull();
    fireEvent.change(textarea(view), { target: { value: 'Muy corta' } });
    fireEvent.click(submit(view));
    expect(part(view, 'local_error')).not.toBeNull();
    fireEvent.change(textarea(view), { target: { value: SENTENCE } });
    expect(part(view, 'local_error')).toBeNull();
    expect(view.posted).toEqual([]);
    fireEvent.click(submit(view));
    await ready(view, 3);
    expect(view.posted.at(-1)?.body.reason_category).toBe('other_confirmed');
  });

  it('m_siguiente_equivocada: registrar pasa a la siguiente por revisar, con su comprobante', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    expect(submitTextOf(view, 'confirmed')).toBe(text('scr13_steps.answer.next'));
    respond(view);
    fireEvent.click(submit(view));
    // La 2 ya estaba confirmada: se salta.
    await ready(view, 3);
    expect(view.posted).toEqual([
      {
        id: findingId(1),
        body: {
          outcome: 'confirmed',
          reason_category: 'real_coexistence',
          reason_text: SENTENCE,
          reinforced_reason: false,
        },
      },
    ]);
    expect(view.asked.detail).toEqual([findingId(1), findingId(3)]);
    expect((await shown(view, 'registered')).querySelector('[role="status"]')?.textContent).toBe(
      `${answeredAt('01:22', stateName('confirmed'))} ${counted('scr13_review.done.left', 2)}`,
    );
    expect(part(view, 'left')?.textContent).toBe(left(2));
    // El foco, en el panel de la nueva: otro Intro no registra nada.
    await waitFor(() => {
      expect(document.activeElement).toBe(part(view, 'panel'));
    }, WAIT);
    // El comprobante, con el rol que dio el servidor, solo si se pide.
    expect(view.asked.history).toEqual([]);
    fireEvent.click(need(part(view, 'receipt_toggle')));
    const role = await shown(view, 'role_in_use');
    expect(role.closest<HTMLElement>('[data-role-in-use]')?.dataset.roleInUse).toBe(
      'coordinator_sst',
    );
    expect(view.asked.history).toEqual([findingId(1)]);
    // «Cambiar esta respuesta» vuelve a ella, ya para reclasificar.
    fireEvent.click(need(part(view, 'change_answer')));
    await ready(view, 1);
    expect(title(view)).toBe(text('scr13_review.adjust.title'));
  });

  it('m_siguiente_sin_vuelta: si detrás no queda ninguna, va a la primera que falta', async () => {
    const view = await scene({ route: reviewing(4) });
    await ready(view, 4);
    respond(view);
    fireEvent.click(submit(view));
    await ready(view, 1);
  });

  it('m_doble_registro: un doble clic registra una vez', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    respond(view);
    const button = submit(view);
    fireEvent.click(button);
    fireEvent.click(button);
    fireEvent.submit(need(button.closest('form')));
    await ready(view, 3);
    expect(view.posted).toHaveLength(1);
  });

  it('m_secuestra: irse a otra mientras se envía no la trae de vuelta', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    respond(view);
    fireEvent.click(submit(view));
    press(view, 'ArrowLeft');
    await ready(view, 0);
    await shown(view, 'registered');
    expect(view.posted).toHaveLength(1);
    // Un rato después sigue donde la persona la dejó, y la siguiente no se ha pedido.
    await new Promise((resolve) => {
      setTimeout(resolve, 100);
    });
    expect(search().get('ver')).toBe(findingId(0));
    expect(view.asked.detail).toEqual([findingId(1), findingId(0)]);
  });

  it('m_aviso_despues: cambiar una respuesta avisa de que suspende el lazo antes de registrar', async () => {
    const view = await scene({ route: reviewing(2) });
    await ready(view, 2);
    // Confirmada y sin acción: lo que toca es la acción; la respuesta queda a un toque.
    expect(title(view)).toBe(text('scr13_steps.action.title_todo'));
    fireEvent.click(one(view, '[data-step="answer"]:is(button)'));
    expect(title(view)).toBe(stateName('confirmed'));
    expect(view.container.querySelector('[data-answer]')).toBeNull();
    expect(await axe(view.container)).toHaveNoViolations();
    fireEvent.click(need(part(view, 'change')));
    expect(title(view)).toBe(text('scr13_review.adjust.title'));
    expect(part(view, 'suspends')?.textContent).toContain(text('scr09.classify.suspends'));
    // La respuesta anterior sigue a la vista.
    expect(part(view, 'history')?.querySelectorAll('li')).toHaveLength(1);
    expect(view.posted).toEqual([]);
    respond(view, 'false_positive', 1);
    fireEvent.click(submit(view));
    // Sin declarar el motivo reforzado, el servidor lo rechaza como hoy.
    await waitFor(() => {
      expect(view.posted).toHaveLength(1);
      expect(textarea(view).getAttribute('aria-invalid')).toBe('true');
    }, WAIT);
    expect(part(view, 'clash')).toBeNull();
    expect(await axe(view.container)).toHaveNoViolations();
    fireEvent.click(one(view, 'input[name="reinforced_reason"]'));
    fireEvent.click(submit(view));
    // La persona se queda y ve cómo quedó; la anterior sigue en el historial.
    await shown(view, 'registered');
    await waitFor(() => {
      expect(title(view)).toBe(stateName('false_alarm'));
      expect(part(view, 'history')?.querySelectorAll('li')).toHaveLength(2);
    }, WAIT);
    expect(search().get('ver')).toBe(findingId(2));
    expect(view.posted.at(-1)?.body.reinforced_reason).toBe(true);
  });

  it('m_transicion_muda: el cierre de otra persona también se dice, y lo escrito no se pierde', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    respond(view);
    view.answer(findingId(1), 'confirmed');
    view.refuse.code = 'loop_transition_not_allowed';
    fireEvent.click(submit(view));
    expect((await shown(view, 'clash')).textContent).toContain(text('scr13_review.clash'));
    expect(view.asked.detail).toEqual([findingId(1), findingId(1)]);
    // Ya confirmada, su «Sí, pasó» no cabe; lo escrito sigue a la vista y entra en la que se elija.
    expect(part(view, 'kept_reason')?.textContent).toContain(SENTENCE);
    fireEvent.click(one(view, '[data-answer="false_positive"]'));
    expect(textarea(view).value).toBe(SENTENCE);
  });

  it('m_choque_mudo: si otra persona respondió antes, se dice, se recarga y lo escrito se queda', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    respond(view);
    view.answer(findingId(1), 'authorized_operation');
    fireEvent.click(submit(view));
    const clash = await shown(view, 'clash');
    expect(clash.textContent).toContain(text('scr13_review.clash'));
    expect(clash.textContent).toContain(text('scr13_review.clash.kept'));
    expect(view.asked.detail).toEqual([findingId(1), findingId(1)]);
    expect(title(view)).toBe(text('scr13_review.adjust.title'));
    expect(textarea(view).value).toBe(SENTENCE);
    expect(textarea(view).getAttribute('aria-invalid')).toBe('false');
    expect(one(view, '[data-answer="confirmed"]').getAttribute('aria-pressed')).toBe('true');
    // El día también se vuelve a pedir: ya no falta.
    await waitFor(() => {
      expect(part(view, 'left')?.textContent).toBe(left(2));
    }, WAIT);
    fireEvent.click(one(view, 'input[name="reinforced_reason"]'));
    fireEvent.click(submit(view));
    await shown(view, 'registered');
    expect(view.posted).toHaveLength(2);
  });
});

describe('Clasificar desde el día · ir y volver', { timeout: 60_000 }, () => {
  it('m_vuelve_sin_foco: la última vuelve al día con sus cifras y el foco en su fila', async () => {
    const view = await scene({
      route: `${ZONE_DAY}&f=pending`,
      seen: SEEN.map((each, index) =>
        each.state === 'pending' && index !== 3 ? { ...each, state: 'confirmed' } : each,
      ),
    });
    await shown(view, 'observations');
    fireEvent.click(one(view, '[data-part="say"] a'));
    await ready(view, 3);
    expect(submitTextOf(view, 'false_positive')).toBe(text('scr13_review.submit.last'));
    respond(view, 'false_positive', 1);
    fireEvent.click(submit(view));
    await shown(view, 'observations');
    expect(search().get('ver')).toBeNull();
    // El filtro pedía las que faltan: ya no lo es, y aun así se ve.
    const row = one(view, '[data-index="3"]');
    expect([row.dataset.state, row.dataset.returned]).toEqual(['false_alarm', 'true']);
    await waitFor(() => {
      expect(document.activeElement).toBe(row.querySelector('a'));
    }, WAIT);
    expect(part(view, 'progress')?.querySelector('b')?.textContent).toBe(
      fill('scr13_day.list.reviewed', { reviewed: 6, registered: 6 }),
    );
    expect(part(view, 'registered')?.textContent).toContain(text('scr13_review.done.left_none'));
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_atras_al_medio: «atrás» vuelve al día desde cualquiera, con la última a la vista', async () => {
    const view = await scene();
    await shown(view, 'observations');
    fireEvent.click(one(view, '[data-index="1"] a'));
    await ready(view, 1);
    press(view, 'ArrowRight');
    await ready(view, 2);
    fireEvent.click(screen.getByRole('button', { name: 'atrás' }));
    await shown(view, 'observations');
    const row = one(view, '[data-returned="true"]');
    expect(row.dataset.index).toBe('2');
    // La dirección del día guarda por dónde se entró: recargarla lleva a esa fila.
    expect(search().get('obs')).toBe(findingId(1));
    await waitFor(() => {
      expect(document.activeElement).toBe(row.querySelector('a'));
    }, WAIT);
    expect(view.asked.day).toBe(1);
  });

  it('m_tecla_al_escribir: 1, 2 y 3 solo con el foco en el panel; nada al escribir ni con Ctrl', async () => {
    const view = await scene({ route: reviewing(3) });
    await ready(view, 3);
    const panel = need(part(view, 'panel'));
    const pressed = () =>
      view.container.querySelector<HTMLElement>('[data-answer][aria-pressed="true"]')?.dataset
        .answer;
    await waitFor(() => {
      expect(document.activeElement).toBe(panel);
    }, WAIT);
    fireEvent.keyDown(document.body, { key: '1' });
    fireEvent.keyDown(need(part(view, 'skip')), { key: '1' });
    fireEvent.keyDown(panel, { key: '1', ctrlKey: true });
    expect(pressed()).toBeUndefined();
    fireEvent.keyDown(panel, { key: '2' });
    expect(pressed()).toBe('false_positive');
    fireEvent.click(one(view, '[data-help]'));
    for (const key of ['1', 'ArrowRight', 'Escape']) fireEvent.keyDown(textarea(view), { key });
    expect(pressed()).toBe('false_positive');
    fireEvent.keyDown(panel, { key: 'ArrowLeft', repeat: true });
    fireEvent.keyDown(panel, { key: 'ArrowLeft', altKey: true });
    expect(search().get('ver')).toBe(findingId(3));
    fireEvent.keyDown(panel, { key: 'ArrowLeft' });
    await ready(view, 2);
    fireEvent.keyDown(document.body, { key: 'ArrowRight' });
    await ready(view, 3);
  });

  it('m_flechas_en_la_tabla: en la caja de la tabla, las flechas son de la caja', async () => {
    const view = await scene({ route: reviewing(3) });
    await ready(view, 3);
    fireEvent.keyDown(one(view, '[data-part="tables"] [tabindex="0"]'), { key: 'ArrowRight' });
    expect(search().get('ver')).toBe(findingId(3));
  });

  it('m_foco_perdido: «Dejarla como está» devuelve el foco al panel', async () => {
    const view = await scene({ route: reviewing(0) });
    await ready(view, 0);
    fireEvent.click(need(part(view, 'change')));
    const cancel = need(part(view, 'cancel_change'));
    cancel.focus();
    fireEvent.click(cancel);
    expect(document.activeElement).toBe(part(view, 'panel'));
    expect(part(view, 'read')).not.toBeNull();
  });

  it('m_escape_pierde: Escape vuelve al día, avisa de lo escrito y lo conserva', async () => {
    const view = await scene({ route: reviewing(3) });
    await ready(view, 3);
    respond(view);
    fireEvent.keyDown(need(part(view, 'panel')), { key: 'Escape' });
    await shown(view, 'observations');
    expect(view.posted).toEqual([]);
    const note = need(part(view, 'unsaved'));
    expect(note.textContent).toContain(fill('scr13_review.unsaved', { time: '08:20' }));
    fireEvent.click(need(note.querySelector('a')));
    await ready(view, 3);
    expect(textarea(view).value).toBe(SENTENCE);
    expect(part(view, 'unsaved')).toBeNull();
  });

  it('desde el Resumen abre la primera por revisar de su zona, y «atrás» vuelve a él', async () => {
    const view = await scene({ route: `?d=${MEASURED_DAY}` });
    await shown(view, 'node');
    fireEvent.click(one(view, '[data-part="say"] a'));
    await ready(view, 1);
    expect(search().get('z')).toBe(ZONE);
    fireEvent.click(screen.getByRole('button', { name: 'atrás' }));
    await shown(view, 'node');
  });

  it('si ya estaba respondida al abrirla, enseña la respuesta y pone el día al corriente', async () => {
    const view = await scene();
    await shown(view, 'observations');
    view.answer(findingId(1), 'confirmed');
    fireEvent.click(one(view, '[data-index="1"] a'));
    await ready(view, 1);
    expect(part(view, 'state')?.textContent).toBe(stateName('confirmed'));
    await waitFor(() => {
      expect(view.asked.day).toBe(2);
      expect(part(view, 'left')?.textContent).toBe(left(2));
    }, WAIT);
    expect(view.asked.detail).toHaveLength(1);
  });
});

describe('Clasificar desde el día · un envío lento', { timeout: 60_000 }, () => {
  const REASON = ['false_positive', 1] as const;

  /** La 2, confirmada, se cambia a falsa alarma y el envío se queda en la red. */
  async function slow() {
    const view = await scene({ route: reviewing(2) });
    await ready(view, 2);
    const net = gate();
    view.held.posts = net.wait;
    adjust(view);
    respond(view, ...REASON);
    fireEvent.click(one(view, 'input[name="reinforced_reason"]'));
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.posted).toHaveLength(1);
    }, WAIT);
    return { view, net };
  }
  const goTo = async (view: Awaited<ReturnType<typeof scene>>, key: string, id: number) => {
    press(view, key);
    await ready(view, id);
  };

  it('m_cambio_dos_veces: irse y volver mientras viaja no deja registrarlo otra vez', async () => {
    const { view, net } = await slow();
    expect(submit(view).textContent).toBe(text('scr13_review.sending.button'));
    await goTo(view, 'ArrowLeft', 1);
    // Va de camino: no está «sin registrar».
    expect(part(view, 'unsaved')).toBeNull();
    await goTo(view, 'ArrowRight', 2);
    adjust(view);
    expect(one(view, 'fieldset[data-part="fields"]').hasAttribute('disabled')).toBe(true);
    expect(part(view, 'sending')?.textContent).toBe(text('scr13_review.sending'));
    expect(await axe(view.container)).toHaveNoViolations();
    fireEvent.click(submit(view));
    fireEvent.submit(one(view, '[data-part="panel"] form'));
    fireEvent.keyDown(need(part(view, 'panel')), { key: '1' });
    expect(one(view, '[data-answer="false_positive"]').getAttribute('aria-pressed')).toBe('true');
    net.open();
    // Llegó: se vuelve a pedir, ya dice la respuesta nueva y no queda nada por escribir.
    await waitFor(() => {
      expect(title(view)).toBe(stateName('false_alarm'));
      expect(part(view, 'registered')).not.toBeNull();
      expect(view.asked.detail.filter((id) => id === findingId(2))).toHaveLength(3);
      expect(part(view, 'history')?.querySelectorAll('li')).toHaveLength(2);
    }, WAIT);
    expect(view.posted).toHaveLength(1);
    expect(view.container.querySelector('textarea')).toBeNull();
    // El día, una vez más y no dos: lo que cambió es lo propio.
    expect(view.asked.day).toBe(2);
  });

  it('m_envio_perdido: si no se registró y la persona estaba en otra, se dice y lo escrito sigue', async () => {
    const { view, net } = await slow();
    await goTo(view, 'ArrowLeft', 1);
    view.refuse.code = 'loop_blocked_vocabulary_term';
    net.open();
    const note = await shown(view, 'unsaved');
    fireEvent.click(need(note.querySelector('a')));
    await ready(view, 2);
    adjust(view);
    expect(part(view, 'send_failed')?.textContent).toBe(text('scr13_steps.failed.answer'));
    expect(textarea(view).value).toBe(SENTENCE);
    expect(submit(view).textContent).toBe(text('scr13_review.submit.change'));
    // Al tocarla, el aviso ya se leyó.
    fireEvent.change(textarea(view), { target: { value: `${SENTENCE} Otra vez.` } });
    expect(part(view, 'send_failed')).toBeNull();
  });

  it('m_borrador_vivo: lo registrado deja de ser un borrador', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    respond(view);
    fireEvent.click(submit(view));
    await ready(view, 3);
    expect(part(view, 'unsaved')).toBeNull();
    fireEvent.click(need(part(view, 'change_answer')));
    await ready(view, 1);
    expect(view.container.querySelector('[data-answer][aria-pressed="true"]')).toBeNull();
    expect(view.container.querySelector('textarea')).toBeNull();
  });

  it('m_espera_al_dia: con el 201 pasa a la siguiente, y el día se pide una sola vez', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    const net = gate();
    view.held.days = net.wait;
    respond(view);
    fireEvent.click(submit(view));
    // El día nuevo no ha llegado: ya está en la siguiente y la de antes no cuenta como pendiente.
    await ready(view, 3);
    expect(view.asked.day).toBe(2);
    expect(part(view, 'left')?.textContent).toBe(left(2));
    net.open();
    view.held.days = null;
    await waitFor(() => {
      expect(view.cache.client.isFetching()).toBe(0);
    }, WAIT);
    expect(view.asked.day).toBe(2);
    // Y al cambiar una respuesta, igual.
    for (const id of [2, 1, 0]) {
      press(view, 'ArrowLeft');
      await ready(view, id);
    }
    fireEvent.click(need(part(view, 'change')));
    respond(view);
    fireEvent.click(one(view, 'input[name="reinforced_reason"]'));
    fireEvent.click(submit(view));
    await shown(view, 'registered');
    await waitFor(() => {
      expect(view.cache.client.isFetching()).toBe(0);
    }, WAIT);
    expect(view.asked.day).toBe(3);
  });

  it('m_aviso_de_otro_sitio: la respuesta que llega con otro día puesto dice de cuál es', async () => {
    const view = await scene();
    await shown(view, 'observations');
    fireEvent.click(one(view, '[data-index="4"] a'));
    await ready(view, 4);
    const net = gate();
    view.held.posts = net.wait;
    respond(view);
    fireEvent.click(submit(view));
    fireEvent.keyDown(need(part(view, 'panel')), { key: 'Escape' });
    await shown(view, 'observations');
    fireEvent.click(need(part(view, 'previous_day')));
    await waitFor(() => {
      expect(search().get('d')).toBe('2026-03-09');
    }, WAIT);
    net.open();
    const note = await shown(view, 'registered');
    expect(note.querySelector('[role="status"]')?.textContent).toBe(
      fill('scr13_steps.done.answer', {
        where: fill('scr13_steps.done.where_else', {
          time: '08:21',
          day: 'martes 10 de marzo',
          zone: 'Zona sintética 1',
        }),
        state: quiet(stateName('confirmed')),
      }),
    );
    fireEvent.click(need(part(view, 'change_answer')));
    await ready(view, 4);
    expect(search().get('d')).toBe(MEASURED_DAY);
    expect(title(view)).toBe(text('scr13_review.adjust.title'));
    fireEvent.click(screen.getByRole('button', { name: 'atrás' }));
    await waitFor(() => {
      expect(search().get('d')).toBe('2026-03-09');
    }, WAIT);
  });

  it('m_secuencia_muda: si otra persona respondió entremedias, el comprobante lo dice', async () => {
    const view = await scene({ route: reviewing(2) });
    await ready(view, 2);
    view.answer(findingId(2), 'authorized_operation');
    adjust(view);
    respond(view, ...REASON);
    fireEvent.click(one(view, 'input[name="reinforced_reason"]'));
    fireEvent.click(submit(view));
    expect((await shown(view, 'overtaken')).textContent).toContain(
      fill('scr13_review.done.overtaken', { sequence: 3 }),
    );
  });
});

describe('Clasificar desde el día · no se sabe si quedó', { timeout: 60_000 }, () => {
  const texts = (how: string) => text(`scr09.classify.doubt.${how}`);

  /** La 2, confirmada, pasa a falsa alarma: en una ya respondida, el servidor admitiría dos. */
  async function change(view: Awaited<ReturnType<typeof scene>>) {
    await ready(view, 2);
    adjust(view);
    respond(view, 'false_positive', 1);
    fireEvent.click(one(view, 'input[name="reinforced_reason"]'));
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.posted).toHaveLength(1);
    }, WAIT);
  }

  it.each([
    ['network', 'network'],
    ['timeout', 'timeout'],
    [500, 'server'],
    [502, 'server'],
    [504, 'server'],
  ] as const)(
    'm_quedo_y_dice_que_no (%s): lo comprueba antes de dejar enviar otra vez y la da por registrada',
    async (how, why) => {
      const view = await scene({ route: reviewing(2) });
      const net = gate();
      view.lost.how = how;
      await ready(view, 2);
      view.held.details = net.wait;
      await change(view);
      if (how === 'timeout')
        act(() => {
          view.clock.advance(30_000);
        });
      const doubt = await shown(view, 'doubt');
      expect(doubt.textContent).toContain(texts(why));
      expect(doubt.textContent).toContain(texts('checking'));
      expect(part(view, 'send_failed')).toBeNull();
      expect(part(view, 'check_again')).toBeNull();
      // Nadie envía otra vez hasta saberlo.
      expect(one(view, 'fieldset[data-part="fields"]').hasAttribute('disabled')).toBe(true);
      fireEvent.click(submit(view));
      fireEvent.submit(one(view, '[data-part="panel"] form'));
      expect(await axe(view.container)).toHaveNoViolations();
      net.open();
      const note = await shown(view, 'registered');
      expect(note.textContent).toContain(answeredAt('05:00', stateName('false_alarm')));
      await waitFor(() => {
        expect(title(view)).toBe(stateName('false_alarm'));
      }, WAIT);
      expect(part(view, 'overtaken')).toBeNull();
      expect(part(view, 'unsaved')).toBeNull();
      expect(part(view, 'doubtful')).toBeNull();
      expect(view.posted).toHaveLength(1);
      // Una lectura al abrir, otra al comprobar y otra para enseñar cómo quedó.
      expect(view.asked.detail).toEqual([findingId(2), findingId(2), findingId(2)]);
    },
  );

  it('m_no_quedo: comprobado que no quedó, lo dice, lo escrito sigue y se puede registrar', async () => {
    const view = await scene({ route: reviewing(2) });
    view.lost.how = 'network';
    view.lost.recorded = false;
    await change(view);
    await shown(view, 'send_failed');
    expect(part(view, 'doubt')).toBeNull();
    expect(textarea(view).value).toBe(SENTENCE);
    await waitFor(() => {
      expect(document.activeElement).toBe(part(view, 'panel'));
    }, WAIT);
    view.lost.how = null;
    fireEvent.click(submit(view));
    await shown(view, 'registered');
    expect(view.posted).toHaveLength(2);
    expect(part(view, 'overtaken')).toBeNull();
  });

  it('m_reenvia_a_ciegas: si tampoco se puede comprobar, ofrece comprobar y no reenviar', async () => {
    const view = await scene({ route: reviewing(2) });
    await ready(view, 2);
    view.lost.how = 502;
    view.down.detail = true;
    await change(view);
    const again = await shown(view, 'check_again');
    expect(part(view, 'doubt')?.textContent).toContain(texts('unchecked'));
    expect((submit(view) as HTMLButtonElement).matches(':disabled')).toBe(true);
    fireEvent.submit(one(view, '[data-part="panel"] form'));
    fireEvent.click(again);
    await waitFor(() => {
      expect(view.asked.detail).toHaveLength(3);
    }, WAIT);
    await shown(view, 'check_again');
    expect(await axe(view.container)).toHaveNoViolations();
    view.down.detail = false;
    fireEvent.click(need(part(view, 'check_again')));
    await shown(view, 'registered');
    expect(view.posted).toHaveLength(1);
    expect(part(view, 'unsaved')).toBeNull();
  });

  it('m_duda_en_otra: con la persona en otra observación se comprueba sola y no la mueve', async () => {
    const view = await scene({ route: reviewing(2) });
    const net = gate();
    view.held.posts = net.wait;
    view.lost.how = 'network';
    await change(view);
    press(view, 'ArrowLeft');
    await ready(view, 1);
    net.open();
    expect((await shown(view, 'registered')).textContent).toContain('05:00');
    expect(search().get('ver')).toBe(findingId(1));
    expect(part(view, 'unsaved')).toBeNull();
    expect(view.asked.detail).toEqual([findingId(2), findingId(1), findingId(2)]);
  });

  it('m_duda_olvidada: sin poder comprobarlo, el aviso lleva a ella y abrirla lo resuelve', async () => {
    const view = await scene({ route: reviewing(2) });
    const net = gate();
    view.held.posts = net.wait;
    view.lost.how = 'network';
    await change(view);
    press(view, 'ArrowLeft');
    await ready(view, 1);
    view.down.detail = true;
    net.open();
    const note = await shown(view, 'doubtful');
    const link = await waitFor(() => need(note.querySelector('a')), WAIT);
    expect(note.textContent).toContain(fill('scr13_review.doubtful', { time: '05:00' }));
    expect(part(view, 'unsaved')).toBeNull();
    expect(await axe(view.container)).toHaveNoViolations();
    view.down.detail = false;
    fireEvent.click(link);
    await ready(view, 2);
    await shown(view, 'registered');
    expect(title(view)).toBe(stateName('false_alarm'));
    expect(part(view, 'doubt')).toBeNull();
    expect(view.posted).toHaveLength(1);
    // Abrirla ya es la comprobación: ni una lectura más.
    expect(view.asked.detail).toEqual([findingId(2), findingId(1), findingId(2), findingId(2)]);
  });

  it('m_lectura_vieja: una lectura que salió antes del fallo no resuelve la duda', async () => {
    const view = await scene({ route: reviewing(2) });
    const post = gate();
    view.held.posts = post.wait;
    view.lost.how = 'network';
    await change(view);
    press(view, 'ArrowLeft');
    await ready(view, 1);
    // Vuelve con el envío en camino, y el servidor lee el hallazgo antes de registrarlo.
    const read = gate();
    view.held.details = read.wait;
    press(view, 'ArrowRight');
    await waitFor(() => {
      expect(view.asked.detail).toHaveLength(3);
    }, WAIT);
    view.down.detail = true;
    post.open();
    await shown(view, 'check_again');
    read.open();
    await ready(view, 2);
    expect(part(view, 'check_again')).not.toBeNull();
    adjust(view);
    expect(part(view, 'send_failed')).toBeNull();
    expect(submit(view).matches(':disabled')).toBe(true);
    view.down.detail = false;
    view.held.details = null;
    fireEvent.click(need(part(view, 'check_again')));
    await shown(view, 'registered');
    expect(view.posted).toHaveLength(1);
  });

  it('m_comprobante_perdido: con la persona en otra pantalla, el comprobante la espera', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    const net = gate();
    view.held.posts = net.wait;
    view.lost.how = 504;
    respond(view);
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.posted).toHaveLength(1);
    }, WAIT);
    await leave(view);
    await screen.findByTestId('elsewhere');
    net.open();
    await waitFor(() => {
      expect(view.asked.detail).toHaveLength(2);
    }, WAIT);
    fireEvent.click(screen.getByRole('button', { name: 'atrás' }));
    expect((await shown(view, 'registered')).textContent).toContain('01:22');
    await ready(view, 1);
    expect(view.container.querySelector('[data-answer], textarea')).toBeNull();
    // Y al salir se calla: no vuelve a salir.
    await leave(view);
    await screen.findByTestId('elsewhere');
    fireEvent.click(screen.getByRole('button', { name: 'atrás' }));
    await ready(view, 1);
    expect(part(view, 'registered')).toBeNull();
    // Era ella misma: nadie se le adelantó.
    expect(part(view, 'already')).toBeNull();
  });

  it('m_era_ella: la que ya respondió la propia persona no dice que fue otra', async () => {
    const view = await scene();
    await shown(view, 'observations');
    view.answer(findingId(1), 'confirmed', {
      outcome: 'confirmed',
      reason_category: 'real_coexistence',
      reason_text: SENTENCE,
      reinforced_reason: false,
    });
    view.held.days = gate().wait;
    fireEvent.click(one(view, '[data-index="1"] a'));
    await ready(view, 1);
    expect(part(view, 'state')?.textContent).toBe(stateName('confirmed'));
    expect(part(view, 'already')).toBeNull();
  });

  it('m_otra_entremedias: si no quedó y otra persona respondió, se recarga antes de enviar', async () => {
    const view = await scene({ route: reviewing(2) });
    view.lost.how = 'network';
    view.lost.recorded = false;
    await ready(view, 2);
    view.answer(findingId(2), 'authorized_operation');
    await change(view);
    await shown(view, 'clash');
    expect(part(view, 'history')?.querySelectorAll('li')).toHaveLength(2);
    expect(textarea(view).value).toBe(SENTENCE);
  });
});

describe('Clasificar desde el día · el día que no se actualiza', { timeout: 60_000 }, () => {
  const LAST = SEEN.map((each, index) =>
    each.state === 'pending' && index !== 3 ? { ...each, state: 'confirmed' as const } : each,
  );
  const registerLast = async (view: Awaited<ReturnType<typeof scene>>) => {
    await ready(view, 3);
    respond(view, 'false_positive', 1);
    fireEvent.click(submit(view));
    await shown(view, 'registered');
  };

  it.each(['day', 'hierarchy'] as const)(
    'm_dia_perdido (%s): al registrar la última se queda con el que tenía, y lo dice',
    async (what) => {
      const view = await scene({ route: ZONE_DAY, seen: LAST, hierarchyFails: true });
      await shown(view, 'observations');
      fireEvent.click(one(view, '[data-index="3"] a'));
      view.down[what] = true;
      await registerLast(view);
      const note = await shown(view, 'outdated');
      expect(note.textContent).toBe(text('scr13_day.outdated'));
      expect(one(view, '[data-index="3"]').dataset.state).toBe('false_alarm');
      expect(await axe(view.container)).toHaveNoViolations();
    },
  );

  it('m_dia_del_resumen: si el de la zona nunca llegó, vale el del Resumen', async () => {
    const view = await scene({ route: `?d=${MEASURED_DAY}`, seen: LAST });
    await shown(view, 'node');
    view.down.day = true;
    fireEvent.click(one(view, '[data-part="say"] a'));
    await registerLast(view);
    await shown(view, 'observations');
    await shown(view, 'outdated');
    expect(one(view, '[data-index="3"]').dataset.state).toBe('false_alarm');
  });

  it('m_revisada_sin_sumar: la recién registrada cuenta como revisada antes de que llegue el día', async () => {
    const view = await scene({ route: ZONE_DAY, seen: LAST });
    await shown(view, 'observations');
    const progress = () => part(view, 'progress')?.querySelector('b')?.textContent;
    expect(progress()).toBe(fill('scr13_day.list.reviewed', { reviewed: 5, registered: 6 }));
    fireEvent.click(one(view, '[data-index="3"] a'));
    view.held.days = gate().wait;
    await registerLast(view);
    await shown(view, 'observations');
    expect(progress()).toBe(fill('scr13_day.list.reviewed', { reviewed: 6, registered: 6 }));
  });

  it('m_lo_mio_para_siempre: cuando llega el día nuevo, manda lo que dice el servidor', async () => {
    const view = await scene({ route: ZONE_DAY, seen: LAST });
    await shown(view, 'observations');
    fireEvent.click(one(view, '[data-index="3"] a'));
    const net = gate();
    view.held.days = net.wait;
    await registerLast(view);
    await shown(view, 'observations');
    expect(one(view, '[data-index="3"]').dataset.state).toBe('false_alarm');
    // Otra persona la cambia antes de que el día llegue.
    view.answer(findingId(3), 'authorized_operation');
    net.open();
    await waitFor(() => {
      expect(one(view, '[data-index="3"]').dataset.state).toBe('authorized');
    }, WAIT);
  });
});

describe('Clasificar desde el día · lo escrito dura lo que la sesión', { timeout: 60_000 }, () => {
  it('m_detalle_borra: irse a su hoja de vida y volver conserva lo escrito; cerrar sesión, no', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    respond(view);
    await leave(view);
    await screen.findByTestId('elsewhere');
    expect([localStorage.length, sessionStorage.length]).toEqual([0, 0]);
    fireEvent.click(screen.getByRole('button', { name: 'atrás' }));
    await ready(view, 1);
    expect(textarea(view).value).toBe(SENTENCE);
    await leave(view);
    await screen.findByTestId('elsewhere');
    await act(async () => {
      await view.session.logout();
      await view.session.load();
    });
    fireEvent.click(screen.getByRole('button', { name: 'atrás' }));
    await ready(view, 1);
    expect(view.container.querySelector('[data-answer][aria-pressed="true"]')).toBeNull();
  });
});

describe('Clasificar desde el día · solo consulta', { timeout: 60_000 }, () => {
  it('m_controlado_con_formulario: la de riesgo controlado no se responde aquí', async () => {
    const view = await scene({ route: reviewing(5) });
    await ready(view, 5);
    expect(part(view, 'read')?.dataset.standing).toBe('controlled');
    fireEvent.keyDown(need(part(view, 'panel')), { key: '1' });
    expect(view.container.querySelector('[data-answer], textarea')).toBeNull();
    expect(part(view, 'change')).toBeNull();
    // Ni cola: no espera nada de la persona.
    expect(part(view, 'left')).toBeNull();
  });

  it('m_cerrada_con_formulario: la cerrada con firma enseña su cierre y no se cambia', async () => {
    const view = await scene({ route: reviewing(6) });
    await ready(view, 6);
    expect(title(view)).toBe(text('scr13_steps.closure.title_done'));
    fireEvent.click(one(view, '[data-step="answer"]:is(button)'));
    expect(part(view, 'read')?.dataset.standing).toBe('closed');
    fireEvent.keyDown(need(part(view, 'panel')), { key: '1' });
    expect(view.container.querySelector('[data-answer], textarea')).toBeNull();
    expect(part(view, 'change')).toBeNull();
  });

  it('m_estado_del_dia: el estado y «cerrada» los dice el servidor, no el día descargado', async () => {
    const view = await scene({
      route: reviewing(1),
      detail: { lifecycle_state: 'closed', classification_outcome: 'confirmed' },
    });
    await ready(view, 1);
    const chip = need(part(view, 'state'));
    expect(chip.dataset.state).toBe('confirmed');
    expect(chip.textContent).toBe(text('scr13_day.state.closed'));
    expect(title(view)).toBe(text('scr13_steps.closure.title_done'));
    expect(view.container.querySelector('[data-answer]')).toBeNull();
  });

  it('m_fotos_sin_permiso: sin evidence.read no se pide ninguna foto, y se dice', async () => {
    const view = await scene({
      route: reviewing(1),
      permissions: COORDINATOR.filter((key) => key !== 'evidence.read'),
      detail: { records: detail().records },
    });
    const asked: string[] = [];
    server.events.on('request:start', ({ request }) => {
      if (request.url.includes('/photos/')) asked.push(request.url);
    });
    await ready(view, 1);
    expect(
      within(need(part(view, 'finding_photo'))).getByText(
        text('episode_photo_panel.finding.no_permission'),
      ),
    ).toBeDefined();
    expect(asked).toEqual([]);
  });

  it('en revisión, lleva a su cola con la detección señalada', async () => {
    const view = await scene({
      route: reviewing(1),
      permissions: [...COORDINATOR, 'review_queue.read', 'review_queue.resolve'],
      detail: { lifecycle_state: 'in_review', subject_kind: 'detection' },
    });
    await ready(view, 1);
    expect(part(view, 'read')?.dataset.standing).toBe('in_review');
    expect(view.container.querySelector('[data-answer]')).toBeNull();
    fireEvent.click(need(part(view, 'review_queue')));
    expect(screen.getByTestId('elsewhere').textContent).toContain('"detection":');
  });

  it('m_sin_permiso: quien no clasifica la ve sin formulario', async () => {
    const view = await scene({
      route: reviewing(1),
      permissions: ['metrics.read', 'findings.read'],
    });
    await ready(view, 1);
    expect(part(view, 'read')?.dataset.standing).toBe('no_permission');
    expect(view.container.querySelector('[data-answer], form')).toBeNull();
  });

  it('m_sin_lectura: sin findings.read no se abre, ni se pide', async () => {
    const view = await scene({ route: reviewing(1), permissions: ['metrics.read'] });
    expect((await shown(view, 'not_in_day')).textContent).toBe(text('scr13_review.not_in_day'));
    expect(view.asked.detail).toEqual([]);
  });

  it('los datos salen del día: exposición, entradas, velocidad y lo de alrededor', async () => {
    const view = await scene({ route: reviewing(4), day: { gaps: [[485, 490]] } });
    await ready(view, 4);
    const fact = (name: string) => one(view, `[data-fact="${name}"] dd`).textContent;
    expect(fact('exposure')).toBe(duration(480_000));
    expect(fact('entries')).toBe(counted('scr13_review.fact.times', 1));
    expect(fact('more')).toBe(text('scr13_review.fact.yes'));
    const around = need(part(view, 'around'));
    expect(around.querySelectorAll('[data-mine]')).toHaveLength(2);
    expect(around.querySelectorAll('[data-mine="true"]')).toHaveLength(1);
    expect(around.querySelectorAll('[data-part="gap"]')).toHaveLength(1);
  });

  it('m_cifra_en_todas: en una larga, solo un minuto lleva su cifra', async () => {
    // Ocho minutos llenos: todos miden lo mismo.
    const view = await scene({
      route: reviewing(4),
      presence: (points) =>
        points.flatMap((point) =>
          point.observation === 4
            ? Array.from({ length: 8 }, (_, n) => ({
                ...point,
                at: point.at + n,
                measured_ms: 60_000,
              }))
            : [point],
        ),
    });
    await ready(view, 4);
    const around = need(part(view, 'around'));
    expect(around.querySelectorAll('[data-mine="true"]').length).toBeGreaterThan(1);
    expect(around.querySelectorAll('g > text')).toHaveLength(1);
  });

  it('dos en el mismo minuto se distinguen por sus segundos y se responden una a una', async () => {
    const twins: readonly Seen[] = [
      { at: 500, state: 'pending', seconds: 10 },
      { at: 500, state: 'pending', seconds: 8 },
    ];
    const view = await scene({
      seen: twins,
      route: reviewing(0),
      presence: (points) => points.filter((point) => point.observation === 0),
    });
    await ready(view, 0);
    expect(need(part(view, 'review')).querySelector('h2')?.textContent).toContain('08:20:00');
    // Lo medido en ese minuto está en una de las dos: la otra lo dice, en vez de una raya muda.
    expect(part(view, 'shared_minute')).toBeNull();
    respond(view);
    fireEvent.click(submit(view));
    await ready(view, 1);
    expect(part(view, 'shared_minute')?.textContent).toBe(text('scr13_review.fact.shared'));
  });

  it('m_unipersonal_al_minuto: una zona de una sola persona, por ventanas', async () => {
    const view = await scene({ route: reviewing(3), single: true });
    await ready(view, 3);
    expect(need(part(view, 'review')).querySelector('h2')?.textContent).toContain('08:20–09:20');
    expect(part(view, 'around')).toBeNull();
    expect(view.container.querySelector('[data-fact="entries"]')).toBeNull();
    expect(part(view, 'single')?.textContent).toBe(
      fill('scr13_review.fact.single', { window: duration(3_600_000) }),
    );
  });

  it('sin fotos, lo dice y lo demás sigue', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    const photo = need(part(view, 'finding_photo'));
    expect(within(photo).getByText(text('episode_photo_panel.finding.none'))).toBeDefined();
    expect(view.container.querySelectorAll('[data-answer]')).toHaveLength(3);
  });
});
