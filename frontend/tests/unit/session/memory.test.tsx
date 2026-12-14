/**
 * `useSessionMemory` (BR-APP-19): lo que una pantalla conserva aunque se desmonte, solo en memoria y
 * solo para la misma persona, organización y concesión.
 */
import { act, cleanup, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, expect, it } from 'vitest';

import { createSessionStore, SessionProvider, useSessionMemory } from '@/state/session';
import { FakeClock } from '../../support/fakeClock';
import { meResponse, USER_A, USER_B } from '../../support/session';

const START = 1_800_000_000_000;
const NONE = 'nada';

afterEach(cleanup);

async function setup() {
  const clock = new FakeClock(START);
  const me = (userId: string) =>
    meResponse({
      userId,
      idleExpiresAt: START + 1_800_000,
      absoluteExpiresAt: START + 28_800_000,
    });
  const now = { me: me(USER_A) };
  const store = createSessionStore({
    clock,
    port: {
      me: { read: () => Promise.resolve(now.me) },
      logout: { write: () => Promise.resolve() },
    },
    cache: { clearAll: () => undefined },
    clearPreferences: () => undefined,
    currentRoute: () => '/metrics',
    navigate: () => undefined,
    storages: [],
  });
  await store.load();
  const wrapper = ({ children }: { readonly children: ReactNode }) => (
    <SessionProvider store={store}>{children}</SessionProvider>
  );
  const screen = () => renderHook(() => useSessionMemory('prueba', NONE), { wrapper }).result;
  const enter = async (next: typeof now.me) => {
    now.me = next;
    await act(() => store.load().then(() => undefined));
  };
  return { store, screen, enter, me };
}

it('sobrevive a la pantalla y al bloqueo de la misma persona', async () => {
  const { store, screen, enter, me } = await setup();
  const { current } = screen();
  act(() => {
    current.update(() => 'a medias');
  });
  cleanup();
  act(() => {
    store.transportHooks.onSessionEvent('unauthenticated');
  });
  await enter(me(USER_A));
  expect(screen().current.value).toBe('a medias');
});

it('m_memoria_ajena: otra persona, otra organización, otra concesión o cerrar sesión la vacían', async () => {
  const { store, screen, enter, me } = await setup();
  const base = me(USER_A);
  const changes = [
    () => enter(me(USER_B)),
    () =>
      enter({
        ...base,
        organization: {
          ...base.organization,
          organization_id: '0190a1b2-0000-7000-8000-0000000000ff',
        },
      }),
    () => enter({ ...base, concession_id: '0190a1b2-0000-7000-8000-0000000000fe' }),
    async () => {
      await act(() => store.logout());
      await enter(base);
    },
  ];
  for (const change of changes) {
    await enter(base);
    const { current } = screen();
    act(() => {
      current.update(() => 'a medias');
    });
    // Sin ninguna pantalla mirando, también.
    cleanup();
    await change();
    expect(screen().current.value).toBe(NONE);
  }
});

it('m_memoria_tardia: un envío de la persona anterior no escribe en la de ahora', async () => {
  const { screen, enter, me } = await setup();
  const { current } = screen();
  await enter(me(USER_B));
  act(() => {
    current.update(() => 'de otra persona');
  });
  expect(screen().current.value).toBe(NONE);
});
