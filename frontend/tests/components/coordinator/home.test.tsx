/**
 * El inicio del coordinador SST (A-141): lo que le toca de todos los días, con un solo botón y cada
 * número con su lista; si cada zona se está viendo ahora (H-11), y saltar a una fecha.
 */
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { guideOf, startOf, tasksOf } from '@/pages/shared/pendingWork';
import { BlindZones, mostSeen, standingOf } from '@/pages/shared/ZoneNow';
import { text } from '@/texts';

import { WAIT } from '../scr13/support';
import { COORDINATOR, OLDEST, UNACTED, world, workOf, ZONES } from './support';

const ALL = new Set(COORDINATOR);
const bogota = () => 'America/Bogota';
type World = Awaited<ReturnType<typeof world>>;

const settled = (view: World) =>
  waitFor(() => {
    expect(view.part('tasks')).not.toBeNull();
    expect(view.container.querySelector('[data-standing="checking"]')).toBeNull();
    expect(view.container.querySelectorAll('[data-part="zone_now"]').length).toBeGreaterThan(0);
  }, WAIT);
const where = () => screen.getByTestId('where').textContent;

describe('lo que te toca', { timeout: 40_000 }, () => {
  it('m_recuento_sin_salida: cada número abre la pestaña que enseña esas mismas', () => {
    const tasks = tasksOf(workOf({ doubtful: 2, overdue: 1, in_progress: 3 }));
    expect(tasks.map(({ id, count, to }) => [id, count, to])).toEqual([
      ['overdue', 1, '/pending?t=overdue'],
      ['to_review', 12, '/pending?t=to_review'],
      ['doubtful', 2, '/pending?t=doubtful'],
      ['without_action', 17, '/pending?t=without_action'],
      ['in_progress', 3, '/pending?t=in_progress'],
    ]);
  });

  it('m_vencidas_vacias: vencidas y dudosas, solo si hay; las otras tres, siempre', () => {
    expect(tasksOf(workOf({ to_review: 0 })).map(({ id, count }) => [id, count])).toEqual([
      ['to_review', 0],
      ['without_action', 17],
      ['in_progress', 0],
    ]);
  });

  it('las que vencen pronto se dicen en su tarea', () => {
    const hint = (due_soon: number) =>
      tasksOf(workOf({ in_progress: 4, due_soon })).find(({ id }) => id === 'in_progress')?.hint;
    expect(hint(0)).toBe(text('coordinator.tasks.in_progress_hint'));
    expect(hint(1)).toBe(`1 ${text('coordinator.tasks.due_soon_one')}`);
    expect(hint(2)).toBe(`2 ${text('coordinator.tasks.due_soon_other')}`);
  });

  it.each([
    ['las reales', {}, 'Tienes 12 por revisar y 17 confirmadas sin acción, de todos los días.'],
    [
      'con dudosas y vencidas',
      { to_review: 0, doubtful: 1, without_action: 1, overdue: 2 },
      'Tienes 1 dudosa, 1 confirmada sin acción y 2 vencidas, de todos los días.',
    ],
    [
      'solo en curso',
      { to_review: 0, without_action: 0, in_progress: 1 },
      'No queda nada por revisar ni sin acción. 1 sigue en curso.',
    ],
    [
      'nada',
      { to_review: 0, without_action: 0 },
      'A las 10:00 no tenías pendientes. Esto no indica que no haya riesgo.',
    ],
  ] as const)('m_frase: %s', (_name, overrides, sentence) => {
    expect(guideOf(workOf(overrides), '10:00')).toBe(sentence);
  });

  it('m_sin_episodio: una dudosa confirmada no está en el día medido: se abre en sus pasos, y se dice', () => {
    const first_without_action = { ...UNACTED, subject_kind: 'detection' };
    const start = startOf(
      workOf({ to_review: 0, first_to_review: null, first_without_action }),
      ALL,
      bogota,
    );
    expect(start?.to).toBe(
      `/metrics?z=${UNACTED.zone_id}&d=2026-03-09&ver=${UNACTED.finding_state_id}&dudosa=1`,
    );
  });

  it('m_minimo_callado: si una planta no se pudo contar, dice «al menos» y nunca «nada»', () => {
    const partitions = [{ plant_id: OLDEST.plant_id, notice: 'projection_rebuilding' as const }];
    expect(guideOf(workOf({ partitions }), '10:00')).toMatch(/^Tienes al menos 12 por revisar/);
    expect(guideOf(workOf({ partitions, to_review: 0, without_action: 0 }), '10:00')).toBe(
      text('coordinator.guide.unknown'),
    );
  });

  it('m_por_donde_empezar: la más antigua en su día local; después las dudosas; después la acción', () => {
    expect(startOf(workOf(), ALL, bogota)).toEqual({
      id: 'review',
      // 04:30 UTC del día 10 son las 23:30 del 9 en la planta.
      to: `/metrics?z=${OLDEST.zone_id}&d=2026-03-09&ver=${OLDEST.finding_state_id}`,
    });
    const none = { to_review: 0, first_to_review: null };
    expect(startOf(workOf({ ...none, doubtful: 1 }), ALL, bogota)).toEqual({
      id: 'review',
      to: '/pending?t=doubtful',
    });
    // Sabiendo cuál es la más antigua, a ella.
    const first_doubtful = { ...OLDEST, subject_kind: 'detection' };
    expect(startOf(workOf({ ...none, doubtful: 1, first_doubtful }), ALL, bogota)?.to).toBe(
      `/metrics?z=${OLDEST.zone_id}&d=2026-03-09&ver=${OLDEST.finding_state_id}&dudosa=1`,
    );
    expect(startOf(workOf(none), ALL, bogota)).toEqual({
      id: 'action',
      to: `/metrics?z=${UNACTED.zone_id}&d=2026-03-09&ver=${UNACTED.finding_state_id}`,
    });
    // Sin las métricas no hay día que abrir: el formulario de siempre.
    const unmeasured = new Set([...ALL].filter((key) => key !== 'metrics.read'));
    expect(startOf(workOf(none), unmeasured, bogota)).toEqual({
      id: 'action',
      to: `/findings/${UNACTED.finding_state_id}/loop`,
      state: { action: true },
    });
    expect(
      startOf(workOf({ ...none, without_action: 0, first_without_action: null }), ALL, bogota),
    ).toBeNull();
    expect(startOf(workOf(), new Set(['findings.read', 'metrics.read']), bogota)).toBeNull();
  });

  it('m_dos_botones: en pantalla, la frase de todos los días y un solo botón principal', async () => {
    // Hoy hay una por revisar en la zona: aun así, el botón es el de todos los días.
    const view = await world({ seen: [{ at: 43, state: 'pending', seconds: 6 }] });
    await settled(view);
    expect(view.part('say')?.textContent).toContain(guideOf(workOf(), '10:00'));
    expect(view.container.querySelectorAll('[data-start]')).toHaveLength(1);
    expect(view.part('review')).toBeNull();
    const start = screen.getByRole('link', { name: `${text('coordinator.start.review')} ›` });
    expect(await axe(view.container)).toHaveNoViolations();
    fireEvent.click(start);
    await waitFor(() => {
      expect(where()).toContain(`ver=${OLDEST.finding_state_id}`);
    }, WAIT);
  });

  it('m_sin_acuerdo_de_lectura: sin findings.read no hay tareas ni petición', async () => {
    const view = await world({
      permissions: COORDINATOR.filter((key) => key !== 'findings.read'),
    });
    await waitFor(() => {
      expect(view.part('zones_chart')).not.toBeNull();
    }, WAIT);
    expect(view.part('tasks')).toBeNull();
    expect(view.container.querySelector('[data-start]')).toBeNull();
    expect(view.asked.pending).toBe(0);
  });

  it('si no se pudo contar, lo dice y deja repetir; el resto de la pantalla sigue', async () => {
    const view = await world({ work: 'fails' });
    await waitFor(() => {
      expect(view.part('say')?.textContent).toContain(text('coordinator.guide.unknown'));
    }, WAIT);
    expect(view.part('tasks')?.querySelector('[role="alert"] button')).not.toBeNull();
    expect(view.part('zones_chart')).not.toBeNull();
  });

  it('m_cuenta_vieja: si la última lectura falla, el número de antes ya no se enseña', async () => {
    const view = await world();
    await settled(view);
    expect(view.container.querySelector('[data-start]')).not.toBeNull();
    view.serve('fails');
    fireEvent.click(screen.getByRole('button', { name: text('components_status.refresh.button') }));
    await waitFor(() => {
      expect(view.part('say')?.textContent).toContain(text('coordinator.guide.unknown'));
    }, WAIT);
    expect(view.container.querySelector('[data-start]')).toBeNull();
    expect(view.container.querySelector('[data-task]')).toBeNull();
  });

  it('m_gerente_intacto: a otro rol no se le pide ni se le enseña nada de esto', async () => {
    const view = await world({ role: 'plant_manager' });
    await waitFor(() => {
      expect(view.part('zones_chart')).not.toBeNull();
    }, WAIT);
    for (const name of ['tasks', 'zone_now', 'blind_zones', 'zones_watch'])
      expect(view.part(name)).toBeNull();
    expect(view.asked).toMatchObject({ pending: 0, coverage: [] });
    expect(screen.queryByLabelText(text('scr13_day.jump'))).toBeNull();
  });
});

describe('si cada zona se está viendo ahora (H-11)', { timeout: 40_000 }, () => {
  it.each([
    ['observable', [], 'seen'],
    ['degraded', ['low_light'], 'partly'],
    ['not_observable', [], 'unseen'],
    ['not_observable', ['no_communication'], 'offline'],
    ['not_observable', ['never_reported'], 'offline'],
    ['not_observable', ['zone_not_active'], 'inactive'],
    // La causa manda: con la última lectura buena pero sin conexión, no se está viendo.
    ['observable', ['no_communication'], 'offline'],
    ['otro', [], 'unknown'],
  ] as const)('m_estado_de_zona: %s por %s es %s', (state, causes, expected) => {
    expect(
      standingOf({
        zone_id: OLDEST.zone_id,
        instant: OLDEST.occurred_at,
        state,
        causes: [...causes],
        layer: 'node_report',
        clock_basis: 'node',
        source_record_ids: [],
      }),
    ).toBe(expected);
  });

  it('m_zona_caida_lejos: cada zona con su estado y, arriba, las que no se ven', async () => {
    const view = await world();
    await settled(view);
    const standings = [...view.container.querySelectorAll('[data-part="zone_now"]')].map((each) =>
      each.getAttribute('data-standing'),
    );
    expect(standings).toEqual(['seen', 'partly', 'offline', 'unseen', 'inactive']);
    expect(view.part('blind_zones')?.textContent).toBe(
      'No estoy viendo: Zona sintética 3 y Zona sintética 4. No sé qué pasa ahí. Comprobado a las 10:00.',
    );
    // Cada una, con icono y con la hora de la comprobación.
    const first = view.container.querySelector('[data-standing="offline"]');
    expect(first?.querySelector('[data-icon="eye_unknown"]')).not.toBeNull();
    expect(first?.textContent).toContain(`${text('coordinator.now.checked')} 10:00.`);
    expect(view.asked.coverage).toEqual(ZONES);
  });

  it('m_aviso_que_empuja y m_estado_que_crece: el sitio está guardado antes de saberse', async () => {
    let arrive: () => void = () => undefined;
    const held = new Promise<void>((done) => {
      arrive = done;
    });
    const view = await world({ held });
    await waitFor(() => {
      expect(view.part('zones_chart')).not.toBeNull();
    }, WAIT);
    const places = () =>
      [
        ...view.container.querySelectorAll<HTMLElement>(
          '[data-part="zones_watch"], [data-part="zone_now"]',
        ),
      ].map(({ className, dataset }) => [className, dataset.part, dataset.reserve ?? '']);
    const before = places();
    // El aviso de arriba y las cinco zonas.
    expect(before).toHaveLength(6);
    expect(before[0]?.[1]).toBe('zones_watch');
    expect(view.part('zones_watch')?.textContent).toBe(text('coordinator.now.checking_all'));
    act(() => {
      arrive();
    });
    await settled(view);
    await waitFor(() => {
      expect(view.part('blind_zones')).not.toBeNull();
    }, WAIT);
    expect(places()).toEqual(before);
    // En el sitio cabe lo que dice cada uno.
    for (const each of view.container.querySelectorAll<HTMLElement>('[data-reserve]'))
      expect(each.dataset.reserve?.length).toBeGreaterThanOrEqual(each.textContent.length);
    // Lo guarda la hoja de estilo, sin repetir la frase para quien la oye.
    const here = dirname(fileURLToPath(import.meta.url));
    const css = readFileSync(
      resolve(here, '../../../src/pages/shared/coordinator.module.css'),
      'utf8',
    );
    expect(css).toMatch(
      /\.reserve::after \{\s*visibility: hidden;\s*content: attr\(data-reserve\);/,
    );
  });

  it('m_comprobado_sin_hora: con la página abierta, dice a qué hora se comprobó y no «ahora»', async () => {
    const view = await world({
      standings: ZONES.map(() => ['observable', []] as const),
      work: workOf({ to_review: 0, without_action: 0 }),
    });
    await settled(view);
    // Veinte minutos después, sin volver a comprobar, sigue siendo lo de las 10:00.
    act(() => {
      view.clock.advance(20 * 60_000);
    });
    fireEvent.focus(window);
    expect(view.part('none_blind')?.textContent).toMatch(/^Comprobado a las 10:00: .+ estaba/);
    expect(view.part('say')?.textContent).toMatch(/A las \d\d:\d\d no tenías pendientes\./);
    for (const name of ['zones_watch', 'say'])
      expect(view.part(name)?.textContent).not.toMatch(/\bahora\b/i);
  });

  it('m_cincuenta_callado: con más zonas de las que se comprueban, dice cuántas', () => {
    const zones = Array.from({ length: 51 }, (_, index) => ({
      zone_id: String(index),
      name: `Zona sintética ${String(index + 1)}`,
    }));
    const coverage = (state: string) => ({
      zone_id: OLDEST.zone_id,
      instant: '2026-03-11T13:00:00.000Z',
      state,
      causes: [],
      layer: 'node_report',
      clock_basis: 'node',
      source_record_ids: [],
    });
    const said = (first: string, count: number) => {
      const own = zones.slice(0, count);
      const now = new Map(
        own
          .slice(0, 50)
          .map(({ zone_id }, index) => [zone_id, coverage(index === 0 ? first : 'observable')]),
      );
      const view = render(<BlindZones zones={own} now={now} timeZone="America/Bogota" />);
      const found = view.container.textContent;
      view.unmount();
      return found;
    };
    expect(said('observable', 51)).toBe(
      'Comprobado a las 08:00, de las 50 primeras: ninguna zona activa estaba sin ver.',
    );
    expect(said('not_observable', 51)).toBe(
      'No estoy viendo: Zona sintética 1. No sé qué pasa ahí. Comprobado a las 08:00, de las 50 primeras.',
    );
    expect(said('observable', 50)).toBe(
      'Comprobado a las 08:00: ninguna zona activa estaba sin ver.',
    );
  });

  it('m_inactiva_cuenta: sin ninguna zona activa no dice que se vieran', async () => {
    const view = await world({
      standings: ZONES.map(() => ['not_observable', ['zone_not_active']] as const),
    });
    await settled(view);
    expect(view.part('zones_watch')?.textContent).toBe(
      'Comprobado a las 10:00: ninguna zona activa.',
    );
  });

  it('m_comprobacion_fallida: si no se pudo comprobar ninguna, no inventa la hora', async () => {
    const view = await world({ standings: ZONES.map(() => 'fails' as const) });
    await settled(view);
    expect(view.part('blind_zones')?.textContent).toMatch(/^No pude comprobar: Zona sintética 1, /);
  });

  it('m_falla_una: si una zona no se pudo comprobar, se dice de ella y las demás se ven', async () => {
    const view = await world({
      standings: [['observable', []], 'fails', ['observable', []], ['observable', []], 'fails'],
    });
    await settled(view);
    const standings = [...view.container.querySelectorAll('[data-part="zone_now"]')].map((each) =>
      each.getAttribute('data-standing'),
    );
    expect(standings).toEqual(['seen', 'unknown', 'seen', 'seen', 'unknown']);
  });

  it('m_audita_de_mas: cambiar de día no vuelve a preguntar; «Actualizar», sí', async () => {
    const view = await world();
    await settled(view);
    fireEvent.click(screen.getByRole('button', { name: text('scr13_day.previous_day') }));
    await waitFor(() => {
      expect(where()).toContain('d=2026-03-10');
      expect(view.part('zones_chart')).not.toBeNull();
    }, WAIT);
    expect(view.asked.coverage).toHaveLength(ZONES.length);
    fireEvent.click(screen.getByRole('button', { name: text('components_status.refresh.button') }));
    await waitFor(() => {
      expect(view.asked.coverage).toHaveLength(2 * ZONES.length);
    }, WAIT);
  });

  it('m_dice_segura: ningún texto dice que una zona esté segura, despejada o sin riesgo (P2)', async () => {
    const view = await world({ standings: ZONES.map(() => ['observable', []] as const) });
    await settled(view);
    const said = [...view.container.querySelectorAll('[data-part="zone_now"]')]
      .map((each) => each.textContent)
      .join(' ');
    expect(said).not.toMatch(/segur|despejad|sin riesgo|todo bien|normal/i);
    expect(view.part('blind_zones')).toBeNull();
    // Ese sitio dice que se comprobó, y no más de lo que se sabe.
    const watch = view.part('zones_watch')?.textContent;
    expect(watch).toBe('Comprobado a las 10:00: ninguna zona activa estaba sin ver.');
    expect(watch).not.toMatch(/segur|despejad|sin riesgo|todo bien|normal/i);
  });
});

describe('saltar a una fecha', { timeout: 40_000 }, () => {
  async function jumping() {
    const view = await world();
    await settled(view);
    const user = userEvent.setup();
    const field = screen.getByLabelText<HTMLInputElement>(text('scr13_day.jump'));
    const type = async (day: string) => {
      await user.clear(field);
      await user.type(field, day);
    };
    return { view, user, field, type };
  }

  it('m_a_media_escritura: no salta mientras se escribe; con Intro o al salir, sí', async () => {
    const { user, type } = await jumping();
    await type('08/03/2026');
    expect(where()).toBe('/metrics');
    await user.keyboard('{Enter}');
    await waitFor(() => {
      expect(where()).toBe('/metrics?d=2026-03-08');
    }, WAIT);
    await type('07/03/2026');
    expect(where()).toBe('/metrics?d=2026-03-08');
    await user.tab();
    await waitFor(() => {
      expect(where()).toBe('/metrics?d=2026-03-07');
    }, WAIT);
  });

  it('m_pasa_de_hoy y m_antes_de_todo: un día que no hay no se mira, y se dice por qué', async () => {
    const { view, user, field, type } = await jumping();
    for (const [day, why] of [
      ['12/03/2026', 'scr13_day.jump.beyond'],
      ['31/12/2019', 'scr13_day.jump.before'],
    ] as const) {
      await type(day);
      expect(screen.queryByRole('alert')).toBeNull();
      await user.keyboard('{Enter}');
      expect(screen.getByRole('alert').textContent).toBe(text(why));
      expect(field.getAttribute('aria-invalid')).toBe('true');
      expect(where()).toBe('/metrics');
    }
    expect(view.asked.days).not.toContain('2026-03-12');
    expect(view.asked.days).not.toContain('2019-12-31');
    // Al corregirlo, el motivo se va.
    await type('09');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('las flechas siguen mandando, y el campo las sigue', async () => {
    const { user, field } = await jumping();
    await user.click(screen.getByRole('button', { name: text('scr13_day.previous_day') }));
    await waitFor(() => {
      expect(field.value).toBe('10/03/2026');
    }, WAIT);
  });
});

describe('las páginas de cada entrada', { timeout: 40_000 }, () => {
  /** La zona elegida en «Zonas». */
  const choosing = async () => {
    const group = await screen.findByRole('group', { name: text('scr03_zones.choose') }, WAIT);
    return group.querySelector('[aria-pressed="true"]')?.getAttribute('data-zone');
  };

  it('m_zona_sin_activar y m_auditoria_al_abrir: abre la que el inicio vio mejor y solo comprueba esa', async () => {
    const view = await world({
      standings: [
        ['not_observable', ['zone_not_active']],
        ['not_observable', ['no_communication']],
        ['degraded', []],
        ['observable', []],
        ['observable', []],
      ],
    });
    await settled(view);
    expect([...view.asked.coverage].sort()).toEqual([...ZONES]);
    fireEvent.click(view.getByTestId('to_zones'));
    expect(await choosing()).toBe(ZONES[3]);
    await waitFor(() => {
      expect(view.part('zone_now')?.getAttribute('data-standing')).toBe('seen');
    }, WAIT);
    // Cada comprobación queda en la auditoría: solo la de la zona que se enseña.
    expect(view.asked.coverage.slice(ZONES.length)).toEqual([ZONES[3]]);
  });

  it('m_salta_de_zona: sin haber pasado por el inicio, la primera, aunque esté sin activar', async () => {
    const view = await world({
      route: '/zones',
      standings: ZONES.map(() => ['not_observable', ['zone_not_active']] as const),
    });
    expect(await choosing()).toBe(ZONES[0]);
    await waitFor(() => {
      expect(view.part('zone_now')?.getAttribute('data-standing')).toBe('inactive');
    }, WAIT);
    expect(await choosing()).toBe(ZONES[0]);
    expect(view.asked.coverage).toEqual([ZONES[0]]);
  });

  it('si nada se puede comprobar, la primera', () => {
    expect(mostSeen(ZONES, new Map())).toBe(ZONES[0]);
    expect(mostSeen(ZONES, new Map(ZONES.map((id) => [id, null])))).toBe(ZONES[0]);
    expect(mostSeen([], new Map())).toBeNull();
  });
});
