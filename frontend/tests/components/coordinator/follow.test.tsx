/**
 * Al terminar las de un día, el coordinador SST sigue con las que quedan de otros sin volver al
 * inicio (A-141): sus pendientes suelen ser de varios días atrás.
 */
import { fireEvent, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { beforeEach, describe, expect, it } from 'vitest';

import type { PendingWork } from '@/ports/scr08Pending';

import { server } from '../../msw/server';
import { findingId } from '../../support/measured';
import {
  COORDINATOR,
  one,
  part,
  ready,
  respond,
  reviewing,
  scene,
  shown,
  submit,
} from '../scr13/review_support';
import { API, WAIT } from '../scr13/support';
import { OLDEST, workOf } from './support';

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});

async function answered(work: PendingWork, role: 'administrator' | 'coordinator_sst') {
  let asked = 0;
  server.use(
    http.get(`${API}/loop/pending`, () => {
      asked += 1;
      return HttpResponse.json(work);
    }),
  );
  const view = await scene({
    route: reviewing(0),
    seen: [{ at: 8, state: 'pending', seconds: 10 }],
    permissions: COORDINATOR,
    role,
  });
  await ready(view, 0);
  respond(view);
  fireEvent.click(submit(view));
  await shown(view, 'registered');
  return { view, asked: () => asked };
}

describe('después de la última del día', { timeout: 40_000 }, () => {
  it('m_termina_en_el_dia: ofrece las que quedan de otros días, contadas otra vez', async () => {
    const { view, asked } = await answered(workOf({ to_review: 11 }), 'coordinator_sst');
    const link = await shown(view, 'other_days');
    expect(link.textContent).toBe('Seguir con las 11 que quedan ›');
    expect(link.getAttribute('href')).toContain(`ver=${OLDEST.finding_state_id}`);
    expect(asked()).toBeGreaterThan(1);
  });

  it('m_sigue_con_cero: sin más por revisar no ofrece seguir, aunque haya dudosas', async () => {
    const { view } = await answered(
      workOf({ to_review: 0, first_to_review: null, doubtful: 2 }),
      'coordinator_sst',
    );
    await waitFor(() => {
      expect(one(view, '[data-part="registered"]')).not.toBeNull();
    }, WAIT);
    expect(part(view, 'other_days')).toBeNull();
  });

  it('m_cuenta_sin_actualizar: si el recuento aún trae la recién respondida, no vuelve a ella', async () => {
    const { view } = await answered(
      workOf({ first_to_review: { ...OLDEST, finding_state_id: findingId(0) } }),
      'coordinator_sst',
    );
    expect(part(view, 'other_days')).toBeNull();
  });

  it('a otro rol no se le ofrece ni se le cuenta', async () => {
    const { view, asked } = await answered(workOf(), 'administrator');
    expect(part(view, 'other_days')).toBeNull();
    expect(asked()).toBe(0);
  });
});
