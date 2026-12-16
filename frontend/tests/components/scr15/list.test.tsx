/** Lista propia: cursor, destinos, acciones unitarias, estados y árbol accesible. */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import { MemoryRouter, matchPath } from 'react-router';
import { SCREENS } from '@/app/screens';
import { NotificationView, notificationDestination } from '@/pages/scr15/NotificationView';
import { text } from '@/texts';
import { settle } from '../../support/queryCache';
import type { Notification } from '@/ports/scr15Notifications';
import { CURSOR, ID, INSTANT, SECOND, WAIT, apiError, notification, setup } from './support';

describe('SCR-15 lista', { timeout: 60_000 }, () => {
  it('«Marcar todas como leídas» marca una a una las sin leer cargadas, sin operación por lote', async () => {
    const { calls } = await setup({ items: [notification(), notification(SECOND)] });
    const all = await screen.findByRole(
      'button',
      { name: `${text('scr15.mark_all_read')} (2)` },
      WAIT,
    );
    fireEvent.click(all);
    await waitFor(() => {
      expect(calls.marks).toEqual([ID, SECOND]);
    }, WAIT);
  });

  it('una fila: un clic produce exactamente un POST y actualiza la campana', async () => {
    const { calls, view } = await setup({
      withBell: true,
      items: [notification(), notification(SECOND)],
    });
    const rows = await screen.findAllByRole('listitem', {}, WAIT);
    expect(rows).toHaveLength(2);
    const [untouched, clicked] = rows;
    if (untouched === undefined || clicked === undefined) throw new Error('Faltan los dos avisos');
    const clickedRow = within(clicked);
    const untouchedRow = within(untouched);
    const button = clickedRow.getByRole('button', { name: text('scr15.mark_read') });
    await screen.findByText(`${text('scr15.unread')}: 2`, {}, WAIT);
    // Una sola actualización por página (VIG-364): la campana no repite «Actualizar» mientras
    // tiene recuento; solo la lista lo ofrece.
    expect(screen.getAllByRole('button').map((node) => node.textContent)).toEqual([
      text('components_status.refresh.button'),
      `${text('scr15.mark_all_read')} (2)`,
      text('scr15.mark_read'),
      text('scr15.mark_read'),
    ]);
    fireEvent.click(button);
    await waitFor(() => {
      expect(calls.marks).toEqual([SECOND]);
      expect(clickedRow.queryByRole('button', { name: text('scr15.mark_read') })).toBeNull();
      expect(untouchedRow.getByRole('button', { name: text('scr15.mark_read') })).toHaveProperty(
        'disabled',
        false,
      );
    }, WAIT);
    await screen.findByText(`${text('scr15.unread')}: 1`, {}, WAIT);
    expect(
      (await axe(view.container)).violations.filter(
        (v) => v.impact === 'serious' || v.impact === 'critical',
      ),
    ).toEqual([]);
  });

  it('no reintenta un POST fallido; conserva el aviso y permite reintento explícito', async () => {
    const { calls } = await setup({ markResponse: () => apiError(400, 'invalid_request') });
    fireEvent.click(await screen.findByRole('button', { name: text('scr15.mark_read') }, WAIT));
    await screen.findByRole('alert', {}, WAIT);
    expect(calls.marks).toEqual([ID]);
    expect(screen.getByRole('button', { name: text('scr15.mark_read') })).toHaveProperty(
      'disabled',
      false,
    );
  });

  it('deshabilita la acción mientras espera la respuesta', async () => {
    let resolve!: (response: Response) => void;
    const pending = new Promise<Response>((done) => {
      resolve = done;
    });
    const { calls } = await setup({ markResponse: () => pending });
    const button = await screen.findByRole('button', { name: text('scr15.mark_read') }, WAIT);
    fireEvent.click(button);
    await waitFor(() => {
      expect(button).toHaveProperty('disabled', true);
    }, WAIT);
    fireEvent.click(button);
    await act(async () => {
      resolve(new HttpResponse(null, { status: 204 }));
      await settle();
    });
    expect(calls.marks).toEqual([ID]);
  });

  it('cargar más usa next_after como after, acumula páginas y refresca sin duplicados', async () => {
    const { calls, clock } = await setup({ more: [notification(SECOND)] });
    fireEvent.click(
      await screen.findByRole('button', { name: text('components_structure.pager.next') }, WAIT),
    );
    await waitFor(() => {
      expect(screen.getAllByRole('listitem')).toHaveLength(2);
    }, WAIT);
    expect(calls.reads.map((url) => url.searchParams.get('after'))).toEqual([null, null, CURSOR]);
    expect(
      screen.queryByRole('button', { name: text('components_structure.pager.next') }),
    ).toBeNull();
    await act(async () => {
      clock.advance(60_000);
      await settle();
    });
    await waitFor(() => {
      expect(calls.reads).toHaveLength(5);
    }, WAIT);
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
  });

  it('no duplica filas si las páginas se solapan por una llegada concurrente', async () => {
    await setup({ more: [notification()] });
    fireEvent.click(
      await screen.findByRole('button', { name: text('components_structure.pager.next') }, WAIT),
    );
    await waitFor(() => {
      expect(
        screen.queryByRole('button', { name: text('components_structure.pager.next') }),
      ).toBeNull();
      expect(screen.getAllByRole('listitem')).toHaveLength(1);
    }, WAIT);
  });

  it('abre la pantalla origen y llega al formulario mediante navegación accesible', async () => {
    const { router } = await setup();
    fireEvent.click(await screen.findByRole('link', { name: text('scr15.open_origin') }, WAIT));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe(`/findings/${ID}`);
    }, WAIT);
    await act(async () => {
      await router.navigate('/notifications');
    });
    fireEvent.click(await screen.findByRole('link', { name: text('scr15.preferences') }, WAIT));
    await screen.findByRole('form', { name: text('scr15.preferences') }, WAIT);
  });

  it.each([
    ['finding', `/findings/${ID}`],
    ['queue_item', '/review-queue'],
    ['package', `/zones/monthly?package_id=${ID}`],
    ['export', `/exports?export_id=${ID}`],
    ['node', `/fleet/nodes/${ID}`],
    ['organization', '/admin/organization'],
  ])('resuelve el destino interno %s', (kind, expected) => {
    expect(
      notificationDestination({ ...notification(), deep_link_ref: { kind, id: ID } })?.to,
    ).toBe(expected);
    const pathname = new URL(expected, 'http://localhost').pathname;
    expect(
      SCREENS.flatMap((s) => s.route_groups.flatMap((g) => g.paths)).some(
        (path) => matchPath({ path, end: true }, pathname) !== null,
      ),
    ).toBe(true);
  });

  it('los avisos de acción abren el lazo del hallazgo, no el detalle de lectura', () => {
    expect(notificationDestination({ ...notification(), event_name: 'action_assigned' })?.to).toBe(
      `/findings/${ID}/loop`,
    );
  });

  it('sin nombre ni destino común de zona, no muestra UUID ni enlaza a transparencia', () => {
    const item = { ...notification(), deep_link_ref: { kind: 'zone', id: ID } };
    expect(notificationDestination(item)).toBeNull();
    const view = render(
      <MemoryRouter>
        <NotificationView item={item} timeZone="America/Bogota" />
      </MemoryRouter>,
    );
    expect(screen.queryByRole('link')).toBeNull();
    // VIG-366: sin fila de zona; ningún dato muestra el identificador.
    const values = Array.from(view.container.querySelectorAll('dd'), (dd) => dd.textContent);
    expect(values).not.toContain(ID);
    expect(Array.from(view.container.querySelectorAll('dt'), (dt) => dt.textContent)).toEqual([
      text('scr15.type'),
      text('scr15.level'),
      text('scr15.moment'),
      text('scr15.status'),
      text('scr15.origin'),
    ]);
    expect(screen.getByText(text('scr15.origin_unavailable'))).not.toBeNull();
  });

  it('no convierte kinds desconocidos en URL ni muestra cuerpo, imágenes o campos extra', () => {
    const item = {
      ...notification(),
      deep_link_ref: { kind: 'https://externo.example.test', id: ID },
      image_url: 'https://externo.example.test/foto',
      person_name: 'Identidad sintética prohibida',
    };
    const view = render(
      <MemoryRouter>
        <NotificationView item={item} timeZone="America/Bogota" />
      </MemoryRouter>,
    );
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.queryByRole('img')).toBeNull();
    expect(screen.queryByText(item.body_es)).toBeNull();
    expect(screen.queryByText(item.person_name)).toBeNull();
    expect(view.container.querySelectorAll('dd')).toHaveLength(5);
  });

  it('no ofrece marcar una notificación ya leída', async () => {
    await setup({ items: [{ ...notification(), read_at: INSTANT }] });
    await screen.findByText(text('scr15.read'), {}, WAIT);
    expect(screen.queryByRole('button', { name: text('scr15.mark_read') })).toBeNull();
  });

  it('vacío y fuera de alcance son estados comunes, sin mostrar datos antiguos', async () => {
    await setup({ items: [] });
    await screen.findByText(text('scr15.empty'), {}, WAIT);
  });
  it('404 usa el estado uniforme de alcance', async () => {
    await setup({ listResponse: () => apiError() });
    await screen.findByRole('heading', { name: text('errors.not_available_in_scope') }, WAIT);
    expect(screen.queryByRole('list')).toBeNull();
  });
});

const ZONE = '0190a1b2-0000-7000-8000-0000000000e1';
const FOUND = '0190a1b2-0000-7000-8000-0000000000f7';
const DETECTION = '0190a1b2-0000-7000-8000-0000000000d7';

/** El aviso de una observación que la persona puede abrir. */
function observed(
  id = ID,
  changes: Partial<NonNullable<Notification['observation']>> = {},
): Notification {
  return {
    ...notification(id),
    deep_link_ref: { kind: 'finding', id: FOUND },
    observation: {
      finding_state_id: FOUND,
      subject_kind: 'finding',
      lifecycle_state: 'received',
      zone_id: ZONE,
      day: '2026-02-28',
      ...changes,
    },
  };
}

describe('SCR-15 · abrir la observación de un aviso (A-141)', { timeout: 60_000 }, () => {
  const manager = {
    roles: ['plant_manager' as const],
    permissions: ['notifications.read', 'findings.read', 'metrics.read'],
  };
  const opening = () => screen.findByRole('link', { name: text('scr15.open_origin') }, WAIT);

  it('los demás roles siguen con su lista y van al detalle', async () => {
    const { router, calls } = await setup({ ...manager, items: [observed()] });
    const link = await opening();
    expect(link.getAttribute('href')).toBe(`/findings/${FOUND}`);
    expect(document.body.textContent).toContain(notification().title_es);
    fireEvent.click(link);
    await waitFor(() => {
      expect(router.state.location.pathname).toBe(`/findings/${FOUND}`);
      expect(calls.marks).toEqual([ID]);
    }, WAIT);
    await act(() => router.navigate(-1));
    await waitFor(() => {
      expect(document.activeElement?.getAttribute('data-part')).toBe('open');
    }, WAIT);
  });

  it('m_dudosa: una dudosa abre sus pasos, espere o no; a los demás roles, su cola', () => {
    const doubtful = {
      ...observed(ID, { subject_kind: 'detection', lifecycle_state: 'in_review' }),
      deep_link_ref: { kind: 'queue_item', id: DETECTION },
    };
    const queue = { to: '/review-queue', state: { detection: DETECTION } };
    const steps = {
      to: `/metrics?z=${ZONE}&d=2026-02-28&ver=${FOUND}&dudosa=1`,
      state: { origin: { from: 'notices' } },
    };
    expect(notificationDestination(doubtful, true)).toEqual(steps);
    expect(notificationDestination(doubtful)).toEqual(queue);
    expect(notificationDestination({ ...doubtful, observation: null }, true)).toEqual(queue);
    const resolved = observed(ID, { subject_kind: 'detection', lifecycle_state: 'open' });
    expect(notificationDestination(resolved, true)).toEqual(steps);
    expect(notificationDestination(resolved)).toEqual({ to: `/findings/${FOUND}` });
  });

  it('m_sin_decirlo: si no se puede abrir, sin enlace y dicho con claridad', async () => {
    await setup({
      ...manager,
      items: [{ ...notification(), deep_link_ref: { kind: 'unavailable', id: ID } }],
    });
    await screen.findByText(text('scr15.observation_unavailable'), {}, WAIT);
    expect(screen.queryByRole('link', { name: text('scr15.open_origin') })).toBeNull();
  });
});
