/**
 * «Pendientes» del coordinador SST (A-141): una sola lista de todos los días, con cada observación en
 * lo que le falta, el número de cada pestaña igual al de su lista, y la vuelta a la misma fila.
 */
import { act, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { groupOf, tabsOf, withLanded } from '@/pages/scr08/pending/groups';
import { fill } from '@/pages/scr13/metrics/format';
import { text } from '@/texts';
import { duration } from '@/texts/duration';
import { label } from '@/texts/labels';

import { findingId } from '../../support/measured';
import { OTHER, PLANT, WAIT, ZONE } from '../scr13/support';
import { ACTION, lists, row } from './lists_support';
import { COORDINATOR } from './support';

const scrolled: Element[] = [];
beforeEach(() => {
  scrolled.length = 0;
  Element.prototype.scrollIntoView = function scroll(this: Element) {
    scrolled.push(this);
  };
});

const CONFIRMED = { classification_outcome: 'confirmed', classification_count: 1 } as const;
const OPEN = row(5, '2026-03-10T06:00', { ...CONFIRMED, lifecycle_state: 'open' });
/** De cuatro días y dos zonas; la última, de una zona que hoy no es productiva. */
const ITEMS = [
  row(1, '2026-03-07T22:30', { answer_last_day: '2026-03-10' }),
  row(2, '2026-03-09T08:20', { answer_last_day: '2026-03-12', zone_id: OTHER }),
  row(3, '2026-03-09T08:20', {
    answer_last_day: '2026-03-12',
    exposure_ms: null,
    time_in_zone_ms: null,
  }),
  OPEN,
  row(4, '2026-03-11T06:00'),
  row(6, '2026-03-11T06:00', { pending: false }),
];
type View = Awaited<ReturnType<typeof lists>>;
const press = (view: View, selector: string) => {
  act(() => {
    view.press(selector);
  });
};

describe('los grupos', () => {
  it('m_estado_sin_grupo: los siete estados activos, como los cuenta el servidor', () => {
    const states = [
      ['received', 'to_review'],
      ['in_review', 'doubtful'],
      ['open', 'without_action'],
      ['action_assigned', 'in_progress'],
      ['unclosable', 'in_progress'],
      ['suspended_by_reclassification', 'in_progress'],
      ['overdue', 'overdue'],
      ['closed', null],
      ['discarded', null],
    ] as const;
    for (const [lifecycle_state, group] of states)
      expect(groupOf(row(1, '2026-03-10T06:00', { lifecycle_state }))).toBe(group);
  });

  it('m_raras_siempre: vencidas y dudosas, solo si hay', () => {
    expect(tabsOf([]).map(({ id }) => id)).toEqual(['to_review', 'without_action', 'in_progress']);
    const overdue = row(1, '2026-03-10T06:00', { lifecycle_state: 'overdue' });
    expect(tabsOf([overdue])[0]).toEqual({ id: 'overdue', count: 1 });
  });

  it('m_recien_registrada: lo que se acaba de registrar cuenta ya', () => {
    const landed = {
      kind: 'answer',
      id: findingId(1),
      lifecycle: 'discarded',
    } as unknown as Parameters<typeof withLanded>[1];
    const items = [row(1, '2026-03-10T06:00'), row(2, '2026-03-10T06:00')];
    expect(withLanded(items, landed).map(groupOf)).toEqual([null, 'to_review']);
    expect(withLanded(items, null)).toBe(items);
  });
});

describe('la lista', { timeout: 40_000 }, () => {
  it('m_numero_sin_lista: cada número es el de sus filas, y lo que no se cuenta no sale', async () => {
    const view = await lists({ route: '/pending', items: ITEMS });
    await view.loaded();
    expect(view.tabs()).toEqual([
      ['to_review', 4],
      ['without_action', 1],
      ['in_progress', 0],
    ]);
    expect(view.asked.inbox.map((each) => each.get('order'))).toEqual(['oldest_first']);
    // Por día de la planta, de la más antigua a la más nueva: las 22:30 del 7 ya son el 8 en UTC.
    expect(view.all('[data-rows]').map((group) => group.dataset.rows)).toEqual([
      '2026-03-07',
      '2026-03-09',
      '2026-03-11',
    ]);
    expect(view.rows()).toEqual([1, 2, 3, 4].map(findingId));
    expect(view.one('[data-rows="2026-03-07"] h2')?.textContent).toBe(
      'Sábado 7 de marzo 1 observación',
    );
    expect(view.one('[data-part="say"]')?.textContent).toContain('Quedan 4 por revisar.');
    expect(await axe(view.container)).toHaveNoViolations();
    press(view, '[data-tab="without_action"]');
    expect(view.rows()).toEqual([findingId(5)]);
    expect(view.one('[data-part="note"]')?.textContent).toBe('Espera desde ayer');
    expect(view.where()).toBe('/pending?t=without_action');
  });

  it('m_enlace_que_se_mueve: lo de debajo de la lista sale cuando la lista ya está', async () => {
    const view = await lists({ route: '/pending', items: ITEMS });
    expect(view.one('[data-part="all"]')).toBeNull();
    await view.loaded();
    expect(view.one('[data-part="all"]')?.getAttribute('href')).toBe('/findings');
  });

  it('m_fila_muda: zona, hora, su tiempo en zona, lo visto en marcha aparte y plazo; sin cifra, lo dice', async () => {
    const view = await lists({ route: '/pending', items: ITEMS });
    await view.loaded();
    const of = (index: number) => view.one(`[data-row="${findingId(index)}"]`)?.textContent ?? '';
    expect(of(1)).toContain('22:30');
    // La cifra de la fila es su tiempo en zona (A-154, E6; R-EXP-8); lo visto en marcha, aparte.
    expect(view.one(`[data-row="${findingId(1)}"] [data-part="in_zone"]`)?.textContent).toBe(
      duration(14_000),
    );
    expect(view.one(`[data-row="${findingId(1)}"] [data-part="exposure"] small`)?.textContent).toBe(
      text('common.in_zone.short'),
    );
    expect(of(1)).toContain(fill('scr08_lists.seen_running_value', { duration: duration(10_000) }));
    // m_aclaracion_solo_title: la aclaración llega al lector de pantalla y al teclado desde el enlace.
    const described = view.one(`[data-row="${findingId(1)}"] a`)?.getAttribute('aria-describedby');
    expect(described).toBeTruthy();
    expect(document.getElementById(described ?? '')?.textContent).toContain(
      text('scr08_lists.seen_running_long'),
    );
    // Sin cifra no hay nada que aclarar.
    expect(view.one(`[data-row="${findingId(3)}"] a`)?.hasAttribute('aria-describedby')).toBe(
      false,
    );
    expect(of(1)).toContain('Zona sintética 1');
    // El plazo que ya pasó no se dice como si faltara.
    expect(of(1)).toContain('El plazo era el martes 10 de marzo');
    expect(of(2)).toContain('Plazo: jueves 12 de marzo');
    expect(of(2)).toContain('Zona sintética 2');
    expect(of(3)).toContain(text('common.in_zone.no_figure'));
    // Sin plazo conocido, cuánto hace que ocurrió.
    expect(of(4)).toContain('De hoy');
    const link = view.one(`[data-row="${findingId(2)}"] a`);
    expect(link?.getAttribute('aria-label')).toBe(
      'Revisar, 08:20, Lunes 9 de marzo, Zona sintética 2',
    );
  });

  it('m_mismo_minuto: dos a la vez llevan los segundos; en zona unipersonal, la ventana', async () => {
    const view = await lists({
      route: '/pending',
      items: [
        row(1, '2026-03-10T06:00'),
        { ...row(2, '2026-03-10T06:00'), occurred_at: '2026-03-10T11:00:40.000Z' },
        row(3, '2026-03-10T07:00', {
          zone_id: OTHER,
          time_aggregated: true,
          aggregation_window_minutes: 60,
          exposure_ms: null,
        }),
      ],
    });
    await view.loaded();
    expect(view.all('[data-row] > span:first-child > b').map((time) => time.textContent)).toEqual([
      '06:00:00',
      '06:00:40',
      '07:00–08:00',
    ]);
  });

  it('m_zona_a_medias: la zona elegida cambia la lista, los números y la cola', async () => {
    const view = await lists({ route: '/pending', items: ITEMS });
    await view.loaded();
    press(view, `[data-zone="${ZONE}"]`);
    await waitFor(() => {
      expect(view.where()).toBe(`/pending?z=${ZONE}`);
    }, WAIT);
    expect(view.tabs()[0]).toEqual(['to_review', 3]);
    expect(view.rows()).toEqual([1, 3, 4].map(findingId));
    press(view, '[data-part="start"]');
    expect(view.where()).toBe(`/metrics?z=${ZONE}&d=2026-03-07&ver=${findingId(1)}`);
    expect(view.state()).toEqual({
      origin: {
        from: 'pending',
        view: `t=to_review&z=${ZONE}`,
        queue: {
          kind: 'pending',
          stops: [
            { id: findingId(1), zoneId: ZONE, day: '2026-03-07' },
            { id: findingId(3), zoneId: ZONE, day: '2026-03-09' },
            { id: findingId(4), zoneId: ZONE, day: '2026-03-11' },
          ],
        },
      },
    });
  });

  it('m_pierde_la_fila: «atrás» deja en la misma fila, a la vista y con el foco', async () => {
    const view = await lists({ route: '/pending', items: ITEMS });
    await view.loaded();
    press(view, `[data-row="${findingId(3)}"] a`);
    expect(view.where()).toContain(`ver=${findingId(3)}`);
    press(view, '[data-testid="back"]');
    await waitFor(() => {
      expect(view.one('[data-returned="true"]')?.dataset.row).toBe(findingId(3));
    }, WAIT);
    expect(view.where()).toBe(`/pending?t=to_review&obs=${findingId(3)}`);
    expect(document.activeElement).toBe(view.one(`[data-row="${findingId(3)}"] a`));
    expect(scrolled).toContain(view.one(`[data-row="${findingId(3)}"]`));
  });

  it('m_dudosa_al_dia: una dudosa se abre en sus pasos, con las demás dudosas en cola', async () => {
    const doubtful = { subject_kind: 'detection', lifecycle_state: 'in_review' } as const;
    const items = [
      row(1, '2026-03-10T06:00', doubtful),
      // En zona unipersonal la lista no dice cuál es la detección (BR-LAZ-06): no hace falta.
      row(3, '2026-03-10T08:00', { ...doubtful, subject_id: null }),
      row(2, '2026-03-10T07:00', {
        ...CONFIRMED,
        subject_kind: 'detection',
        lifecycle_state: 'open',
      }),
    ];
    const at = (id: number) => `/metrics?z=${ZONE}&d=2026-03-10&ver=${findingId(id)}&dudosa=1`;
    const stop = (id: number) => ({
      id: findingId(id),
      zoneId: ZONE,
      day: '2026-03-10',
      doubtful: true,
    });
    const view = await lists({ route: '/pending?t=without_action', items });
    await view.loaded();
    expect(view.one('[data-row] a')?.getAttribute('href')).toBe(at(2));
    press(view, '[data-tab="doubtful"]');
    expect(view.one('[data-part="start"]')?.textContent).toBe('Revisar las 2 ›');
    press(view, `[data-row="${findingId(3)}"] a`);
    expect(view.where()).toBe(at(3));
    expect(view.state()).toEqual({
      origin: {
        from: 'pending',
        view: 't=doubtful',
        queue: { kind: 'doubtful', stops: [stop(1), stop(3)] },
      },
    });
  });

  it('m_en_curso_revuelto: por lo que falta, con responsable y el último día', async () => {
    const live = { ...CONFIRMED, lifecycle_state: 'action_assigned' } as const;
    const view = await lists({
      route: '/pending?t=in_progress',
      items: [
        // El fin exclusivo, la medianoche del 28 en la planta: vence el 27.
        row(1, '2026-03-09T06:00', { ...live, action: ACTION, due_at: '2026-03-28T05:00:00.000Z' }),
        row(2, '2026-03-09T07:00', {
          ...live,
          action: { ...ACTION, has_evidence: true, assignee_role: null },
          due_at: '2026-03-28T05:00:00.000Z',
        }),
        row(3, '2026-03-09T08:00', {
          classification_count: 2,
          classification_outcome: 'false_positive',
          lifecycle_state: 'suspended_by_reclassification',
          action: ACTION,
        }),
        row(4, '2026-03-09T09:00', {
          ...CONFIRMED,
          lifecycle_state: 'unclosable',
          unclosable_review_day: '2026-06-13',
        }),
        row(5, '2026-03-02T09:00', {
          ...CONFIRMED,
          lifecycle_state: 'overdue',
          action: ACTION,
          due_at: '2026-03-07T05:00:00.000Z',
        }),
      ],
    });
    await view.loaded();
    expect(view.tabs()[0]).toEqual(['overdue', 1]);
    expect(
      view
        .all('[data-rows]')
        .map((group) => [
          group.dataset.rows,
          group.querySelector<HTMLElement>('[data-row]')?.dataset.row,
          group.querySelector('a')?.textContent,
        ]),
    ).toEqual([
      ['signature', findingId(2), 'Firmar ›'],
      ['evidence', findingId(1), 'Registrar ›'],
      ['paused', findingId(3), 'Ver ›'],
      ['unclosable', findingId(4), 'Ver ›'],
    ]);
    const note = (index: number) =>
      view.one(`[data-row="${findingId(index)}"] [data-part="note"]`)?.textContent;
    expect(note(1)).toBe(
      `${label('role', 'plant_manager')} · vence el viernes 27 de marzo Poner un resguardo fijo en el acceso`,
    );
    expect(note(2)).toContain(text('scr08_lists.no_role'));
    expect(note(3)).toContain('Ahora es «Falsa alarma».');
    expect(note(4)).toBe('Se vuelve a mirar el sábado 13 de junio');
    press(view, '[data-tab="overdue"]');
    expect(note(5)).toContain('venció el viernes 6 de marzo');
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_revision_callada: dice hasta cuándo vale el control temporal, y destaca el atrasado', async () => {
    const live = {
      ...CONFIRMED,
      lifecycle_state: 'action_assigned',
      due_at: '2026-03-28T05:00:00.000Z',
    } as const;
    const view = await lists({
      route: '/pending?t=in_progress',
      items: [
        row(1, '2026-03-09T06:00', {
          ...live,
          action: { ...ACTION, control_review_due_at: '2026-03-20T15:00:00.000Z' },
        }),
        row(2, '2026-03-09T07:00', {
          ...live,
          action: { ...ACTION, control_review_due_at: '2026-03-10T15:00:00.000Z' },
        }),
        row(3, '2026-03-09T08:00', { ...live, action: ACTION }),
        row(4, '2026-03-09T09:00', {
          ...live,
          action: { ...ACTION, control_review_due_at: '2026-03-11T05:00:00.000Z' },
        }),
      ],
    });
    await view.loaded();
    const review = (index: number) =>
      view.one(`[data-row="${findingId(index)}"] [data-part="control_review"]`);
    expect(review(1)?.getAttribute('data-late')).toBe('false');
    expect(review(1)?.textContent).toContain('se revisa el viernes 20 de marzo');
    expect(review(2)?.getAttribute('data-late')).toBe('true');
    expect(review(2)?.textContent).toContain('Había que revisar su control temporal el martes 10');
    expect(review(3)).toBeNull();
    expect(review(4)?.textContent.trim()).toBe('Hoy toca revisar su control temporal.');
    // Ese día todavía está a tiempo.
    expect(review(4)?.getAttribute('data-late')).toBe('false');
    // Si toca revisarlo, el botón lo dice y lleva a él; si no, lo que falta es la evidencia.
    const button = (index: number) => view.one(`[data-row="${findingId(index)}"] a`);
    expect([1, 2, 3, 4].map((index) => button(index)?.textContent)).toEqual([
      expect.stringContaining('Registrar'),
      expect.stringContaining('Revisar el control'),
      expect.stringContaining('Registrar'),
      expect.stringContaining('Revisar el control'),
    ]);
  });

  it('m_vacia_es_segura: sin ninguna, no dice que no haya riesgo y lleva a lo siguiente', async () => {
    const view = await lists({ route: '/pending?t=to_review', items: [OPEN] });
    await view.loaded();
    const say = () => view.one('[data-part="say"]')?.textContent ?? '';
    expect(say()).toContain(text('scr08_lists.none.to_review'));
    expect(say()).toContain(text('scr08_lists.none.risk'));
    press(view, '[data-part="next"]');
    expect(view.one('[data-group]')?.dataset.group).toBe('without_action');
    press(view, '[data-tab="in_progress"]');
    expect(view.one('[data-part="next"]')?.textContent).toContain(
      text('scr08_lists.next.without_action'),
    );
  });

  it('m_minimo_callado: si falta una planta o no caben todas, lo dice', async () => {
    const some = await lists({
      route: '/pending',
      items: ITEMS,
      partitions: [{ plant_id: PLANT, notice: 'projection_rebuilding' }],
    });
    await some.loaded();
    expect(some.one('[data-part="partial"]')?.textContent).toBe(text('coordinator.tasks.partial'));
    some.unmount();
    const many = await lists({ route: '/pending', items: ITEMS, endless: true });
    await many.loaded();
    expect(many.asked.inbox).toHaveLength(5);
    // El tope cuenta solo las que se enseñan.
    expect(many.asked.inbox.every((asked) => asked.get('pending') === 'true')).toBe(true);
    expect(many.one('[data-part="partial"]')?.textContent).toBe(text('scr08_lists.too_many'));
  });

  it('m_promete_sin_permiso: sin la clave, la fila solo dice «Ver»', async () => {
    const view = await lists({
      route: '/pending',
      items: ITEMS,
      permissions: COORDINATOR.filter((key) => key !== 'findings.classify'),
    });
    await view.loaded();
    expect(new Set(view.all('[data-row] a').map((link) => link.textContent))).toEqual(
      new Set(['Ver ›']),
    );
  });
});
