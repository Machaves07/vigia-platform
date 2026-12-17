/**
 * Registrar lo hecho de madrugada: la fecha de ejecución se compara con el momento, en la hora de la
 * planta, nunca día contra día. Con el día de la planta y el de UTC distintos (de 19:00 a 24:00) o iguales
 * (de 00:00 en adelante), lo de ahora y lo de antes vale, y lo de después no.
 */
import { formatInTimeZone } from 'date-fns-tz';
import { afterEach, expect, it } from 'vitest';

import { inFuture } from '@/pages/scr09/loop/closure/Evidence';
import { executionInstant } from '@/pages/scr09/loop/closure/dates';
import { createPortConnection, createTransport, installTransport } from '@/ports/base';

import { FakeClock } from '../support/fakeClock';

const PLANT = 'America/Bogota';
afterEach(() => {
  installTransport(null);
});

it.each([
  ['00:30', '2026-12-17T05:30:00.000Z'],
  ['04:59', '2026-12-17T09:59:00.000Z'],
  ['05:01', '2026-12-17T10:01:00.000Z'],
  ['23:30 del día anterior', '2026-12-17T04:30:00.000Z'],
])('m_turno_de_noche: a las %s de la planta se registra lo de ahora y lo de antes', (_hour, at) => {
  const clock = new FakeClock(Date.parse(at));
  installTransport(
    createTransport({
      clock,
      connection: createPortConnection(clock),
      origin: 'http://localhost',
      devLog: () => undefined,
    }),
  );
  const written = (minutes: number) =>
    executionInstant(
      formatInTimeZone(clock.now() + minutes * 60_000, PLANT, "yyyy-MM-dd'T'HH:mm"),
      PLANT,
    );
  for (const minutes of [0, -45, -24 * 60]) expect(inFuture(written(minutes))).toBe(false);
  expect(inFuture(written(1))).toBe(true);
  // Lo que hacía el recorrido: hoy a las 08:00, dicho de madrugada, todavía no ha pasado.
  expect(inFuture(executionInstant('2026-12-17T08:00', PLANT))).toBe(true);
});
