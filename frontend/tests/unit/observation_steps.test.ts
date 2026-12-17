/** Las piezas puras de la observación en cuatro pasos (A-141). */
import { describe, expect, it } from 'vitest';

import { closureIn, committedIn, controlIn, evidenceIn } from '@/pages/scr09/loop/loopWrites';
import { evidenceOf } from '@/pages/scr09/loop/solutionEvidence';
import { walkOf } from '@/pages/scr13/metrics/review/steps';
import { lastBusinessDay } from '@/pages/shared/businessDays';
import { helps } from '@/marca/ayudas';
import { helpsFor, helpsOf, type Helps } from '@/pages/shared/helps';
import {
  observationPath,
  originName,
  readOrigin,
  returnTo,
} from '@/pages/shared/observationOrigin';
import {
  CLASSIFICATION_REASON_LIMITS,
  LIFECYCLE_STATES,
  OUTCOMES,
  reasonCategories,
  type ActionItem,
  type FindingDetail,
} from '@/ports/scr09Classify';
import type { LedgerRecord } from '@/ports/scr09Closure';

describe('el último día de un plazo en días hábiles', () => {
  const weekdays = { working_weekdays: [1, 2, 3, 4, 5], non_working_dates: ['2026-03-23'] };

  // Los mismos casos que `add_business_days` del servidor.
  it.each([
    ['2026-03-11', 1, '2026-03-12'],
    ['2026-03-13', 1, '2026-03-16'],
    ['2026-03-14', 1, '2026-03-16'],
    ['2026-03-20', 1, '2026-03-24'],
    ['2026-03-11', 15, '2026-04-02'],
    ['2026-12-29', 3, '2027-01-01'],
  ])('m_dias_naturales: desde %s, %i días: %s', (from, days, last) => {
    expect(lastBusinessDay(from, days, weekdays)).toBe(last);
  });

  it('una planta que trabaja el domingo lo cuenta', () => {
    const daily = { working_weekdays: [1, 2, 3, 4, 5, 6, 7], non_working_dates: [] };
    expect(lastBusinessDay('2026-03-13', 2, daily)).toBe('2026-03-15');
  });

  it('m_calendario_vacio: sin días de trabajo o con un plazo que no lo es, no inventa una fecha', () => {
    expect(lastBusinessDay('2026-03-11', 5, { ...weekdays, working_weekdays: [] })).toBeNull();
    for (const days of [0, -1, 1.5, Number.NaN, 10_000])
      expect(lastBusinessDay('2026-03-11', days, weekdays)).toBeNull();
    expect(lastBusinessDay('hoy', 5, weekdays)).toBeNull();
  });
});

describe('los pasos de cada estado', () => {
  const action = {} as ActionItem;
  const walk = (lifecycle_state: string, evidences: number | null = null, actions = [action]) => {
    const { steps, current } = walkOf({ lifecycle_state, actions }, evidences);
    return { current, open: steps.filter((each) => each.open).map((each) => each.step) };
  };

  it('m_paso_adelantado: solo se abre el que toca o uno ya hecho', () => {
    expect(walk('received', null, [])).toEqual({ current: 'answer', open: ['answer'] });
    expect(walk('open', null, [])).toEqual({ current: 'action', open: ['answer', 'action'] });
    const proving = { current: 'evidence', open: ['answer', 'action', 'evidence'] };
    expect(walk('action_assigned', 0)).toEqual(proving);
    expect(walk('overdue', 0)).toEqual(proving);
    // Sin saber si hay evidencia, la firma no se ofrece.
    expect(walk('action_assigned', null)).toEqual(proving);
    const all = { current: 'closure', open: ['answer', 'action', 'evidence', 'closure'] };
    expect(walk('action_assigned', 1)).toEqual(all);
    expect(walk('closed', 1)).toEqual(all);
    expect(walk('suspended_by_reclassification')).toEqual({
      current: 'answer',
      open: ['answer', 'action'],
    });
    for (const state of ['discarded', 'controlled_risk', 'un_estado_nuevo'])
      expect(walk(state, null, [])).toEqual({ current: 'answer', open: ['answer'] });
  });

  it('el paso que toca siempre se puede abrir, en todos los estados', () => {
    for (const state of LIFECYCLE_STATES)
      for (const evidences of [null, 0, 2]) {
        const { current, open } = walk(state, evidences);
        expect(open, state).toContain(current);
      }
  });
});

describe('las ayudas', () => {
  it('cada una lleva una categoría de su respuesta y una frase que cabe', () => {
    for (const outcome of OUTCOMES) {
      const list = helpsOf(helps.common, outcome);
      expect(new Set(list.map(({ name }) => name)).size).toBe(list.length);
      for (const { category, sentence } of list) {
        expect(reasonCategories(outcome).values).toContain(category);
        expect(sentence.length).toBeGreaterThanOrEqual(CLASSIFICATION_REASON_LIMITS.minLength);
      }
    }
    // Las de una planta no están en el repositorio.
    expect(helps.byZone).toEqual({});
  });

  it('m_ayudas_de_otra: una zona usa las suyas, y lo que no trae sale de las comunes', () => {
    const own: Helps = {
      ...helps,
      byZone: {
        'Z-SINT': {
          hint: 'Mira el borde de la plataforma sintética.',
          confirmed: [
            {
              name: 'Subía a la plataforma',
              sentence: 'Subía a la plataforma sintética con la máquina en marcha.',
              category: 'procedure_gap',
            },
          ],
        },
      },
    };
    const zone = helpsFor('Z-SINT', own);
    expect(zone.hint).toContain('plataforma sintética');
    expect(helpsOf(zone, 'confirmed').map(({ name }) => name)).toEqual(['Subía a la plataforma']);
    expect(helpsOf(zone, 'false_positive')).toEqual(helps.common.false_positive);
    for (const code of [null, 'Z-OTRA', 'constructor'])
      expect(helpsFor(code, own)).toEqual(helps.common);
    expect(helpsOf(zone, 'controlled_risk')).toEqual([]);
  });
});

describe('de dónde se abre', () => {
  it('lo que no se entiende no cuenta', () => {
    for (const state of [null, 1, {}, { origin: 1 }, { origin: { from: 'otro' } }])
      expect(readOrigin(state)).toBeNull();
    expect(readOrigin({ origin: { from: 'history', queue: { kind: 'x', stops: [] } } })).toEqual({
      from: 'history',
    });
    for (const notice of [null, 1, { id: 1 }, { id: 'a', pages: 0 }])
      expect(readOrigin({ origin: { from: 'notices', notice } })).toEqual({ from: 'notices' });
    const stop = { id: 'a', zoneId: 'b', day: '2026-03-10' };
    expect(
      readOrigin({ origin: { from: 'pending', queue: { kind: 'no_action', stops: [stop, {}] } } }),
    ).toEqual({ from: 'pending', queue: { kind: 'no_action', stops: [stop] } });
    expect(observationPath(stop)).toBe('/metrics?z=b&d=2026-03-10&ver=a');
  });

  it('m_vuelta_cruzada: cada origen vuelve a lo suyo, como estaba', () => {
    const notice = { id: 'aviso', pages: 2 };
    const back = (origin: unknown) => {
      const read = readOrigin({ origin });
      return read === null ? null : { name: originName(read), ...returnTo(read, 'una') };
    };
    expect(back({ from: 'pending', view: 't=to_review&z=b' })).toEqual({
      name: 'coordinator.menu.pending',
      to: '/pending?t=to_review&z=b&obs=una',
      state: null,
    });
    expect(back({ from: 'history', view: 't=closed&p=2' })).toEqual({
      name: 'coordinator.menu.history',
      to: '/history?t=closed&p=2&obs=una',
      state: null,
    });
    expect(back({ from: 'notices', notice })).toEqual({
      name: 'coordinator.notices',
      to: '/notifications',
      state: { notice },
    });
    // Sin saber qué aviso era, a la lista: la dirección de los avisos no lleva nada.
    expect(back({ from: 'notices' })).toEqual({
      name: 'coordinator.notices',
      to: '/notifications',
      state: null,
    });
  });
});

describe('reconocer lo propio cuando la respuesta se perdió', () => {
  const ME = 'yo';
  const record = (record_type: string, content: Record<string, unknown>) =>
    ({ record_type, chain_sequence: 1, received_at: '', content }) as unknown as LedgerRecord;

  it('m_accion_ajena: solo cuenta una acción nueva, con el mismo tipo, texto y responsable', () => {
    const body = { action_type: 'process', action_description: 'Definir el paso a paso.' } as const;
    const action = {
      action_id: 'a2',
      ...body,
      assignee_display_name: 'Elena Sintética',
      due_at: '2026-03-25T05:00:00.000Z',
    };
    const found = (overrides: object, actionIds: readonly string[] = ['a1']) =>
      committedIn(
        {
          lifecycle_state: 'action_assigned',
          actions: [{ ...action, ...overrides }],
        } as unknown as FindingDetail,
        { body, before: { actionIds, assigneeName: 'Elena Sintética' } },
      )?.actionId ?? null;
    expect(found({})).toBe('a2');
    expect(found({}, ['a1', 'a2'])).toBeNull();
    expect(found({ action_type: 'engineering' })).toBeNull();
    expect(found({ action_description: 'Otra cosa distinta.' })).toBeNull();
    expect(found({ assignee_display_name: 'Marcos Sintético' })).toBeNull();
  });

  it('m_evidencia_ajena: nueva, de la misma acción, de la misma persona e igual', () => {
    const body = {
      description: 'Se instaló la barrera y se probó.',
      performed_at: '2026-03-11T14:00:00.000Z',
      performed_by_role: 'Mantenimiento',
      verification_note: null,
      attachments: [],
    };
    const found = (
      overrides: object,
      before: readonly string[] = ['e1'],
      others: readonly LedgerRecord[] = [],
    ) =>
      evidenceIn(
        [
          record('action_evidence_added', {
            ...body,
            action_id: 'a1',
            evidence_entry_id: 'e2',
            added_by: { user_id: ME },
            ...overrides,
          }),
          ...others,
        ],
        { body, before },
        'a1',
        ME,
      )?.entryId ?? null;
    expect(found({})).toBe('e2');
    // La foto de un control de la misma persona no es la evidencia que se envió.
    const control = record('interim_control_recorded', {
      action_id: 'a1',
      evidence_entry_id: 'e2',
      verified_by: { user_id: ME },
    });
    expect(found({}, ['e1'], [control])).toBeNull();
    expect(found({}, ['e2'])).toBeNull();
    expect(found({ added_by: { user_id: 'otra' } })).toBeNull();
    expect(found({ action_id: 'a0' })).toBeNull();
    expect(found({ description: 'Otra evidencia distinta.' })).toBeNull();
    expect(found({ performed_by_role: 'Producción' })).toBeNull();
  });

  it('m_cierre_ajeno: nuevo, firmado por la misma persona e igual', () => {
    const body = { closure_description: 'Se instaló la barrera.' } as Parameters<
      typeof closureIn
    >[1]['body'];
    const found = (overrides: object, before: readonly string[] = []) =>
      closureIn(
        [record('closure', { ...body, closure_id: 'c1', signer: { user_id: ME }, ...overrides })],
        { body, before },
        ME,
      )?.closureId ?? null;
    expect(found({})).toBe('c1');
    expect(found({}, ['c1'])).toBeNull();
    expect(found({ signer: { user_id: 'otra' } })).toBeNull();
    expect(found({ closure_description: 'Otro cierre distinto.' })).toBeNull();
  });

  it('m_control_ajeno: nuevo, de la misma acción y persona, e igual', () => {
    const body = {
      works_on_site: true,
      protection: 'other',
      protection_detail: 'Cadena y candado',
      missing: 'purchase',
      missing_detail: null,
    } as const;
    const found = (overrides: object, before: readonly string[] = []) =>
      controlIn(
        [
          record('interim_control_recorded', {
            ...body,
            action_id: 'a1',
            control_id: 'k1',
            verified_by: { user_id: ME },
            ...overrides,
          }),
        ],
        { body: { ...body, photo: null }, before },
        'a1',
        ME,
      );
    expect(found({})).toBe('k1');
    expect(found({}, ['k1'])).toBeNull();
    expect(found({ action_id: 'a0' })).toBeNull();
    expect(found({ verified_by: { user_id: 'otra' } })).toBeNull();
    expect(found({ protection: 'restricted_access' })).toBeNull();
    expect(found({ protection_detail: 'Otra cosa' })).toBeNull();
    expect(found({ missing: 'permit' })).toBeNull();
  });

  it('m_foto_del_control: la foto del control no es evidencia de la solución', () => {
    const photo = record('action_evidence_added', { action_id: 'a1', evidence_entry_id: 'e1' });
    const done = record('action_evidence_added', { action_id: 'a1', evidence_entry_id: 'e2' });
    const control = record('interim_control_recorded', {
      action_id: 'a1',
      control_id: 'k1',
      evidence_entry_id: 'e1',
    });
    expect(evidenceOf([photo, control], 'a1')).toEqual([]);
    expect(evidenceOf([photo, control, done], 'a1').map(({ entryId }) => entryId)).toEqual(['e2']);
  });
});
