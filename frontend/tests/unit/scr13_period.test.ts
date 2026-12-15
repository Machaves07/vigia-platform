/**
 * A-139, entrega 3 · las reglas puras de la Semana y el Mes. Cada una con la mutación con nombre que
 * la pone en rojo (`m_…`).
 */
import { describe, expect, it } from 'vitest';

import { readPlace, writePlace } from '@/pages/scr13/metrics/location';
import { allPeriodSpeech, zonePeriodSpeech } from '@/pages/scr13/metrics/periodPhrases';
import { canShift, daysOf, periodName, periodOf, shiftPeriod } from '@/pages/scr13/metrics/periods';
import { counted, fill } from '@/pages/scr13/metrics/format';
import { text } from '@/texts';
import {
  datesBetween,
  futureDay,
  summaryDay,
  summaryNode,
  summaryZone,
} from '../support/measured_summary';

const ZONE = '0190a1b2-0000-7000-8000-000000000031';

describe('los periodos', () => {
  it('la semana va de lunes a domingo (m_semana_desde_domingo)', () => {
    expect(periodOf('week', '2026-03-11')).toEqual({
      view: 'week',
      from: '2026-03-09',
      to: '2026-03-15',
    });
    expect(periodOf('week', '2026-03-15').from).toBe('2026-03-09');
    expect(periodOf('week', '2026-03-16').from).toBe('2026-03-16');
  });

  it('el mes termina en su último día, también en febrero (m_mes_de_31)', () => {
    expect(periodOf('month', '2026-02-10')).toEqual({
      view: 'month',
      from: '2026-02-01',
      to: '2026-02-28',
    });
    expect(periodOf('month', '2028-02-29').to).toBe('2028-02-29');
    expect(daysOf(periodOf('month', '2026-12-14'))).toHaveLength(31);
  });

  it('no pasa de hoy ni de antes del primer día (m_periodo_futuro)', () => {
    const current = periodOf('month', '2026-03-11');
    expect(canShift(current, 1, '2026-03-11')).toBe(false);
    expect(canShift(shiftPeriod(current, -1), 1, '2026-03-11')).toBe(true);
    expect(canShift(periodOf('month', '2020-01-05'), -1, '2026-03-11')).toBe(false);
    expect(shiftPeriod(periodOf('week', '2026-03-02'), -1).from).toBe('2026-02-23');
  });

  it('se nombra sin repetir el mes y la semana va en la dirección', () => {
    expect(periodName(periodOf('week', '2026-03-11'))).toBe(
      fill('scr13_period.week', { from: '9', to: '15 de marzo' }),
    );
    expect(periodName(periodOf('week', '2026-03-31'))).toBe(
      fill('scr13_period.week', { from: '30 de marzo', to: '5 de abril' }),
    );
    const query = `z=${ZONE}&v=semana&d=2026-03-10`;
    expect(readPlace(new URLSearchParams(query)).view).toBe('week');
    expect(writePlace(readPlace(new URLSearchParams(query))).toString()).toBe(query);
  });
});

describe('lo que dice AngeLIA', () => {
  const march = datesBetween('2026-03-01', '2026-03-31');
  const period = periodOf('month', '2026-03-10');

  it('con días sin dato compara solo por porcentaje (m_compara_por_total)', () => {
    const zone = summaryZone(
      ZONE,
      march.map((day) =>
        day <= '2026-03-02'
          ? summaryDay(day, { received: 0 })
          : day > '2026-03-11'
            ? futureDay(day)
            : summaryDay(day, { seconds: 10 }),
      ),
    );
    expect(zonePeriodSpeech({ zone, name: 'Zona sintética' }, period).advice).toBe(
      counted('scr13_period.say.gaps', 2, { this: text('scr13_period.this.month') }),
    );
    const partial = summaryZone(
      ZONE,
      march.map((day) =>
        day > '2026-03-11' ? futureDay(day) : summaryDay(day, { seconds: 10, received: 1_000 }),
      ),
    );
    expect(zonePeriodSpeech({ zone: partial, name: 'Zona sintética' }, period).advice).toBe(
      fill('scr13_period.say.partial', { this: text('scr13_period.this.month') }),
    );
  });

  it('sin exposición no dice que la zona esté bien (m_cero_es_seguro)', () => {
    const zone = summaryZone(
      ZONE,
      march.map((day) => (day > '2026-03-11' ? futureDay(day) : summaryDay(day))),
    );
    const speech = zonePeriodSpeech({ zone, name: 'Zona sintética' }, period);
    expect(speech.said).toBe(
      fill('scr13_period.say.none', { When: 'En marzo de 2026', place: 'Zona sintética' }),
    );
    expect(typeof speech.said === 'string' && /segur|despejad|libre/iu.test(speech.said)).toBe(
      false,
    );
  });

  it('con varias zonas de un nodo, el porcentaje es «hasta» (m_global_sin_hasta)', () => {
    const zones = [ZONE, '0190a1b2-0000-7000-8000-000000000032'].map((id) =>
      summaryZone(
        id,
        march.map((day) => (day > '2026-03-11' ? futureDay(day) : summaryDay(day, { seconds: 5 }))),
      ),
    );
    const entries = zones.map((zone) => ({ zone, name: 'Zona sintética' }));
    const one = allPeriodSpeech(entries, [summaryNode('n', zones)], period);
    const two = allPeriodSpeech(
      entries,
      zones.map((zone) => summaryNode(zone.zone_id, [zone])),
      period,
    );
    expect(typeof one.said).not.toBe('string');
    expect(two.said).toBe(
      fill('scr13_period.say.zones', { When: 'En marzo de 2026', measured: 2, count: 2 }),
    );
  });
});
