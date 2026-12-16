/**
 * Al terminar la cola que se abrió en «Pendientes» se vuelve a esa lista (A-141): en la misma pestaña y
 * zona, con lo último que quedó registrado a la vista, sin contarla ya entre las que faltan y con
 * «Corregir». Al volver a «Avisos» también se dice, una sola vez.
 */
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { beforeEach, describe, expect, it } from 'vitest';

import Pending from '@/pages/scr08/pending';
import Notifications from '@/pages/scr15/list';
import { text } from '@/texts';

import { server } from '../../msw/server';
import { findingId, MEASURED_DAY, type Seen } from '../../support/measured';
import {
  gate,
  need,
  part,
  ready,
  respond,
  reviewing,
  scene,
  shown,
  submit,
  type View,
} from '../scr13/review_support';
import { API, WAIT, ZONE } from '../scr13/support';
import { row } from './lists_support';
import { COORDINATOR } from './support';

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});

const SEEN: readonly Seen[] = [
  { at: 500, state: 'pending', seconds: 12 },
  { at: 620, state: 'pending', seconds: 9 },
];
const stop = (id: number) => ({ id: findingId(id), zoneId: ZONE, day: MEASURED_DAY });
const where = () => screen.getByTestId('where').textContent;
const tab = (view: View) =>
  view.container.querySelector<HTMLElement>('[data-tab="to_review"] [data-value]')?.dataset.value;

/** La última de la cola, abierta desde «Pendientes», que tarda en volver a contarse. */
async function last() {
  const counting = gate();
  let asked = 0;
  server.use(
    http.get(`${API}/loop/findings`, async () => {
      asked += 1;
      // La segunda lectura llega tarde: mientras, la lista es la de antes.
      if (asked > 1) await counting.wait;
      return HttpResponse.json({
        items:
          asked > 1
            ? [row(1, `${MEASURED_DAY}T10:20`)]
            : [0, 1].map((n) => row(n, `${MEASURED_DAY}T08:20`)),
        zones: [],
        partitions: [],
        next_cursor: null,
      });
    }),
  );
  const view = await scene({
    entry: '/pending',
    extra: [{ path: '/pending', element: <Pending /> }],
    seen: SEEN,
    permissions: COORDINATOR,
    role: 'coordinator_sst',
  });
  await shown(view, 'group');
  expect(tab(view)).toBe('2');
  fireEvent.click(need(view.container.querySelector(`[data-row="${findingId(0)}"] a`)));
  await ready(view, 0);
  return { view, counting };
}

describe('al volver a «Pendientes»', { timeout: 40_000 }, () => {
  it('m_vuelta_callada: registrar y volver enseña el aviso, y la registrada ya no cuenta', async () => {
    const { view, counting } = await last();
    expect(part(view, 'back')?.textContent).toContain(text('coordinator.menu.pending'));
    respond(view);
    fireEvent.click(submit(view));
    // Queda otra en la cola: sigue con ella, y de ahí se vuelve.
    await ready(view, 1);
    fireEvent.click(need(part(view, 'back')));
    const group = await shown(view, 'group');
    expect(where()).toBe(`/pending?t=to_review&obs=${findingId(1)}`);
    expect(group.dataset.group).toBe('to_review');
    expect(tab(view)).toBe('2');
    counting.open();
    await waitFor(() => {
      expect(tab(view)).toBe('1');
    }, WAIT);
  });

  it('m_aviso_perdido: tras la última, el aviso dice cuál fue, y «Corregir» la abre', async () => {
    const counting = gate();
    let asked = 0;
    server.use(
      http.get(`${API}/loop/findings`, async () => {
        asked += 1;
        await counting.wait;
        return HttpResponse.json({
          items: [row(0, `${MEASURED_DAY}T08:20`)],
          zones: [],
          partitions: [],
          next_cursor: null,
        });
      }),
    );
    const view = await scene({
      route: reviewing(0),
      state: {
        origin: {
          from: 'pending',
          view: `t=to_review&z=${ZONE}`,
          queue: { kind: 'pending', stops: [stop(0)] },
        },
      },
      extra: [{ path: '/pending', element: <Pending /> }],
      seen: SEEN,
      permissions: COORDINATOR,
      role: 'coordinator_sst',
    });
    await ready(view, 0);
    respond(view);
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(where()).toBe(`/pending?t=to_review&z=${ZONE}&obs=${findingId(0)}`);
    }, WAIT);
    const notice = await shown(view, 'registered');
    expect(notice.dataset.kind).toBe('answer');
    expect(notice.textContent).toContain('Zona sintética 1');
    // El aviso viene con la navegación y la lista se pide después: se espera a que se pida.
    await waitFor(() => {
      expect(asked).toBeGreaterThan(0);
    }, WAIT);
    counting.open();
    await shown(view, 'group');
    fireEvent.click(need(part(view, 'change_answer')));
    await ready(view, 0);
    // Se abre ya para cambiarla, y el aviso no se repite.
    await waitFor(() => {
      expect(view.container.querySelector('[data-answer]')).not.toBeNull();
    }, WAIT);
    expect(part(view, 'registered')).toBeNull();
  });
});

describe('al volver a «Avisos»', { timeout: 40_000 }, () => {
  it('m_aviso_mudo: dice lo que quedó registrado, una sola vez, y «Corregir» lo abre', async () => {
    const notice = { id: findingId(700), pages: 1 };
    server.use(
      http.get(`${API}/notifications`, () => HttpResponse.json({ items: [], next_after: null })),
    );
    const view = await scene({
      route: reviewing(0),
      state: { origin: { from: 'notices', notice } },
      extra: [{ path: '/notifications', element: <Notifications /> }],
      seen: SEEN.slice(0, 1),
      permissions: [...COORDINATOR, 'notifications.read'],
      role: 'coordinator_sst',
    });
    const back = async () => {
      await waitFor(() => {
        expect(where()).toBe('/notifications');
      }, WAIT);
    };
    await ready(view, 0);
    respond(view);
    fireEvent.click(submit(view));
    await back();
    const told = await shown(view, 'registered');
    expect(told.dataset.kind).toBe('answer');
    expect(told.textContent).toContain('Zona sintética 1');
    fireEvent.click(need(part(view, 'change_answer')));
    await ready(view, 0);
    await waitFor(() => {
      expect(view.container.querySelector('[data-answer]')).not.toBeNull();
    }, WAIT);
    expect(part(view, 'registered')).toBeNull();
    // Se vuelve sin registrar nada más: ya se dijo.
    fireEvent.click(need(part(view, 'back')));
    await back();
    await screen.findByText(text('scr15_notices.none_asks'), {}, WAIT);
    expect(part(view, 'registered')).toBeNull();
  });
});
