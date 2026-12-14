/**
 * Adónde llevan los números y los avisos del coordinador SST (A-141): la bandeja abierta con solo
 * los estados contados, y «Avisos», que cuenta lo que le pide algo sin esconder lo demás.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import Inbox from '@/pages/scr08/inbox';
import { text } from '@/texts';

import { server } from '../../msw/server';
import { finding, fixture, page } from '../scr08/support';
import { notification, SECOND, setup, WAIT } from '../scr15/support';

describe('la bandeja con los estados de la dirección', { timeout: 40_000 }, () => {
  async function inbox(path: string) {
    const { Wrapper } = await fixture({ path });
    const asked: string[][] = [];
    server.use(
      http.get('http://localhost/loop/findings', ({ request }) => {
        asked.push(new URL(request.url).searchParams.getAll('lifecycle_state'));
        return HttpResponse.json(page([finding()]));
      }),
    );
    const view = render(<Inbox />, { wrapper: Wrapper });
    await screen.findByRole('table', {}, WAIT);
    return { ...view, asked };
  }
  const state = () =>
    document.querySelector<HTMLSelectElement>('select[name="state"]')?.value ?? null;

  it('m_lista_de_mas: con uno, el filtro lo enseña y solo se piden esas', async () => {
    const { asked, container } = await inbox('/findings?state=received');
    expect(asked).toEqual([['received']]);
    expect(state()).toBe('received');
    expect(container.querySelector('[data-part="asked_states"]')).toBeNull();
  });

  it('con varios, la pantalla los dice y se puede volver a todas', async () => {
    const { asked, container } = await inbox(
      '/findings?state=action_assigned&state=unclosable&state=inventado',
    );
    expect(asked).toEqual([['action_assigned', 'unclosable']]);
    const line = container.querySelector('[data-part="asked_states"]');
    expect(line?.textContent).toContain(text('scr08.inbox.only'));
    expect(await axe(container)).toHaveNoViolations();
    fireEvent.click(screen.getByRole('button', { name: text('scr08.inbox.only.all') }));
    await waitFor(() => {
      expect(asked.at(-1)).toEqual([]);
    }, WAIT);
    expect(container.querySelector('[data-part="asked_states"]')).toBeNull();
  });

  it('sin estados, la de siempre', async () => {
    const { asked } = await inbox('/findings');
    expect(asked).toEqual([[]]);
    expect(state()).toBe('');
  });
});

describe('los avisos del coordinador', { timeout: 40_000 }, () => {
  const technical = {
    ...notification(SECOND),
    event_name: 'catalog_updated',
    title_es: 'Catálogo sintético actualizado',
  };

  const items = () => [notification(), { ...technical }];
  const coordinator = {
    roles: ['coordinator_sst'] as const,
    permissions: ['notifications.read', 'metrics.read'],
    withBell: true,
  };
  const rows = (container: HTMLElement) => container.querySelectorAll('li[data-read]').length;
  const unread = (container: HTMLElement) =>
    container.querySelector('[data-unread]')?.getAttribute('data-unread');

  it('m_tecnico_cuenta y m_tecnico_perdido: no cuenta, y sigue en «Todos»', async () => {
    const { view } = await setup({ ...coordinator, items: items() });
    const { container } = view;
    await waitFor(() => {
      expect(unread(container)).toBe('1');
      expect(rows(container)).toBe(1);
    }, WAIT);
    expect(container.querySelector('header a')?.textContent).toContain(text('coordinator.notices'));
    expect(await axe(container)).toHaveNoViolations();
    fireEvent.click(screen.getByRole('button', { name: text('scr15.which.all') }));
    await waitFor(() => {
      expect(rows(container)).toBe(2);
    }, WAIT);
    expect(container.textContent).toContain(technical.title_es);
    expect(unread(container)).toBe('1');
  });

  it.each(['administrator', 'plant_manager'] as const)(
    'm_dos_roles_filtrados: quien además es %s los tiene todos contados y a la vista',
    async (other) => {
      const urgent = {
        ...notification(SECOND),
        event_name: 'integrity_compromised',
        urgency: 'immediate',
      };
      const { view, calls } = await setup({
        ...coordinator,
        roles: ['coordinator_sst', other],
        items: [notification(), urgent],
      });
      const { container } = view;
      await waitFor(() => {
        expect(unread(container)).toBe('2');
        expect(rows(container)).toBe(2);
      }, WAIT);
      for (const read of calls.reads) expect(read.searchParams.has('asks')).toBe(false);
      // Puede elegir solo lo que le piden, pero nunca de entrada.
      const all = screen.getByRole('button', { name: text('scr15.which.all') });
      expect(all.getAttribute('aria-pressed')).toBe('true');
    },
  );

  it('m_otro_rol_filtrado: a los demás se les cuenta y enseña todo, sin elegir', async () => {
    const { view, calls } = await setup({ withBell: true, items: items() });
    await waitFor(() => {
      expect(unread(view.container)).toBe('2');
      expect(rows(view.container)).toBe(2);
    }, WAIT);
    expect(screen.queryByRole('button', { name: text('scr15.which.asks') })).toBeNull();
    for (const read of calls.reads) expect(read.searchParams.has('asks')).toBe(false);
  });
});
