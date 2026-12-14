/** `AssigneePicker` (TASK-583): solo pide la lista con `actions.manage` y un hallazgo. */
import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AssigneePicker } from '@/pages/scr09/loop/AssigneePicker';
import { createPortConnection, createTransport, installTransport } from '@/ports/base';
import { createScreenQueryCache, ScreenQueryProvider } from '@/state/query';
import { text } from '@/texts';
import { server } from '../../msw/server';
import { FakeClock } from '../../support/fakeClock';
import {
  assigneesHandler,
  FINDING,
  INSTANT,
  SESSION_ASSIGNEE,
  USER,
  WAIT,
} from './classify_support';

const OTHER = {
  user_id: '0190a1b2-4444-7000-8000-000000000002',
  display_name: 'Elena Prueba',
  roles: ['line_manager' as const],
};

async function rendered(
  permissions: string[],
  findingId = FINDING,
  picking: Partial<Parameters<typeof AssigneePicker>[0]> = {},
) {
  const clock = new FakeClock(Date.parse(INSTANT));
  const connection = createPortConnection(clock);
  const cache = createScreenQueryCache({
    clock,
    gates: {
      isVisible: () => true,
      canReadPlatform: () => connection.canRead('platform'),
      isActive: () => true,
    },
  });
  installTransport(createTransport({ clock, connection, origin: 'http://localhost' }));
  const listed = assigneesHandler([SESSION_ASSIGNEE, OTHER]);
  server.use(listed.handler);
  // Toda petición, también la que ningún manejador atiende (p. ej. con la ruta sin hallazgo).
  const seen: string[] = [];
  const listener = ({ request }: { request: Request }) => {
    seen.push(new URL(request.url).pathname);
  };
  server.events.on('request:start', listener);
  render(
    <ScreenQueryProvider cache={cache}>
      <AssigneePicker
        context={{ findingId, scope: 'org:sintetico', concession: null, permissions }}
        sessionUser={{ id: USER, name: 'Persona sintética' }}
        caption="Responsable"
        value={USER}
        onChange={() => undefined}
        {...picking}
      />
    </ScreenQueryProvider>,
  );
  await act(async () => {
    await new Promise((done) => {
      setTimeout(done, 50);
    });
  });
  server.events.removeListener('request:start', listener);
  const values = () =>
    [...screen.getByRole<HTMLSelectElement>('combobox', { name: 'Responsable' }).options].map(
      (option) => option.value,
    );
  return { requests: listed.requests, seen, values, cache };
}

describe('AssigneePicker: quién pide la lista (TASK-583)', { timeout: 40_000 }, () => {
  it('con actions.manage pide la lista y la ofrece', async () => {
    const { requests, values, cache } = await rendered(['actions.manage']);
    await screen.findByRole('option', { name: /Elena Prueba/ }, WAIT);
    expect(requests).toHaveLength(1);
    expect(values()).toEqual([USER, OTHER.user_id]);
    cache.dispose();
  });

  it('sin actions.manage no pide nada y solo ofrece a quien está en sesión', async () => {
    const { requests, seen, values, cache } = await rendered(['findings.read']);
    expect(requests).toEqual([]);
    expect(seen).toEqual([]);
    expect(values()).toEqual([USER]);
    cache.dispose();
  });

  it('sin hallazgo no pide nada', async () => {
    const { requests, seen, cache } = await rendered(['actions.manage'], '');
    expect(requests).toEqual([]);
    expect(seen).toEqual([]);
    // Ni una lectura fallida: sin hallazgo no hay nada que avisar.
    expect(screen.queryByText(text('scr09.assignee.unavailable'))).toBeNull();
    cache.dispose();
  });

  it('m_elegido_solo: con `explicit` nadie viene elegido, y al elegir da también su nombre', async () => {
    const changes: string[][] = [];
    const { values, cache } = await rendered(['actions.manage'], FINDING, {
      explicit: true,
      value: '',
      onChange: (...change) => changes.push(change),
    });
    await screen.findByRole('option', { name: /Elena Prueba/ }, WAIT);
    expect(values()).toEqual(['', USER, OTHER.user_id]);
    expect(changes).toEqual([]);
    fireEvent.change(screen.getByRole('combobox'), { target: { value: OTHER.user_id } });
    expect(changes).toEqual([[OTHER.user_id, OTHER.display_name]]);
    cache.dispose();
  });
});
