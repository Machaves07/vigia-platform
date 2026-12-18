/**
 * La lista de expedientes se vuelve a pedir cada diez segundos mientras alguno se prepara, y solo con
 * la pestaña a la vista (O-107). Con el reloj falso de la plataforma.
 */
import { act, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import {
  FAST_FOR_MS,
  POLL_MS,
  SLOW_POLL_MS,
  useWhilePreparing,
} from '@/pages/scr14/exports/useWhilePreparing';
import { createPortConnection, createTransport, installTransport } from '@/ports/base';

import { FakeClock } from '../support/fakeClock';

afterEach(() => {
  installTransport(null);
  vi.restoreAllMocks();
});

function mounted(preparing: boolean, failing = false) {
  const clock = new FakeClock(Date.parse('2026-03-16T15:00:00.000Z'));
  installTransport(
    createTransport({
      clock,
      connection: createPortConnection(clock),
      origin: 'http://localhost',
      devLog: () => undefined,
    }),
  );
  const refresh = vi.fn(() => Promise.resolve());
  const hook = renderHook(
    ({ now, broken }) => {
      useWhilePreparing(now, refresh, broken);
    },
    { initialProps: { now: preparing, broken: failing } },
  );
  const wait = (ms: number) => {
    act(() => {
      clock.advance(ms);
    });
  };
  return { refresh, hook, wait };
}

it('m_preparando_para_siempre: pregunta cada diez segundos mientras se prepara', () => {
  const { refresh, wait } = mounted(true);
  wait(POLL_MS - 1);
  expect(refresh).not.toHaveBeenCalled();
  wait(1);
  wait(POLL_MS);
  expect(refresh).toHaveBeenCalledTimes(2);
  expect(POLL_MS).toBe(10_000);
});

it('m_pregunta_sin_parar: sin ninguno preparándose, no pregunta', () => {
  const { refresh, hook, wait } = mounted(true);
  wait(POLL_MS);
  expect(refresh).toHaveBeenCalledTimes(1);
  hook.rerender({ now: false, broken: false });
  wait(5 * POLL_MS);
  expect(refresh).toHaveBeenCalledTimes(1);
});

it('m_pregunta_oculta: con la pestaña fuera de la vista no pregunta; al volver, sí', () => {
  const { refresh, wait } = mounted(true);
  const state = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
  wait(5 * POLL_MS);
  expect(refresh).not.toHaveBeenCalled();
  state.mockReturnValue('visible');
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
  wait(POLL_MS);
  expect(refresh).toHaveBeenCalledTimes(1);
});

it('m_sin_espaciar: los primeros minutos cada 10 s, y después cada minuto', () => {
  const { refresh, wait } = mounted(true);
  wait(FAST_FOR_MS);
  expect(refresh).toHaveBeenCalledTimes(FAST_FOR_MS / POLL_MS);
  wait(SLOW_POLL_MS - POLL_MS);
  expect(refresh).toHaveBeenCalledTimes(FAST_FOR_MS / POLL_MS);
  wait(POLL_MS);
  expect(refresh).toHaveBeenCalledTimes(FAST_FOR_MS / POLL_MS + 1);
  expect([SLOW_POLL_MS, FAST_FOR_MS]).toEqual([60_000, 180_000]);
});

it('m_insiste_al_fallar: tras dos fallos seguidos, cada minuto', () => {
  const { refresh, wait } = mounted(true, true);
  wait(2 * POLL_MS);
  expect(refresh).toHaveBeenCalledTimes(2);
  wait(SLOW_POLL_MS - POLL_MS);
  expect(refresh).toHaveBeenCalledTimes(2);
  wait(POLL_MS);
  expect(refresh).toHaveBeenCalledTimes(3);
});
