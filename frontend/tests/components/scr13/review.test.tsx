/**
 * A-139 · Clasificar desde el día: la observación con sus fotos, «¿Pasó de verdad?» y la vuelta al
 * mismo punto. Cada garantía lleva el nombre de su mutación (`m_…`).
 */
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { counted, duration, fill } from '@/pages/scr13/metrics/format';
import { stateName } from '@/pages/scr13/metrics/marks';
import { OUTCOMES, reasonCategories, CLASSIFICATION_REASON_LIMITS } from '@/ports/scr09Classify';
import { suggestionsOf } from '@/pages/scr13/metrics/review/Question';
import { hasText, text } from '@/texts';
import { findingId, MEASURED_DAY, type Seen } from '../../support/measured';
import {
  COORDINATOR,
  need,
  one,
  part,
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
  ZONE_DAY,
} from './review_support';
import { WAIT, ZONE } from './support';

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});

const quiet = (value: string) => value.toLocaleLowerCase('es-CO');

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
    // Los puntos: todas menos la de riesgo controlado, con su estado.
    const dots = [...view.container.querySelectorAll<HTMLElement>('[data-dot]')];
    expect(dots.map((dot) => dot.dataset.dot)).toEqual([
      'false_alarm',
      'pending',
      'confirmed',
      'pending',
      'pending',
      'confirmed',
    ]);
    expect(dots[1]?.getAttribute('aria-current')).toBe('true');
    expect(part(view, 'left')?.textContent).toBe(counted('scr13_review.left', 3));
    expect(await axe(view.container)).toHaveNoViolations();

    fireEvent.click(need(part(view, 'next')));
    await ready(view, 2);
    expect(view.asked.detail).toEqual([findingId(1), findingId(2)]);
  });

  it('cada porqué tiene sus palabras y cada respuesta, una frase que el servidor admite', () => {
    for (const outcome of OUTCOMES) {
      for (const category of reasonCategories(outcome).values)
        expect(hasText(`scr13_review.why.${category}`), category).toBe(true);
      const sentences = suggestionsOf(outcome);
      expect(sentences.length, outcome).toBeGreaterThan(0);
      for (const sentence of sentences)
        expect(sentence.length).toBeGreaterThanOrEqual(CLASSIFICATION_REASON_LIMITS.minLength);
    }
  });

  it('m_frase_rellenada: la frase sugerida solo se añade al pulsarla, y se puede editar', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    expect(view.container.querySelector('textarea')).toBeNull();
    fireEvent.click(one(view, '[data-answer="false_positive"]'));
    expect(textarea(view).value).toBe('');
    const suggestion = (index: number) =>
      need(view.container.querySelectorAll('[data-part="suggestion"]')[index]);
    fireEvent.click(suggestion(0));
    const added = text('scr13_review.suggestion.false_positive_1');
    expect(textarea(view).value).toBe(added);
    fireEvent.click(suggestion(0));
    expect(textarea(view).value).toBe(added);
    fireEvent.change(textarea(view), { target: { value: `${added} Lo digo yo.` } });
    fireEvent.click(suggestion(1));
    expect(textarea(view).value).toBe(
      `${added} Lo digo yo. ${text('scr13_review.suggestion.false_positive_2')}`,
    );
    // Lo propio se queda al cambiar de respuesta; el porqué se elige otra vez.
    fireEvent.click(one(view, '[data-category="no_person_present"]'));
    fireEvent.click(one(view, '[data-answer="confirmed"]'));
    expect(textarea(view).value).toContain('Lo digo yo.');
    expect(view.container.querySelector('[data-category][aria-pressed="true"]')).toBeNull();
    // Si solo eran frases sugeridas, dirían lo contrario: se van.
    fireEvent.change(textarea(view), { target: { value: '' } });
    fireEvent.click(suggestion(0));
    fireEvent.click(one(view, '[data-answer="false_positive"]'));
    expect(textarea(view).value).toBe('');
  });

  it('sin porqué o con una frase corta no se envía, y se dice qué falta', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    fireEvent.click(one(view, '[data-answer="confirmed"]'));
    fireEvent.click(submit(view));
    expect(part(view, 'missing_why')?.textContent).toBe(text('scr13_review.why.missing'));
    fireEvent.click(one(view, '[data-category="guard_bypassed"]'));
    fireEvent.change(textarea(view), { target: { value: 'Muy corta' } });
    fireEvent.click(submit(view));
    expect(part(view, 'local_error')).not.toBeNull();
    expect(view.posted).toEqual([]);
  });

  it('m_siguiente_equivocada: registrar pasa a la siguiente por revisar, con su comprobante', async () => {
    const view = await scene({ route: reviewing(1) });
    await ready(view, 1);
    expect(submitTextOf(view, 'confirmed')).toBe(text('scr13_review.submit.next'));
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
      `${fill('scr13_review.done', { time: '01:22', state: quiet(stateName('confirmed')) })} ${counted('scr13_review.done.left', 2)}`,
    );
    expect(part(view, 'left')?.textContent).toBe(counted('scr13_review.left', 2));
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
    fireEvent.click(need(view.container.querySelectorAll('[data-dot]')[0]));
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
    expect(title(view)).toBe(stateName('confirmed'));
    expect(view.container.querySelector('[data-answer]')).toBeNull();
    expect(part(view, 'action')?.getAttribute('href')).toBe(`/findings/${findingId(2)}/loop`);
    expect(await axe(view.container)).toHaveNoViolations();
    fireEvent.click(need(part(view, 'change')));
    expect(title(view)).toBe(text('scr13_review.adjust.title'));
    expect(part(view, 'suspends')?.textContent).toContain(text('scr09.classify.suspends'));
    // La respuesta anterior sigue a la vista.
    expect(part(view, 'history')?.querySelectorAll('li')).toHaveLength(1);
    expect(view.posted).toEqual([]);
    respond(view, 'false_positive', 'no_person_present');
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
    await shown(view, 'observations');
    expect(view.posted.at(-1)?.body.reinforced_reason).toBe(true);
    expect(one(view, '[data-index="2"]').dataset.state).toBe('false_alarm');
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
      expect(part(view, 'left')?.textContent).toBe(counted('scr13_review.left', 2));
    }, WAIT);
    fireEvent.click(one(view, 'input[name="reinforced_reason"]'));
    fireEvent.click(submit(view));
    await shown(view, 'observations');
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
    respond(view, 'false_positive', 'no_person_present');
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
    fireEvent.click(need(part(view, 'next')));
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
    fireEvent.keyDown(need(part(view, 'next')), { key: '1' });
    fireEvent.keyDown(panel, { key: '1', ctrlKey: true });
    expect(pressed()).toBeUndefined();
    fireEvent.keyDown(panel, { key: '2' });
    expect(pressed()).toBe('false_positive');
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
    expect(title(view)).toBe(stateName('confirmed'));
    await waitFor(() => {
      expect(view.asked.day).toBe(2);
      expect(one(view, '[data-dot][aria-current="true"]').dataset.dot).toBe('confirmed');
    }, WAIT);
    expect(view.asked.detail).toHaveLength(1);
  });
});

describe('Clasificar desde el día · solo consulta', { timeout: 60_000 }, () => {
  it.each([
    [5, 'controlled'],
    [6, 'closed'],
  ] as const)(
    'm_controlado_con_formulario: la %i (%s) no se responde aquí',
    async (id, standing) => {
      const view = await scene({ route: reviewing(id) });
      await ready(view, id);
      expect(part(view, 'read')?.dataset.standing).toBe(standing);
      fireEvent.keyDown(need(part(view, 'panel')), { key: '1' });
      expect(view.container.querySelector('[data-answer], textarea')).toBeNull();
      expect(part(view, 'change')).toBeNull();
    },
  );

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

  it('dos en el mismo minuto se distinguen por sus segundos y se responden una a una', async () => {
    const twins: readonly Seen[] = [
      { at: 500, state: 'pending', seconds: 10 },
      { at: 500, state: 'pending', seconds: 8 },
    ];
    const view = await scene({ seen: twins, route: reviewing(0) });
    await ready(view, 0);
    expect(view.container.querySelector('[data-dot]')?.getAttribute('aria-label')).toBe(
      fill('scr13_review.dot', { time: '08:20:00', state: stateName('pending') }),
    );
    respond(view);
    fireEvent.click(submit(view));
    await ready(view, 1);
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
