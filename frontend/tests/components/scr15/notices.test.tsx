/** «Avisos» del coordinador SST (entrega 7, 7A): en una frase, juntos los repetidos y sin perder uno. */
import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { act } from 'react';
import { beforeEach, describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { returnTo, type Origin } from '@/pages/shared/observationOrigin';
import type { Notification } from '@/ports/scr15Notifications';
import { hasText, text, texts } from '@/texts';

import { settle } from '../../support/queryCache';
import { CURSOR, ID, INSTANT, SECOND, WAIT, apiError, notification, setup } from './support';

const ZONE = '0190a1b2-0000-7000-8000-0000000000e1';
const OTHER = '0190a1b2-0000-7000-8000-0000000000e2';
const FOUND = '0190a1b2-0000-7000-8000-0000000000f7';
const id = (n: number) => `0190a1b2-0000-7000-8000-${String(n).padStart(12, '0')}`;
const COORDINATOR = {
  roles: ['coordinator_sst' as const],
  permissions: ['notifications.read', 'findings.read', 'metrics.read'],
  withBell: true,
};

type Changes = Omit<Partial<Notification>, 'fact'> & { fact?: Partial<Notification['fact']> };

/** Un aviso de la zona, en la hora de la planta (Bogotá; «hoy» es el 1 de marzo, a las 07:00). */
function notice(n: number, { fact, ...changes }: Changes = {}): Notification {
  const base = notification(id(n));
  return {
    ...base,
    deep_link_ref: { kind: 'finding', id: FOUND },
    observation: {
      finding_state_id: FOUND,
      subject_kind: 'finding',
      lifecycle_state: 'received',
      zone_id: ZONE,
      day: '2026-03-01',
    },
    ...changes,
    fact: { ...base.fact, ...fact },
  };
}
/** Uno que no le pide nada. */
const told = (n: number, changes: Changes = {}) =>
  notice(n, { event_name: 'finding_confirmed', asks: false, ...changes });

const part = (name: string) => {
  const found = document.querySelector<HTMLElement>(`[data-part="${name}"]`);
  if (found === null) throw new Error(`Falta la parte ${name}`);
  return found;
};
const ready = () => waitFor(() => part('asks'), WAIT);
/** Las frases de las filas de una parte, sin lo de dentro de los grupos. */
const titles = (name: string) =>
  [...part(name).querySelectorAll('ul')]
    .slice(0, 1)
    .flatMap((list) => [...list.children])
    .map((row) => row.querySelector('b')?.textContent);
const small = (name: string, at = 0) =>
  part(name).querySelectorAll('ul > li')[at]?.querySelector('small')?.textContent;
const bell = () => document.querySelector('[data-unread]')?.getAttribute('data-unread');
const waiting = () => document.querySelector('[data-waiting]')?.getAttribute('data-waiting') ?? '0';

describe('SCR-15 · los avisos del coordinador', { timeout: 60_000 }, () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = () => undefined;
  });

  it('m_hora_de_llegada: zona, día y hora del hecho, qué se vio y qué se le pide', async () => {
    const { view } = await setup({
      ...COORDINATOR,
      items: [
        notice(1, { fact: { situation_es: 'Persona dentro con la máquina en marcha' } }),
        // Llegó hoy, pero ocurrió anoche.
        notice(2, { fact: { day: '2026-02-28', at: '2026-03-01T01:54:00.000Z' } }),
        notice(3, { fact: { day: '2026-02-12', at: '2026-02-12T22:39:00.000Z' } }),
        told(4, {
          event_name: 'monthly_package_available',
          fact: { period: '2026-02', day: '2026-02-11', at: '2026-02-11T12:00:00.000Z' },
        }),
      ],
    });
    await ready();
    expect(titles('asks')).toEqual([
      'Zona sintética 1, hoy 07:00: persona dentro con la máquina en marcha',
      'Zona sintética 1, ayer 20:54: una observación nueva',
      'Zona sintética 1, el 12 de febrero a las 17:39: una observación nueva',
    ]);
    expect(small('asks')).toBe('Dime si pasó de verdad');
    expect(titles('know')).toEqual([
      'Zona sintética 1, el 11 de febrero a las 07:00: el paquete de febrero ya está listo',
    ]);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe(text('coordinator.notices'));
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_titulo_viejo: el título guardado no se enseña, ni el de un aviso que no conozco', async () => {
    const { view } = await setup({
      ...COORDINATOR,
      items: [
        notice(1, { title_es: 'Hay un hallazgo nuevo' }),
        told(2, { event_name: 'catalog_updated', title_es: 'Catálogo de la zona actualizado' }),
        told(3, { event_name: 'gate_state_changed', title_es: 'Compuerta de la zona cambiada' }),
        told(4, { event_name: 'algo_que_vendra', title_es: 'Compuerta del catálogo' }),
      ],
    });
    await ready();
    expect(view.container.textContent).not.toMatch(/hallazgo|compuerta|catálogo/i);
    expect(titles('know')).toContain('Zona sintética 1, hoy 07:00: hay un aviso');
  });

  it('ningún texto de los avisos dice los nombres viejos ni que una zona sea segura', () => {
    const own = Object.entries(texts).filter(([key]) => key.startsWith('scr15_notices.'));
    expect(own.length).toBeGreaterThan(100);
    for (const [key, caption] of own)
      expect(caption, key).not.toMatch(
        /hallazgo|compuerta|catálogo|\bnodo|\blazo|\bacta\b|segur[ao]|despejad|sin riesgo/i,
      );
  });

  // Los del catálogo del servidor que puede recibir alguien del cliente.
  it.each(
    `finding_received detection_for_review_received finding_confirmed finding_discarded
     finding_reclassified loop_suspended loop_resumed review_confirmed review_discarded
     review_overdue action_assigned action_evidence_added finding_closed finding_unclosable
     unclosable_review_due unclosable_reviewed finding_reopened finding_overdue finding_escalated
     root_cause_analysis_signed export_available monthly_package_available commitments_recorded
     adoption_low vocabulary_list_changed late_segment_attached zone_activated catalog_updated
     gate_state_changed gate_state_changed_revoked gate_state_changed_without_agreement
     zone_activated_without_agreement interim_control_review_due regression_marked
     regression_cleared
     node_enrolled node_revoked node_decommissioned target_version_published
     update_result_received user_activated user_deactivated role_assignment_changed
     concession_granted concession_revoked concession_expired integrity_compromised`.split(/\s+/),
  )('%s tiene su frase', (event) => {
    for (const form of ['one', 'many', 'do'])
      expect(hasText(`scr15_notices.event.${event}.${form}`)).toBe(true);
  });

  it('m_minuto_por_el_orden: en zona unipersonal, la ventana, y el orden no dice más', async () => {
    const single = {
      zone_id: OTHER,
      zone_label: 'Zona sintética 2',
      at: '2026-03-01T11:00:00.000Z',
      window_minutes: 60,
    };
    // El servidor los da en el orden en que llegaron: 06:40, la de la ventana y 06:10.
    await setup({
      ...COORDINATOR,
      items: [
        notice(3, { event_name: 'action_assigned', fact: { at: '2026-03-01T11:40:00.000Z' } }),
        notice(2, { fact: single }),
        notice(1, { fact: { at: '2026-03-01T11:10:00.000Z' } }),
      ],
    });
    await ready();
    expect(titles('asks')).toEqual([
      'Zona sintética 1, hoy 06:40: se puso una acción',
      'Zona sintética 1, hoy 06:10: una observación nueva',
      'Zona sintética 2, hoy entre las 06:00 y las 07:00: una observación nueva',
    ]);
  });

  it('m_grupo_minuto: dos juntas en zona unipersonal dicen su ventana, y su orden no es el de llegada', async () => {
    const window = { at: '2026-03-01T11:00:00.000Z', window_minutes: 60 };
    const orders: (string | null | undefined)[][] = [];
    for (const ids of [
      [1, 2],
      [2, 1],
    ]) {
      const { view } = await setup({
        ...COORDINATOR,
        items: ids.map((n) => notice(n, { fact: window })),
      });
      await ready();
      expect(small('asks')).toContain('entre las 06:00 y las 07:00');
      fireEvent.click(part('group'));
      orders.push(
        [...document.querySelectorAll('[data-notice]')].map((row) =>
          row.getAttribute('data-notice'),
        ),
      );
      view.unmount();
    }
    expect(orders[0]).toEqual(orders[1]);
  });

  it('m_sin_agrupar y m_grupo_ajeno: junta los de la misma clase, zona y día, y al abrirlo están todos', async () => {
    const yesterday = { day: '2026-02-28', at: '2026-02-28T22:39:00.000Z' };
    await setup({
      ...COORDINATOR,
      items: [
        ...[1, 2, 3].map((n) => notice(n, { fact: yesterday })),
        notice(4),
        notice(5, { fact: { ...yesterday, zone_id: OTHER, zone_label: 'Zona sintética 2' } }),
        notice(6, { event_name: 'action_assigned', fact: yesterday }),
      ],
    });
    await ready();
    expect(new Set(titles('asks'))).toEqual(
      new Set([
        'Zona sintética 1, hoy 07:00: una observación nueva',
        'Zona sintética 1, ayer: 3 observaciones',
        'Zona sintética 2, ayer 17:39: una observación nueva',
        'Zona sintética 1, ayer 17:39: se puso una acción',
      ]),
    );
    const group = part('group');
    expect(group.getAttribute('aria-expanded')).toBe('false');
    expect(group.querySelector('small')?.textContent).toBe(
      'Dime si pasaron de verdad. Lo más reciente, a las 17:39',
    );
    fireEvent.click(group);
    expect(group.getAttribute('aria-expanded')).toBe('true');
    expect(
      [1, 2, 3].every((n) => group.parentElement?.querySelector(`[data-notice="${id(n)}"]`)),
    ).toBe(true);
  });

  it('m_inmediato_junto: lo inmediato no se junta, ni con otro igual (BR-LAZ-126)', async () => {
    const overdue = {
      event_name: 'finding_overdue',
      urgency: 'immediate',
      fact: { day: '2026-02-28', at: null },
    };
    await setup({ ...COORDINATOR, items: [notice(1, overdue), notice(2, overdue)] });
    await ready();
    expect(titles('asks')).toEqual([
      'Zona sintética 1, ayer: venció una acción',
      'Zona sintética 1, ayer: venció una acción',
    ]);
    expect(document.querySelector('[data-part="group"]')).toBeNull();
    expect(bell()).toBe('2');
  });

  it('m_sin_dia: lo que no se sabe cuándo fue no se junta ni dice una hora', async () => {
    const lost = {
      deep_link_ref: { kind: 'unavailable', id: ID },
      observation: null,
      fact: { day: null, at: null },
    };
    const { calls } = await setup({ ...COORDINATOR, items: [notice(1, lost), notice(2, lost)] });
    await ready();
    expect(titles('asks')).toEqual(
      Array.from({ length: 2 }, () => 'Zona sintética 1: una observación nueva'),
    );
    expect(small('asks')).toBe(text('scr15_notices.unavailable'));
    // Sin destino, tocarlo lo deja leído.
    const [first] = part('asks').querySelectorAll<HTMLElement>('button[data-part="open"]');
    if (first === undefined) throw new Error('Falta la fila');
    fireEvent.click(first);
    await waitFor(() => {
      expect(calls.marks).toHaveLength(1);
      expect(bell()).toBe('1');
      expect(waiting()).toBe('1');
    }, WAIT);
    expect(part('asks').querySelectorAll('[data-read="true"]')).toHaveLength(1);
  });

  it('m_solo_la_primera_pagina: un grupo repartido entre dos páginas del servidor sale entero', async () => {
    const { calls } = await setup({
      ...COORDINATOR,
      items: Array.from({ length: 30 }, (_, n) => notice(n + 1)),
      more: [notice(31), notice(32), told(33)],
    });
    await ready();
    expect(titles('asks')).toEqual(['Zona sintética 1, hoy: 32 observaciones']);
    expect(titles('know')).toHaveLength(1);
    expect(waiting()).toBe('32');
    expect(bell()).toBe('32');
    const listing = calls.reads.filter((url) => !url.searchParams.has('status'));
    expect(listing.map((url) => Object.fromEntries(url.searchParams))).toEqual([
      { limit: '200' },
      { limit: '200', after: CURSOR },
    ]);
  });

  it('m_grupo_partido: se pagina por filas; un grupo cuenta como una y no se parte', async () => {
    const day = (n: number) => `2026-02-${String(n).padStart(2, '0')}`;
    // 22 días con tres observaciones cada uno.
    const items = Array.from({ length: 66 }, (_, n) => {
      const on = day(Math.floor(n / 3) + 1);
      return notice(n + 1, { fact: { day: on, at: `${on}T15:00:00.000Z` } });
    });
    await setup({ ...COORDINATOR, items });
    await ready();
    const first = titles('asks');
    expect(first).toHaveLength(20);
    fireEvent.click(screen.getByRole('button', { name: text('components_structure.pager.next') }));
    const all = [...first, ...titles('asks')];
    expect(new Set(all).size).toBe(22);
    for (const title of all) expect(title).toMatch(/: 3 observaciones$/);
  });

  it('m_leido_delante: lo que falta por leer va antes que lo leído', async () => {
    await setup({
      ...COORDINATOR,
      items: [
        notice(1, { read_at: INSTANT }),
        notice(2, { fact: { day: '2026-02-12', at: '2026-02-12T22:39:00.000Z' } }),
      ],
    });
    await ready();
    expect(titles('asks')).toEqual([
      'Zona sintética 1, el 12 de febrero a las 17:39: una observación nueva',
      'Zona sintética 1, hoy 07:00: una observación nueva',
    ]);
    expect(small('asks', 1)).toBe('Dime si pasó de verdad. Leído');
  });

  it('m_inmediato_detras: lo inmediato sin leer va el primero de todos; leído, con lo leído', async () => {
    const overdue = (n: number, changes: Changes = {}) =>
      notice(n, {
        event_name: 'finding_overdue',
        urgency: 'immediate',
        fact: { day: '2026-02-12', at: null },
        ...changes,
      });
    await setup({
      ...COORDINATOR,
      items: [notice(1), overdue(2), overdue(3, { read_at: INSTANT })],
    });
    await ready();
    expect(titles('asks')).toEqual([
      'Zona sintética 1, el 12 de febrero: venció una acción',
      'Zona sintética 1, hoy 07:00: una observación nueva',
      'Zona sintética 1, el 12 de febrero: venció una acción',
    ]);
    expect(small('asks', 2)).toContain(text('scr15_notices.read'));
  });

  it('una aprobación retirada no dice cuál: puede ser la del montaje o la del uso', async () => {
    await setup({
      ...COORDINATOR,
      items: [
        notice(1, {
          event_name: 'gate_state_changed',
          urgency: 'immediate',
          fact: { gate_change: 'revoked' },
        }),
      ],
    });
    await ready();
    expect(titles('asks')).toEqual([
      'Zona sintética 1, hoy 07:00: se retiró una aprobación de la zona',
    ]);
    expect(part('asks').textContent).not.toContain('acuerdo');
  });

  it('m_retirada_confundida: activar sin acuerdo no se dice como una retirada, ni como si lo hubiera', async () => {
    const without = { fact: { gate_change: 'without_agreement' } } as const;
    await setup({
      ...COORDINATOR,
      items: [
        notice(1, { event_name: 'gate_state_changed', urgency: 'immediate', ...without }),
        notice(2, { event_name: 'zone_activated', ...without }),
      ],
    });
    await ready();
    expect(titles('asks')).toEqual([
      'Zona sintética 1, hoy 07:00: se activó sin acuerdo firmado',
      'Zona sintética 1, hoy 07:00: se aprobó el uso de la zona, sin acuerdo firmado',
    ]);
    expect(part('asks').textContent).not.toMatch(/retir|está aprobado/u);
  });

  it('m_pide_lo_respondido: si ya tiene respuesta, lo dice en vez de pedirla', async () => {
    const answered = (n: number) => {
      const base = notice(n);
      if (base.observation == null) throw new Error('Falta la observación');
      return { ...base, observation: { ...base.observation, lifecycle_state: 'open' } };
    };
    const first = await setup({ ...COORDINATOR, items: [answered(1)] });
    await ready();
    expect(small('asks')).toBe(text('scr15_notices.answered_one'));
    first.view.unmount();
    await setup({ ...COORDINATOR, items: [answered(1), answered(2), notice(3)] });
    await ready();
    expect(small('asks')).toContain(text('scr15_notices.waiting_one'));
  });

  it('m_lo_propio_a_la_vista: lo que hizo él va plegado aparte y no cuenta', async () => {
    const mine = (n: number) =>
      notice(n, { event_name: 'action_assigned', asks: false, own: true });
    await setup({ ...COORDINATOR, items: [notice(1), mine(2), mine(3)] });
    await ready();
    expect(titles('asks')).toEqual(['Zona sintética 1, hoy 07:00: una observación nueva']);
    expect(part('know').textContent).toContain(text('scr15_notices.none_know'));
    const own = part('own') as HTMLDetailsElement;
    expect(own.open).toBe(false);
    expect(own.querySelector('summary')?.textContent).toBe('Lo que hiciste tú (2 avisos)');
    expect(titles('own')).toEqual(['Zona sintética 1, hoy: 2 acciones puestas']);
    // Ni le pide mirar lo que él mismo puso.
    expect(small('own')).toBe('Lo hiciste tú. Lo más reciente, a las 07:00');
    expect(bell()).toBe('1');
  });

  it('m_grupo_de_un_toque: marcar un grupo marca los suyos uno a uno, y si falla lo dice', async () => {
    const { calls, view } = await setup({
      ...COORDINATOR,
      items: [told(1), told(2), notice(3)],
    });
    await ready();
    fireEvent.click(part('group'));
    expect(calls.marks).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Marcar los 2 como leídos' }));
    await waitFor(() => {
      expect([...calls.marks].sort()).toEqual([id(1), id(2)]);
      expect(part('know').querySelectorAll('[data-group][data-read="true"]')).toHaveLength(1);
    }, WAIT);
    expect(bell()).toBe('1');
    // m_invalida_por_aviso: la lista se pide al entrar y una sola vez más, al acabar.
    await settle();
    expect(calls.reads.filter((url) => !url.searchParams.has('status'))).toHaveLength(2);
    view.unmount();
    await setup({
      ...COORDINATOR,
      items: [told(1), told(2)],
      markResponse: () => apiError(500, 'internal_error'),
    });
    await ready();
    fireEvent.click(part('group'));
    fireEvent.click(screen.getByRole('button', { name: 'Marcar los 2 como leídos' }));
    expect((await screen.findByRole('alert', {}, WAIT)).textContent).toBe(
      text('scr15_notices.mark_failed'),
    );
  });
});

describe('SCR-15 · toda la fila abre su destino (entrega 7, 7A)', { timeout: 60_000 }, () => {
  beforeEach(() => {
    Element.prototype.scrollIntoView = () => undefined;
  });
  const STEPS = `/metrics?z=${ZONE}&d=2026-03-01&ver=${FOUND}`;
  const link = (n: number) =>
    document.querySelector<HTMLAnchorElement>(`[data-notice="${id(n)}"] a[data-part="open"]`);
  const need = (n: number) => {
    const found = link(n);
    if (found === null) throw new Error('Falta el aviso');
    return found;
  };

  it('m_al_detalle y m_abre_sin_leer: abre los cuatro pasos en su zona y su día, y lo marca', async () => {
    const { router, calls } = await setup({ ...COORDINATOR, items: [notice(1)] });
    await ready();
    expect(need(1).getAttribute('href')).toBe(STEPS);
    expect(need(1).textContent).toContain('una observación nueva');
    fireEvent.click(need(1));
    await waitFor(() => {
      const { pathname, search } = router.state.location;
      expect(`${pathname}${search}`).toBe(STEPS);
      expect(calls.marks).toEqual([id(1)]);
    }, WAIT);
    expect(router.state.location.state).toEqual({
      origin: { from: 'notices', notice: { id: id(1), pages: 1 } },
    });
  });

  it('abrir uno ya leído no lo vuelve a marcar, y si marcarlo falla se abre igual', async () => {
    const read = await setup({ ...COORDINATOR, items: [notice(1, { read_at: INSTANT })] });
    await ready();
    fireEvent.click(need(1));
    await settle();
    expect(read.calls.marks).toEqual([]);
    read.view.unmount();
    const { router } = await setup({
      ...COORDINATOR,
      items: [notice(1)],
      markResponse: () => apiError(500, 'internal_error'),
    });
    await ready();
    fireEvent.click(need(1));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe('/metrics');
    }, WAIT);
  });

  it('el de una zona abre esa zona', async () => {
    await setup({
      ...COORDINATOR,
      items: [
        told(1, {
          event_name: 'catalog_updated',
          deep_link_ref: { kind: 'zone', id: ZONE },
          observation: null,
        }),
      ],
    });
    await ready();
    expect(need(1).getAttribute('href')).toBe(`/zones?z=${ZONE}`);
  });

  it.each(['el botón de la pantalla', 'atrás'])(
    'm_vuelve_al_principio: con %s vuelve al mismo aviso, en su página, su grupo abierto y el foco',
    async (way) => {
      const day = (n: number) => `2026-02-${String(n).padStart(2, '0')}`;
      // Del 28 al 1 de febrero: en la segunda página, un grupo de dos.
      const items = [
        ...Array.from({ length: 28 }, (_, n) =>
          notice(n + 1, { fact: { day: day(28 - n), at: `${day(28 - n)}T15:00:00.000Z` } }),
        ),
        notice(40, { fact: { day: day(2), at: `${day(2)}T16:00:00.000Z` } }),
      ];
      const { router } = await setup({ ...COORDINATOR, items });
      await ready();
      fireEvent.click(
        screen.getByRole('button', { name: text('components_structure.pager.next') }),
      );
      fireEvent.click(within(part('asks')).getByRole('button', { expanded: false }));
      fireEvent.click(need(40));
      await waitFor(() => {
        expect(router.state.location.pathname).toBe('/metrics');
      }, WAIT);
      const { origin } = router.state.location.state as { origin: Origin };
      const place = returnTo(origin, 'una');
      expect(place.to).toBe('/notifications');
      await act(() =>
        way === 'atrás'
          ? router.navigate(-1)
          : router.navigate(place.to, { replace: true, state: place.state }),
      );
      await waitFor(() => {
        expect(link(40)).not.toBeNull();
        expect(document.activeElement).toBe(link(40));
      }, WAIT);
      expect(document.querySelector('[data-part="range"]')?.textContent).toContain('21–28');
    },
  );

  it('con otro rol más, la campana cuenta los dos grupos, sin lo que hizo él', async () => {
    const urgent = {
      ...notification(SECOND),
      event_name: 'integrity_compromised',
      urgency: 'immediate',
    };
    const { calls } = await setup({
      ...COORDINATOR,
      roles: ['coordinator_sst', 'administrator'],
      items: [notice(1), urgent, told(5), told(6, { own: true })],
    });
    await ready();
    expect(bell()).toBe('3');
    expect(titles('asks')).toContain(
      'Zona sintética 1, hoy 07:00: falló una comprobación del expediente',
    );
    for (const read of calls.reads) expect(read.searchParams.has('asks')).toBe(false);
  });
});
