/** A-139 · las reglas puras de Métricas: dirección, formato, qué marca se tocó y por dónde empezar. */
import { describe, expect, it } from 'vitest';

import { axisValue, ceiling, nearestMoment } from '@/pages/scr13/metrics/chart';
import { notesOf } from '@/pages/scr13/metrics/Details';
import { edgeAt, longDay, percent, share } from '@/pages/scr13/metrics/format';
import { duration } from '@/texts/duration';
import { isDay, readPlace, shiftDay, writePlace } from '@/pages/scr13/metrics/location';
import { effectiveFilter } from '@/pages/scr13/metrics/ObservationList';
import { startingZone, type ZoneDay } from '@/pages/scr13/metrics/phrases';
import { signalName } from '@/pages/scr13/shared/signalName';
import type { MeasuredMoment, MinuteState } from '@/ports/scr13Measured';
import { invalidationTargets, SCREEN_RESOURCES } from '@/state/query/invalidation';
import { measuredDay, measuredZone, type DayOptions } from '../support/measured';

const ZONE = '0190a1b2-0000-7000-8000-000000000031';
const NBSP = ' ';
const plain = (value: string) => value.replaceAll(NBSP, ' ');

describe('la dirección', () => {
  it('se lee y se escribe sin perder nada', () => {
    const query = `z=${ZONE}&v=mes&d=2026-03-10&f=pending&o=largo&obs=${ZONE}&ver=${ZONE}`;
    expect(writePlace(readPlace(new URLSearchParams(query))).toString()).toBe(query);
    expect(writePlace(readPlace(new URLSearchParams())).toString()).toBe('');
  });

  it('ignora lo que no entiende', () => {
    const place = readPlace(new URLSearchParams('z=../x&v=año&d=2026-02-30&f=todo&o=x&obs=1'));
    expect(place).toEqual({
      zoneId: null,
      view: 'day',
      day: null,
      filter: 'all',
      order: 'hour',
      observation: null,
      review: null,
    });
  });

  it('m_dia_remoto: un día fuera de lo razonable no es válido', () => {
    const days = [
      '0000-01-01',
      '0001-01-01',
      '1999-12-31',
      '2020-01-01',
      '2100-01-01',
      '9999-12-31',
    ];
    expect(days.map(isDay)).toEqual([false, false, false, true, false, false]);
    expect(readPlace(new URLSearchParams('d=0000-01-01')).day).toBeNull();
  });

  it('camina por el calendario', () => {
    expect([isDay('2028-02-29'), isDay('2026-02-29'), isDay('26-1-1')]).toEqual([
      true,
      false,
      false,
    ]);
    expect([shiftDay('2026-03-01', -1), shiftDay('2026-12-31', 1)]).toEqual([
      '2026-02-28',
      '2027-01-01',
    ]);
    expect(longDay('2026-03-10')).toBe('martes 10 de marzo');
  });
});

describe('al volver de clasificar', () => {
  it.each(['findings', 'classifications'] as const)(
    'm_cifra_vieja: cambiar %s vuelve a pedir Métricas',
    (resource) => {
      const { screens } = invalidationTargets(SCREEN_RESOURCES, {
        screen: 'scr15',
        resources: [resource],
      });
      expect(screens.has('scr13')).toBe(true);
    },
  );
});

describe('el formato', () => {
  it('m_cero_con_exposicion: con algo medido nunca dice cero', () => {
    expect(
      [0, 40, 400, 8_400, 155_000, 2_505_000, 3_600_000, 7_500_000].map(duration).map(plain),
    ).toEqual([
      '0 s',
      'menos de 0,1 s',
      '0,4 s',
      '8,4 s',
      '2 min 35 s',
      '41 min 45 s',
      '1 h',
      '2 h 5 min',
    ]);
    expect([0, 0.00001, 0.0019, 0.028, 1].map(percent).map(plain)).toEqual([
      '0 %',
      'menos de 0,01 %',
      '0,19 %',
      '2,8 %',
      '100 %',
    ]);
    expect(percent(null)).toBe('—');
  });

  it('m_cien_por_redondeo: con un minuto sin recibir no dice 100 %', () => {
    expect([share(1439, 1440), share(1440, 1440), share(0, 1440), share(0, 0)].map(plain)).toEqual([
      '99 %',
      '100 %',
      '0 %',
      '—',
    ]);
    expect(plain(duration(83_187_120))).toBe('23 h 6 min');
  });

  it('lee el final del día como 24:00 y quita lo técnico de las señales', () => {
    const start = '2026-03-10T05:00:00.000Z';
    expect(edgeAt(start, 1440, 1440, 'America/Bogota')).toBe('24:00');
    expect(edgeAt(start, 360, 1440, 'America/Bogota')).toBe('06:00');
    expect(signalName('Tope en posición (DI5; 1 = puesto)', 'TOPE')).toBe('Tope en posición');
    expect([signalName(null, 'TOPE'), signalName('(DI5)', 'TOPE')]).toEqual(['TOPE', 'TOPE']);
  });
});

const moment = (from: number, state: MinuteState): MeasuredMoment => ({
  from,
  to: from + 1,
  measured_ms: 1_000,
  entries: 1,
  state,
  observation: 0,
});

describe('qué marca se tocó', () => {
  it('la más cercana a menos de 7 minutos', () => {
    const moments = [moment(100, 'confirmed'), moment(120, 'confirmed')];
    expect(nearestMoment(moments, 106)?.from).toBe(100);
    expect(nearestMoment(moments, 114)?.from).toBe(120);
    expect(nearestMoment(moments, 110)).toBeNull();
    expect(nearestMoment([], 10)).toBeNull();
  });

  it('casi a la misma distancia, la que está por revisar', () => {
    const moments = [moment(100, 'controlled'), moment(102, 'pending')];
    expect(nearestMoment(moments, 101.2)?.state).toBe('pending');
    expect(nearestMoment(moments, 98)?.state).toBe('controlled');
  });

  it('la escala sube de 20 en 20 segundos, o por minutos en una ventana', () => {
    expect([ceiling([], 1), ceiling([20_001], 1), ceiling([61_000], 60)]).toEqual([
      20_000, 40_000, 120_000,
    ]);
    // La marca del eje se lee como cualquier otra duración: «1 min», no «60 s» (A-154, R-EXP-12).
    expect([axisValue(20_000), axisValue(60_000), axisValue(120_000)]).toEqual(
      [20_000, 60_000, 120_000].map(duration),
    );
    expect(plain(axisValue(60_000))).toBe('1 min');
  });
});

describe('el filtro de la lista', () => {
  const of = (...states: MinuteState[]) => states.map((state) => ({ state }));
  it('respeta lo pedido si hay algo que enseñar', () => {
    expect(effectiveFilter('confirmed', of('confirmed', 'pending'))).toBe('confirmed');
    expect(effectiveFilter('authorized', of('confirmed'))).toBe('all');
    expect(effectiveFilter('pending', of('confirmed'))).toBe('pending');
  });
  it('con solo riesgo controlado, enseña ese', () => {
    expect(effectiveFilter('all', of('controlled'))).toBe('controlled');
    expect(effectiveFilter('all', [])).toBe('all');
  });
});

function entry(name: string, options: DayOptions): ZoneDay {
  const day = measuredDay(options);
  return { zone: measuredZone(ZONE, day), day, name };
}

describe('por qué zona empezar', () => {
  const controlled = entry('con control', {
    seen: [
      { at: 1, state: 'controlled', seconds: 1 },
      { at: 2, state: 'pending', seconds: 1 },
      { at: 3, state: 'pending', seconds: 1 },
    ],
  });
  const bare = entry('sin control', { seen: [{ at: 1, state: 'pending', seconds: 1 }] });
  const more = entry('más', {
    seen: [
      { at: 1, state: 'pending', seconds: 1 },
      { at: 2, state: 'pending', seconds: 1 },
    ],
  });
  it('la que no tiene riesgo controlado; entre iguales, la que más tiene por revisar', () => {
    expect(startingZone([controlled, bare])?.name).toBe('sin control');
    expect(startingZone([bare, more])?.name).toBe('más');
    expect(startingZone([entry('nada', {})])).toBeNull();
  });
});

describe('para tener en cuenta', () => {
  const ids = (options: DayOptions) => notesOf(entry('zona', options)).map((note) => note.id);
  it('solo lo que pasó ese día', () => {
    expect(ids({})).toEqual(['running']);
    expect(
      ids({
        gaps: [[10, 20]],
        seen: [
          { at: 1, state: 'pending', seconds: 1 },
          { at: 2, state: 'false_alarm', seconds: 1 },
        ],
      }),
    ).toEqual(['running', 'pending', 'excluded', 'gaps']);
    expect(ids({ gaps: [[0, 1440]], runningMs: 0 })).toEqual(['gaps']);
  });
});
