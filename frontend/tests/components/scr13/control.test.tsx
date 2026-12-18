/**
 * A-143 · El control temporal dentro del paso 3: qué protege mientras llega la solución definitiva. El
 * envío (doble clic, respuesta perdida, irse y volver) lo prueba `steps.test.tsx` con los demás. Cada
 * garantía lleva el nombre de su mutación.
 */
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { dayAfter, reviewDays } from '@/pages/scr13/metrics/review/control';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { changeDate } from '../../support/dateFields';
import { findingId } from '../../support/measured';
import { USER_B } from '../../support/session';
import { server } from '../../msw/server';
import { ACTION_BODY, EVIDENCE_BODY, store } from './loop_server';
import {
  beat,
  COORDINATOR,
  need,
  one,
  part,
  ready,
  reviewing,
  scene,
  shown,
  submit,
  title,
  type Scene,
  type View,
} from './review_support';
import { WAIT } from './support';

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});

const ID = findingId(2);
type Loop = View['loop'];
const acted = (loop: Loop) => loop.assign(ID, ACTION_BODY, USER_B);
const CONTROL = { works_on_site: true, protection: 'restricted_access', missing: 'purchase' };
const option = (view: View, group: string, value: string) =>
  one(view, `[data-part="${group}"] [data-option="${value}"]`);

async function opened(options: Scene = {}) {
  const view = await scene({ route: reviewing(2), before: acted, ...options });
  await ready(view, 2);
  fireEvent.click(await shown(view, 'control_open'));
  await shown(view, 'control_form');
  return view;
}
function answer(view: View) {
  fireEvent.click(option(view, 'protection', 'restricted_access'));
  fireEvent.click(option(view, 'works', 'yes'));
  fireEvent.click(option(view, 'missing', 'machine_stop'));
}
const sentControl = async (view: View) => {
  await waitFor(() => {
    expect(view.loop.sentOf('control')).toHaveLength(1);
  }, WAIT);
  return need(view.loop.sentOf('control')[0]).body;
};

describe('El control temporal', { timeout: 60_000 }, () => {
  it('registra lo elegido y el caso sigue abierto, a la espera de su evidencia', async () => {
    const view = await opened();
    expect(title(view)).toBe(text('scr13_control.title_new'));
    expect(part(view, 'if_serious')?.textContent).toBe(text('scr13_control.if_serious'));
    expect(await axe(view.container)).toHaveNoViolations();
    answer(view);
    fireEvent.click(submit(view));
    expect(await sentControl(view)).toEqual({
      works_on_site: true,
      protection: 'restricted_access',
      protection_detail: null,
      missing: 'machine_stop',
      missing_detail: null,
      review_days: null,
      previous_control_id: null,
      photo: null,
    });
    const box = await shown(view, 'control');
    expect(part(view, 'protects')?.textContent).toContain(
      label('interim_protection', 'restricted_access'),
    );
    expect(box.textContent).toContain(text('scr13_control.still_open'));
    // m_cierra: no da por hecha la evidencia ni ofrece firmar.
    expect(title(view)).toBe(text('scr13_steps.evidence.title_todo'));
    expect((await shown(view, 'registered')).textContent).toContain('El caso sigue abierto');
    // m_control_debajo: el control va antes que el formulario de la evidencia.
    const form = one(view, 'textarea[name="description"]');
    expect(box.compareDocumentPosition(form) & Node.DOCUMENT_POSITION_FOLLOWING).not.toBe(0);
    // m_aviso_que_tapa: con la observación abierta, el aviso no se queda pegado encima.
    const notices = view.container.querySelector<HTMLElement>('[data-pinned]');
    expect(notices?.dataset.pinned).toBe('false');
    const here = dirname(fileURLToPath(import.meta.url));
    const css = readFileSync(
      resolve(here, '../../../src/pages/scr13/metrics/metrics.module.css'),
      'utf8',
    );
    expect(css).toMatch(/\.notices\[data-pinned='false'\] \{\s*position: static;/);
  });

  it('m_sin_comprobar: con «No, o no lo sé» dice qué hacer y no hay qué enviar', async () => {
    const view = await opened();
    answer(view);
    fireEvent.click(option(view, 'works', 'no'));
    const alert = need(part(view, 'unsafe'));
    expect(alert.getAttribute('role')).toBe('alert');
    expect(alert.textContent).toContain(text('scr13_control.unsafe_next'));
    expect(view.container.querySelector('[data-part="submit"]')).toBeNull();
    expect(await axe(view.container)).toHaveNoViolations();
    act(() => {
      (need(part(view, 'control_form')) as HTMLFormElement).requestSubmit();
    });
    await beat();
    expect(view.loop.posted).toEqual([]);
    // Lo demás no se pierde si resulta que sí funciona.
    fireEvent.click(option(view, 'works', 'yes'));
    expect(option(view, 'missing', 'machine_stop').getAttribute('aria-pressed')).toBe('true');
  });

  it('m_elegido_solo: nada viene elegido, y lo que falta se dice junto a su pregunta', async () => {
    const view = await opened();
    expect(
      view.container.querySelectorAll('[data-part="control_form"] [aria-pressed="true"]'),
    ).toHaveLength(1); // solo la revisión de siempre
    fireEvent.click(submit(view));
    for (const name of ['protection', 'works', 'missing'])
      expect(part(view, `missing_${name}`)?.textContent).toBe(
        text(`scr13_control.missing.${name}`),
      );
    fireEvent.click(option(view, 'missing', 'other'));
    expect(part(view, 'missing_missing')).toBeNull();
    expect(part(view, 'control_form')?.textContent).toContain(
      text('scr13_control.missing.missing_detail'),
    );
    await beat();
    expect(view.loop.posted).toEqual([]);
  });

  it('m_revision_larga: otra fecha vale hasta 30 días; más tarde, o ya pasada, no', async () => {
    const view = await opened();
    answer(view);
    fireEvent.click(option(view, 'when', 'other'));
    const day = () => one(view, '[data-part="date_input"] input[type="text"]');
    for (const wrong of ['2026-04-11', '2026-03-11']) {
      changeDate(day(), wrong);
      fireEvent.click(submit(view));
      expect(part(view, 'missing_when')).not.toBeNull();
    }
    changeDate(day(), '2026-04-10');
    expect(part(view, 'missing_when')).toBeNull();
    fireEvent.click(submit(view));
    expect((await sentControl(view)).review_days).toBe(30);
  });

  it('m_comprobacion_heredada: revisarlo trae lo anterior, menos haberlo comprobado', async () => {
    const view = await opened({
      before: (loop) => {
        acted(loop);
        loop.protect(ID, CONTROL, USER_B);
      },
    });
    expect(title(view)).toBe(text('scr13_control.title_again'));
    expect(option(view, 'protection', 'restricted_access').getAttribute('aria-pressed')).toBe(
      'true',
    );
    expect(option(view, 'works', 'yes').getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(submit(view));
    expect(part(view, 'missing_works')).not.toBeNull();
    fireEvent.click(option(view, 'works', 'yes'));
    fireEvent.click(submit(view));
    const body = await sentControl(view);
    const [first] = view.loop.records
      .filter(({ record_type }) => record_type === 'interim_control_recorded')
      .map(({ content }) => (content as { control_id: string }).control_id);
    expect(body.previous_control_id).toBe(first);
  });

  it('m_control_heredado: el de una acción anterior no protege a la nueva', async () => {
    const view = await scene({
      route: reviewing(2),
      before: (loop) => {
        acted(loop);
        loop.protect(ID, CONTROL, USER_B);
        acted(loop);
      },
    });
    await ready(view, 2);
    expect((await shown(view, 'control_open')).textContent).toBe(text('scr13_control.open'));
    expect(part(view, 'control')).toBeNull();
  });

  it('m_revision_callada: si había que revisarlo, lo dice', async () => {
    const view = await scene({
      route: reviewing(2),
      before: (loop) => {
        acted(loop);
        loop.protect(ID, { ...CONTROL, review_due_at: '2026-03-10T15:00:00.000Z' }, USER_B);
      },
    });
    await ready(view, 2);
    expect((await shown(view, 'control_late')).textContent).toContain('10 de marzo');
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_foto_cierra: su foto va con el control y no cuenta como evidencia de la solución', async () => {
    server.use(...store(Promise.resolve()));
    const view = await opened();
    answer(view);
    const photo = need(part(view, 'control_photo')) as HTMLDetailsElement;
    expect(photo.open).toBe(false);
    photo.open = true;
    fireEvent.change(one(view, 'input[type="file"]'), {
      target: { files: [new File(['abc'], 'cadena.png', { type: 'image/png' })] },
    });
    // Elegida y sin declarar, no se registra un control que parecería llevarla.
    fireEvent.click(submit(view));
    expect(await shown(view, 'undeclared_photo')).not.toBeNull();
    fireEvent.click(one(view, '[data-part="control_photo"] input[type="checkbox"]'));
    await shown(view, 'attachments');
    fireEvent.click(submit(view));
    const body = await sentControl(view);
    // En la misma petición: si el control se rechaza, no queda una foto suelta que deje cerrar.
    expect(view.loop.sentOf('evidence')).toEqual([]);
    expect(body.photo).toMatchObject({
      description: expect.stringContaining('Control temporal') as string,
      performed_by_role: text('scr13_control.photo_who'),
      attachment: { filename: 'cadena.png', no_identifiable_person_declared: true },
    });
    await shown(view, 'control');
    expect(title(view)).toBe(text('scr13_steps.evidence.title_todo'));
  });

  it('m_foto_suelta: rechazado el control no queda ninguna foto, y sin ella se registra igual', async () => {
    server.use(...store(Promise.resolve()));
    const view = await opened();
    answer(view);
    (need(part(view, 'control_photo')) as HTMLDetailsElement).open = true;
    fireEvent.change(one(view, 'input[type="file"]'), {
      target: { files: [new File(['abc'], 'cadena.png', { type: 'image/png' })] },
    });
    fireEvent.click(
      await waitFor(() => one(view, '[data-part="control_photo"] input[type="checkbox"]')),
    );
    await shown(view, 'attachments');
    view.loop.refuseOnce('control', 'loop_person_attribution_detected');
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(view.loop.sentOf('control')).toHaveLength(1);
      expect(submit(view).matches(':disabled')).toBe(false);
    }, WAIT);
    expect(view.loop.sentOf('evidence')).toEqual([]);
    expect(
      view.loop.records.filter(({ record_type }) => record_type === 'action_evidence_added'),
    ).toEqual([]);
    fireEvent.click(
      within(need(part(view, 'attachments'))).getByRole('button', {
        name: text('scr13_steps.evidence.remove_photo'),
      }),
    );
    fireEvent.click(submit(view));
    await shown(view, 'control');
    expect(view.loop.sentOf('control').map(({ body }) => body.photo === null)).toEqual([
      false,
      true,
    ]);
    expect(title(view)).toBe(text('scr13_steps.evidence.title_todo'));
  });

  it('m_reabre_al_recargar: registrado, la dirección ya no pide el formulario', async () => {
    const view = await scene({
      route: reviewing(2),
      state: { control: true },
      before: acted,
    });
    await ready(view, 2);
    await shown(view, 'control_form');
    answer(view);
    fireEvent.click(submit(view));
    await shown(view, 'control');
    await waitFor(() => {
      expect(JSON.parse(screen.getByTestId('state').textContent)).toMatchObject({ control: false });
    }, WAIT);
  });

  it('con la evidencia registrada y sin firmar, el control también se puede revisar', async () => {
    const view = await scene({
      route: reviewing(2),
      before: (loop) => {
        acted(loop);
        loop.protect(ID, CONTROL, USER_B);
        loop.prove(ID, EVIDENCE_BODY, USER_B);
      },
    });
    await ready(view, 2);
    await waitFor(() => {
      expect(title(view)).toBe(text('scr13_steps.closure.title_todo'));
    }, WAIT);
    fireEvent.click(one(view, 'button[data-step="evidence"]'));
    fireEvent.click(await shown(view, 'control_open'));
    await shown(view, 'control_form');
  });

  it('sin actions.manage, el control se ve y no se ofrece', async () => {
    const view = await scene({
      route: reviewing(2),
      permissions: COORDINATOR.filter((key) => key !== 'actions.manage'),
      before: (loop) => {
        acted(loop);
        loop.protect(ID, CONTROL, USER_B);
      },
    });
    await ready(view, 2);
    await shown(view, 'control');
    expect(part(view, 'control_open')).toBeNull();
  });
});

describe('Las fechas de la revisión', () => {
  it('cuenta días de la planta, y `null` si no vale', () => {
    const on = (reviewDay: string | null) => reviewDays({ reviewDay }, '2026-12-20', 30);
    expect(on(null)).toBeUndefined();
    expect(on('2026-12-21')).toBe(1);
    expect(on('2027-01-19')).toBe(30);
    expect(on('2027-01-20')).toBeNull();
    expect(on('2026-12-20')).toBeNull();
    expect(on('')).toBeNull();
    expect(dayAfter('2026-12-20', 15)).toBe('2027-01-04');
  });
});
