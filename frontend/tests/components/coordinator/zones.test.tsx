/**
 * «Zonas», «Qué mido aquí» y «Para el productivo real» del coordinador SST (A-141, entrega 7, 7B).
 * Datos sintéticos: cinco zonas, dos en uso, con nombres que dicen lo contrario de lo que son.
 */
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { Link, Route, Routes, useLocation } from 'react-router';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import Zones from '@/pages/scr03/zones';
import Catalog from '@/pages/scr04/catalog';
import Gates from '@/pages/scr05/gates';
import Transparency from '@/pages/scr16/zone';
import { dayOf, isTrial, mandatoryOf, stepsOf } from '@/pages/shared/zoneStanding';
import type { ZoneStanding } from '@/ports/zoneStanding';
import { text } from '@/texts';

import { effectivePermissions } from '../../generators';
import { apiError, exampleFor } from '../../msw/handlers';
import { server } from '../../msw/server';
import { payload, version } from '../scr04/catalogSupport';
import { API, fixture, PLANT, WAIT } from '../scr13/support';
import { COORDINATOR, ZONES } from './support';

const NOW = Date.parse('2026-03-11T15:00:00.000Z');
const [FIRST = '', SECOND = '', THIRD = ''] = ZONES;

/** Una zona en uso como ensayo: compuertas aprobadas y ningún registro. */
function zoneOf(zone_id: string, changes: Partial<ZoneStanding> = {}): ZoneStanding {
  return {
    plant_id: PLANT,
    zone_id,
    in_use: true,
    not_in_use: null,
    mounting_status: 'approved',
    mounting_decided_at: '2026-02-01T15:00:00.000Z',
    usage_status: 'approved',
    usage_decided_at: '2026-03-01T23:25:00.000Z',
    usage_basis: 'unrecorded',
    node_assigned: true,
    last_heartbeat_at: '2026-03-11T14:59:00.000Z',
    reporting: true,
    catalog_version: 7,
    scope_record: false,
    site_test_closed_at: null,
    site_test_repeat: false,
    agreement_approved_at: null,
    ...changes,
  };
}
const UNUSED = {
  in_use: false,
  usage_status: 'pending',
  usage_decided_at: null,
  usage_basis: null,
} as const;
/** La segunda y la tercera, en uso; las demás, cada una con su porqué. */
const STANDINGS: readonly ZoneStanding[] = [
  zoneOf(FIRST, { ...UNUSED, not_in_use: 'usage_not_approved' }),
  zoneOf(SECOND),
  zoneOf(THIRD),
  zoneOf(ZONES[3] ?? '', {
    ...UNUSED,
    not_in_use: 'usage_not_approved',
    usage_status: 'revoked',
  }),
  zoneOf(ZONES[4] ?? '', {
    in_use: false,
    not_in_use: 'mounting_not_approved',
    mounting_status: 'revoked',
  }),
];
/** Aprobada y sin datos de su equipo desde hace semanas, o nunca, o sin equipo. */
const SILENT = {
  in_use: false,
  not_in_use: 'silent',
  reporting: false,
  last_heartbeat_at: '2026-02-20T03:00:00.000Z',
} as const;
const NEVER = { ...SILENT, not_in_use: 'never_reported', last_heartbeat_at: null } as const;
const UNASSIGNED = { ...NEVER, not_in_use: 'node_not_assigned', node_assigned: false } as const;
const DONE: Partial<ZoneStanding> = {
  scope_record: true,
  site_test_closed_at: '2026-02-10T15:00:00.000Z',
};

interface Options {
  readonly route?: string;
  readonly standings?: readonly ZoneStanding[] | 'fails' | 'never';
  /** Cuántas lecturas contesta; las demás se quedan esperando, o fallan. */
  readonly answers?: number;
  readonly afterwards?: 'fails';
  readonly waiting?: { readonly items: number; readonly more?: boolean };
  /** El recuento y la comprobación de la zona esperan a que se resuelva. */
  readonly held?: Promise<void>;
  readonly permissions?: readonly string[];
  readonly role?: 'coordinator_sst' | 'plant_manager';
}

function Where() {
  const { pathname, search } = useLocation();
  return (
    <>
      <output data-testid="where">{`${pathname}${search}`}</output>
      <Link to="/zones" data-testid="to_zones">
        {'Zonas'}
      </Link>
    </>
  );
}

async function open({
  route = '/zones',
  standings = STANDINGS,
  answers = Number.MAX_SAFE_INTEGER,
  afterwards,
  waiting = { items: 0 },
  held = Promise.resolve(),
  permissions = COORDINATOR,
  role = 'coordinator_sst',
}: Options = {}) {
  const f = await fixture([...permissions], {
    timeZone: 'America/Bogota',
    now: NOW,
    route,
    zones: ZONES,
    role,
  });
  const asked = { coverage: [] as string[], inbox: [] as URLSearchParams[], standing: 0 };
  server.use(
    http.get(`${API}/zones/standing`, () => {
      asked.standing += 1;
      if (standings === 'never' || asked.standing > answers)
        return afterwards === 'fails'
          ? apiError('internal_error', 500)
          : new Promise<never>(() => undefined);
      return standings === 'fails'
        ? apiError('internal_error', 500)
        : HttpResponse.json({ zones: standings });
    }),
    http.get(`${API}/zones/:zone/coverage/at`, async ({ params, request }) => {
      asked.coverage.push(String(params.zone));
      await held;
      return HttpResponse.json({
        zone_id: params.zone,
        instant: new URL(request.url).searchParams.get('instant'),
        state: 'observable',
        causes: [],
        layer: 'node_report',
        clock_basis: 'node',
        source_record_ids: [],
      });
    }),
    http.get(`${API}/loop/findings`, async ({ request }) => {
      asked.inbox.push(new URL(request.url).searchParams);
      await held;
      const page = exampleFor('list_findings_loop_findings_get') as { items: object[] };
      return HttpResponse.json({
        ...page,
        items: Array.from({ length: waiting.items }, () => page.items[0]),
        partitions: [],
        next_cursor: waiting.more === true ? 'siguiente' : null,
      });
    }),
  );
  const view = render(
    <>
      <Routes>
        <Route path="/zones" element={<Zones />} />
        <Route path="/zones/:zone_id/catalog" element={<Catalog />} />
        <Route path="/zones/:zone_id/gates" element={<Gates />} />
        <Route path="/transparency/:zone_id" element={<Transparency />} />
        <Route path="*" element={null} />
      </Routes>
      <Where />
    </>,
    { wrapper: f.Wrapper },
  );
  const part = (name: string) => view.container.querySelector(`[data-part="${name}"]`);
  const shown = (name: string) =>
    waitFor(() => {
      const found = part(name);
      if (found === null) throw new Error(`falta ${name}`);
      return found;
    }, WAIT);
  return { ...f, ...view, asked, part, shown };
}

const where = () => screen.getByTestId('where').textContent;
const zoneName = (index: number) => `Zona sintética ${String(index + 1)}`;
const names = (group: HTMLElement) =>
  within(group)
    .getAllByRole('button', { hidden: true })
    .map((each) => each.getAttribute('data-zone'));

describe('«Zonas»', { timeout: 40_000 }, () => {
  it('m_en_uso_por_nombre: abre en las zonas en uso y pliega las demás, con su porqué', async () => {
    const view = await open();
    const card = await view.shown('zone_card');
    expect(names(screen.getByRole('group', { name: text('scr03_zones.choose') }))).toEqual([
      SECOND,
      THIRD,
    ]);
    expect(card.querySelector('h2')?.textContent).toBe(zoneName(1));
    const rest = await view.shown('rest');
    expect((rest as HTMLDetailsElement).open).toBe(false);
    // La quinta tiene el montaje revocado: está retirada y no se ofrece (`retired_zones.test.tsx`).
    expect(rest.querySelector('summary')?.textContent).toBe('Otras zonas, sin usar (2)');
    expect([...rest.querySelectorAll('button small')].map((each) => each.textContent)).toEqual([
      'Su uso no está aprobado',
      'Su uso no está aprobado',
    ]);
    expect(view.part('blind')).toBeNull();
    await waitFor(() => {
      expect(view.part('zone_now')?.textContent).toContain('Viéndola ahora: la cámara ve bien.');
    }, WAIT);
    // Cada comprobación queda en la auditoría: solo la de la zona que se enseña.
    expect(view.asked.coverage).toEqual([SECOND]);
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_esconde_si_no_sabe: si no se puede saber cuáles están en uso, se enseñan todas', async () => {
    const view = await open({ standings: 'fails' });
    await view.shown('unknown_use');
    expect(names(screen.getByRole('group', { name: text('scr03_zones.choose') }))).toEqual([
      ...ZONES,
    ]);
    expect(view.part('rest')).toBeNull();
    // De lo que falta no se afirma nada.
    const real = view.container.querySelector('[data-slot="SCR-05:gates"]');
    expect(real?.textContent).toContain(text('scr03_zones.real_hint'));
    expect(real?.textContent).not.toContain(text('scr03_zones.trial'));
  });

  it('m_pliega_la_que_calla: una zona aprobada que dejó de verse queda arriba, con su aviso', async () => {
    const view = await open({
      standings: [
        zoneOf(FIRST, SILENT),
        zoneOf(SECOND),
        zoneOf(THIRD, NEVER),
        zoneOf(ZONES[3] ?? '', UNASSIGNED),
        zoneOf(ZONES[4] ?? '', { ...UNUSED, not_in_use: 'usage_not_approved' }),
      ],
    });
    const blind = await view.shown('blind');
    expect([...blind.querySelectorAll('li')].map((each) => each.textContent)).toEqual([
      // La hora de la planta: allí todavía era el 19.
      `Dejé de recibir datos de ${zoneName(0)} desde el 19 de febrero.`,
      `Nunca he recibido datos de ${zoneName(2)}, y su uso está aprobado.`,
      `${zoneName(3)} no tiene un equipo asignado, y su uso está aprobado.`,
    ]);
    expect(names(screen.getByRole('group', { name: text('scr03_zones.choose') }))).toEqual(
      ZONES.slice(0, 4),
    );
    expect(view.part('rest')?.querySelectorAll('button')).toHaveLength(1);
    // Se abre en una que sí se ve.
    expect(view.part('zone_card')?.querySelector('h2')?.textContent).toBe(zoneName(1));
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_ninguna_en_uso: si la única aprobada calla, no dice que ninguna esté en uso todavía', async () => {
    const view = await open({
      standings: ZONES.map((id, index) =>
        zoneOf(id, index === 0 ? SILENT : { ...UNUSED, not_in_use: 'usage_not_approved' }),
      ),
    });
    await view.shown('blind');
    expect(view.part('none_in_use')).toBeNull();
    expect(view.part('zone_card')?.querySelector('h2')?.textContent).toBe(zoneName(0));
    // Tampoco es un ensayo que funcione.
    expect(view.container.querySelector('[data-slot="SCR-05:gates"]')?.textContent).not.toContain(
      text('scr03_zones.trial'),
    );
  });

  it('m_calla_hace_horas: desde una hora sin datos lo dice el botón, aunque no sea la elegida', async () => {
    await open({
      standings: [
        zoneOf(FIRST, { last_heartbeat_at: '2026-03-11T13:59:00.000Z' }),
        zoneOf(SECOND, { last_heartbeat_at: '2026-03-11T14:01:00.000Z' }),
        ...STANDINGS.slice(2),
      ],
      route: `/zones?z=${SECOND}`,
    });
    const group = await screen.findByRole('group', { name: text('scr03_zones.choose') }, WAIT);
    const said = (id: string) =>
      group.querySelector(`[data-zone="${id}"] small`)?.textContent ?? null;
    expect(said(FIRST)).toBe('Sin datos desde el 11 de marzo, 08:59');
    expect(said(SECOND)).toBeNull();
  });

  it('m_silencio_inventado: con la pantalla abierta dos horas no dice que las zonas callen', async () => {
    const view = await open({ route: `/zones?z=${SECOND}`, answers: 1 });
    const group = await screen.findByRole('group', { name: text('scr03_zones.choose') }, WAIT);
    const third = () => group.querySelector<HTMLElement>(`[data-zone="${THIRD}"]`);
    expect(view.asked.standing).toBe(1);
    act(() => {
      view.clock.advance(2 * 3_600_000);
    });
    fireEvent.click(third() ?? group);
    // Se vuelve a leer, y hasta que conteste vale lo que se leyó: entonces sí enviaban datos.
    await waitFor(() => {
      expect(view.asked.standing).toBe(2);
    }, WAIT);
    expect(group.querySelector(`[data-zone="${SECOND}"] small`)).toBeNull();
  });

  it('m_relectura_fallida: si falla volver a leer, sigue lo de antes y dice de cuándo es', async () => {
    const view = await open({ route: `/zones?z=${SECOND}`, answers: 1, afterwards: 'fails' });
    const group = await screen.findByRole('group', { name: text('scr03_zones.choose') }, WAIT);
    expect(view.part('old_reading')).toBeNull();
    act(() => {
      view.clock.advance(2 * 3_600_000);
    });
    fireEvent.click(group.querySelector(`[data-zone="${THIRD}"]`) ?? group);
    expect((await view.shown('old_reading')).textContent).toBe(
      'No pude volver a comprobar las zonas. Esto es del 11 de marzo, 10:00.',
    );
    expect(view.part('unknown_use')).toBeNull();
    expect(view.part('rest')).not.toBeNull();
    expect(names(group)).toEqual([SECOND, THIRD]);
  });

  it('m_corte_callado: al cambiar de zona vuelve a leer, y un corte de verdad se dice', async () => {
    const standings = [...STANDINGS];
    const view = await open({ route: `/zones?z=${SECOND}`, standings });
    const group = await screen.findByRole('group', { name: text('scr03_zones.choose') }, WAIT);
    const pick = (id: string) => {
      fireEvent.click(group.querySelector(`[data-zone="${id}"]`) ?? group);
    };
    act(() => {
      view.clock.advance(60_000);
    });
    pick(THIRD);
    act(() => {
      view.clock.advance(2 * 3_600_000);
    });
    // La tercera sigue enviando datos; la segunda se quedó en el de antes.
    standings[2] = zoneOf(THIRD, { last_heartbeat_at: '2026-03-11T17:00:30.000Z' });
    pick(SECOND);
    await waitFor(() => {
      expect(group.querySelector(`[data-zone="${SECOND}"] small`)?.textContent).toBe(
        'Sin datos desde el 11 de marzo, 09:59',
      );
    }, WAIT);
    expect(group.querySelector(`[data-zone="${THIRD}"] small`)).toBeNull();
    // Con una lectura de hace menos de cinco minutos no se repite.
    expect(view.asked.standing).toBe(2);
  });

  it('m_todavia: si una tuvo el uso y se retiró, no dice «todavía»', async () => {
    const none = { ...UNUSED, not_in_use: 'usage_not_approved' } as const;
    const revoked = { ...none, usage_status: 'revoked' } as const;
    const view = await open({
      standings: ZONES.map((id, index) => zoneOf(id, index === 0 ? revoked : none)),
    });
    expect((await view.shown('none_in_use')).textContent).toBe('Ninguna zona está en uso.');
  });

  it('una zona que la respuesta no trae también se enseña', async () => {
    await open({ standings: STANDINGS.slice(1) });
    const group = await screen.findByRole('group', { name: text('scr03_zones.choose') }, WAIT);
    expect(names(group)).toEqual([FIRST, SECOND, THIRD]);
  });

  it('sin ninguna en uso, las demás quedan a la vista', async () => {
    const view = await open({
      standings: ZONES.map((id) => zoneOf(id, { ...UNUSED, not_in_use: 'usage_not_approved' })),
    });
    await view.shown('none_in_use');
    expect((view.part('rest') as HTMLDetailsElement).open).toBe(true);
    expect(view.part('zone_card')).not.toBeNull();
  });

  it('m_zona_olvidada: la elegida va en la dirección y se recuerda, aunque no esté en uso', async () => {
    const first = await open();
    const rest = await first.shown('rest');
    fireEvent.click(rest.querySelector(`[data-zone="${ZONES[3] ?? ''}"]`) ?? rest);
    await waitFor(() => {
      expect(where()).toBe(`/zones?z=${ZONES[3] ?? ''}`);
    }, WAIT);
    expect((first.part('rest') as HTMLDetailsElement).open).toBe(true);
    expect(first.part('zone_card')?.querySelector('h2')?.textContent).toBe(zoneName(3));
    first.unmount();
    const again = await open();
    const card = await again.shown('zone_card');
    expect(card.querySelector('h2')?.textContent).toBe(zoneName(3));
    // Y una dirección con zona manda sobre lo recordado.
    again.unmount();
    const asked = await open({ route: `/zones?z=${THIRD}` });
    expect((await asked.shown('zone_card')).querySelector('h2')?.textContent).toBe(zoneName(2));
    fireEvent.click(screen.getByRole('button', { name: new RegExp(`^${zoneName(1)}`) }));
  });

  it('cuántas esperan respuesta: por revisar y dudosas de esa zona, y «más de» si no caben', async () => {
    const view = await open({ route: `/zones?z=${SECOND}`, waiting: { items: 17 } });
    expect((await view.shown('waiting')).textContent).toBe(
      '17 observaciones esperan tu respuesta. Ver en Pendientes ›',
    );
    expect(view.part('see_waiting')?.getAttribute('href')).toBe(`/pending?z=${SECOND}`);
    const [query] = view.asked.inbox;
    expect(query?.getAll('zone_id')).toEqual([SECOND]);
    expect(query?.getAll('lifecycle_state')).toEqual(['received', 'in_review']);
    expect(query?.get('pending')).toBe('true');
    view.unmount();
    const more = await open({ route: `/zones?z=${SECOND}`, waiting: { items: 3, more: true } });
    expect((await more.shown('waiting')).textContent).toBe(
      'Más de 3 observaciones esperan tu respuesta. Ver en Pendientes ›',
    );
  });

  it.each([0, 17])(
    'm_filas_que_bajan: con %i por revisar, las filas no se mueven al llegar',
    async (items) => {
      let arrive: () => void = () => undefined;
      const held = new Promise<void>((done) => {
        arrive = done;
      });
      const view = await open({ route: `/zones?z=${SECOND}`, waiting: { items }, held });
      const card = await view.shown('zone_card');
      const places = () =>
        [...card.querySelectorAll<HTMLElement>('[data-reserve]')].map(({ className, dataset }) => [
          className,
          dataset.reserve,
        ]);
      const before = places();
      expect(before).toHaveLength(2);
      expect((await view.shown('counting')).textContent).toContain(text('scr03_zones.counting'));
      const link = () =>
        [view.part('kept_link'), view.part('see_waiting')].map((each) => each?.textContent);
      expect(link()).toEqual(['Ver en Pendientes ›', undefined]);
      act(() => {
        arrive();
      });
      await view.shown('waiting');
      await waitFor(() => {
        expect(view.part('zone_now')?.getAttribute('data-standing')).toBe('seen');
      }, WAIT);
      expect(places()).toEqual(before);
      // El enlace, o su sitio: nunca ninguno, nunca los dos.
      expect(link()).toEqual(
        items === 0 ? ['Ver en Pendientes ›', undefined] : [undefined, 'Ver en Pendientes ›'],
      );
      // Y los dos miden lo mismo.
      const here = dirname(fileURLToPath(import.meta.url));
      const css = readFileSync(resolve(here, '../../../src/pages/shared/zone.module.css'), 'utf8');
      expect(css).toMatch(
        /\.big > a,\s*\.big > \.kept \{[^}]*min-height: var\(--touch-target-min\);/,
      );
      for (const each of card.querySelectorAll<HTMLElement>('[data-reserve]'))
        expect(each.dataset.reserve?.length).toBeGreaterThanOrEqual(each.textContent.length);
    },
  );

  it('m_boton_en_vivo: cada pantalla de la zona con su dirección, sin vista en vivo', async () => {
    const view = await open({ route: `/zones?z=${SECOND}` });
    await view.shown('zone_rows');
    expect(
      [...view.container.querySelectorAll('[data-slot]')].map((link) => [
        link.getAttribute('data-slot'),
        link.getAttribute('href'),
      ]),
    ).toEqual([
      ['SCR-04:catalog', `/zones/${SECOND}/catalog`],
      ['SCR-08:solutions', `/zones/${SECOND}/solutions`],
      ['SCR-05:gates', `/zones/${SECOND}/gates`],
      ['SCR-03:coverage', `/zones/${SECOND}/coverage`],
      ['SCR-13:metrics', `/metrics?z=${SECOND}`],
      ['SCR-16:zone', `/transparency/${SECOND}`],
    ]);
    const real = view.container.querySelector('[data-slot="SCR-05:gates"]');
    expect(real?.textContent).toContain('Faltan 2 pasos obligatorios de 3 · Sin acuerdo firmado');
    expect(real?.textContent).toContain('Ensayo');
    expect(view.part('live_view')?.textContent).toBe(
      'La vista en vivo todavía no está disponible.',
    );
  });

  it('m_foco_perdido: al llegar desde otra pantalla el foco pasa al título, no en la primera carga', async () => {
    const view = await open({ route: `/zones/${SECOND}/coverage` });
    fireEvent.click(view.getByTestId('to_zones'));
    await view.shown('zone_card');
    expect(document.activeElement).toBe(screen.getByRole('heading', { level: 1 }));
    // Elegir otra zona no se lleva el foco.
    const other = screen.getByRole('button', { name: new RegExp(`^${zoneName(2)}`) });
    other.focus();
    fireEvent.click(other);
    await waitFor(() => {
      expect(where()).toBe(`/zones?z=${THIRD}`);
    }, WAIT);
    expect(document.activeElement).toBe(other);
    view.unmount();
    const direct = await open();
    await direct.shown('zone_card');
    expect(document.activeElement).toBe(document.body);
  });
});

describe('«Para el productivo real»', { timeout: 40_000 }, () => {
  const gates = `/zones/${SECOND}/gates`;
  const transparency = (changes: object = {}) => {
    server.use(
      http.get(`${API}/zones/:zone/transparency`, () =>
        HttpResponse.json({
          ...(exampleFor('transparency_zones__zone_id__transparency_get') as object),
          zone_id: SECOND,
          current_agreement: null,
          pending_confirmation_for_me: null,
          ...changes,
        }),
      ),
    );
  };
  const policy = (required_roles: readonly string[] | null) => {
    server.use(
      http.get(`${API}/plants/:plant/signatory-policy`, () =>
        required_roles === null
          ? apiError('not_found', 404)
          : HttpResponse.json({
              plant_id: PLANT,
              required_roles,
              minimum: 3,
              workers_role: 'copasst',
              updated_at: '2026-02-01T15:00:00.000Z',
            }),
      ),
    );
  };
  const steps = (container: HTMLElement) =>
    [...container.querySelectorAll('[data-part="step"]')].map((step) => [
      step.getAttribute('data-step'),
      step.getAttribute('data-state'),
    ]);

  it('m_compuerta_prueba_acta: con las compuertas aprobadas y sin registros, es un ensayo y faltan', async () => {
    transparency();
    policy(null);
    const view = await open({ route: gates });
    const headline = await view.shown('real_headline');
    expect(headline.textContent).toBe(
      'Funciona como ensayo desde el 1 de marzo.Para usarla en serio faltan 2 pasos obligatorios. Lo que registres ahora sirve para probar; no es evidencia formal.',
    );
    expect(steps(view.container)).toEqual([
      ['camera', 'done'],
      ['scope', 'missing'],
      ['test', 'missing'],
      ['agreement', 'recommended'],
    ]);
    const agreement = view.container.querySelector('[data-step="agreement"]');
    // Recomendado, nunca «Falta», y siempre dicho (A-144).
    expect(agreement?.textContent).toContain('Recomendado');
    expect(agreement?.textContent).not.toContain('Falta');
    expect(view.part('agreement')?.textContent).toBe('Sin acuerdo firmado.');
    // m_aprobador_callado: en uso, y nadie consta como quien lo aprobó.
    expect(view.part('approved_unrecorded')?.textContent).toBe('No consta quién aprobó el uso.');
    expect(view.part('signers')?.textContent).toBe(text('scr05_real.step.agreement.roles_default'));
    // La política de los casos que no se pueden cerrar no sale aquí.
    expect(view.container.textContent.toLocaleLowerCase('es-CO')).not.toMatch(
      /incerrable|cerrar|compuerta/,
    );
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_acuerdo_bloquea: con los tres obligatorios ya no es un ensayo, aunque no haya acuerdo', async () => {
    transparency();
    policy(['coordinator_sst', 'plant_manager', 'copasst']);
    const view = await open({ route: gates, standings: [zoneOf(SECOND, DONE)] });
    expect((await view.shown('real_headline')).textContent).toBe(
      'Está en uso desde el 1 de marzo.Los 3 pasos obligatorios tienen su registro. Queda por comprobar el acta.',
    );
    expect(view.part('agreement')?.textContent).toBe('Sin acuerdo firmado.');
    await waitFor(() => {
      expect(view.part('signers')?.textContent).toMatch(/^Lo firman: .+ y copasst\.$/i);
    }, WAIT);
  });

  it('m_acta_hecha: un acta que existe está registrada, dice lo que dice y en un ensayo se comprueba', async () => {
    transparency({
      declared_scope: {
        scope_text_es: 'Acta sintética: no acredita el montaje.',
        cameras: [
          {
            camera_id: '0190a1b2-0000-7000-8000-0000000000c1',
            framing_description_es: 'La entrada',
          },
          { camera_id: '0190a1b2-0000-7000-8000-0000000000c2', framing_description_es: 'El fondo' },
        ],
        minimum_coverage: null,
      },
    });
    policy(null);
    const trial = zoneOf(SECOND, { scope_record: true });
    const view = await open({ route: gates, standings: [trial] });
    const said = await view.shown('scope_text');
    const step = view.container.querySelector('[data-step="scope"]');
    expect(step?.getAttribute('data-state')).toBe('to_check');
    expect(step?.textContent).not.toContain('Hecho');
    expect(step?.querySelector('[aria-hidden]')?.textContent).toBe('2');
    expect(view.part('scope_registered')?.textContent).toBe(
      'Registrada el 1 de febrero. Compruébala antes del productivo real.',
    );
    expect(said.querySelector('blockquote')?.textContent).toBe(
      'Acta sintética: no acredita el montaje.',
    );
    expect([...said.querySelectorAll('li')].map((each) => each.textContent)).toEqual([
      'Cámara 1: La entrada',
      'Cámara 2: El fondo',
    ]);
    // Ni cumplida ni como si no hubiera acta: falta la prueba y el acta se comprueba.
    expect(view.part('real_headline')?.textContent).toContain('1 por hacer y 1 por comprobar');
    expect(mandatoryOf(trial)).toEqual({ total: 3, missing: 1, toCheck: 1 });
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_acta_dada_por_buena: con todo lo demás hecho sigue por comprobar, con su texto o diciendo que no se leyó', async () => {
    server.use(http.get(`${API}/zones/:zone/transparency`, () => apiError('internal_error', 500)));
    policy(null);
    const view = await open({ route: gates, standings: [zoneOf(SECOND, DONE)] });
    expect((await view.shown('scope_unread')).textContent).toBe(
      text('scr05_real.step.scope.unread'),
    );
    expect(view.part('scope_registered')?.textContent).toBe(
      'Registrada el 1 de febrero. Comprueba que describe lo que ve la cámara.',
    );
    expect(steps(view.container)[1]).toEqual(['scope', 'to_check']);
    expect(view.part('real_headline')?.textContent).toContain('Queda por comprobar el acta.');
  });

  it('m_prueba_vieja: una prueba hecha que hay que repetir no cuenta como hecha', async () => {
    transparency();
    policy(null);
    const view = await open({
      route: gates,
      standings: [zoneOf(SECOND, { ...DONE, site_test_repeat: true })],
    });
    expect((await view.shown('real_headline')).textContent).toContain(
      'Para usarla en serio: 1 por hacer y 1 por comprobar.',
    );
    const test = view.container.querySelector('[data-step="test"]');
    expect(test?.textContent).toContain('Por repetir');
    expect(test?.textContent).toContain('Se hizo el 10 de febrero, pero algo cambió');
  });

  it('m_montaje_revocado: con el montaje retirado no está en uso, ni es ensayo, ni tiene acta', async () => {
    transparency();
    policy(null);
    const revoked = zoneOf(SECOND, {
      ...DONE,
      in_use: false,
      not_in_use: 'mounting_not_approved',
      mounting_status: 'revoked',
      scope_record: false,
    });
    const view = await open({ route: gates, standings: [revoked] });
    expect((await view.shown('real_headline')).textContent).toBe(
      'No está en uso: el montaje de su cámara no está aprobado.Para usarla en serio falta 1 paso obligatorio.',
    );
    expect(isTrial(revoked)).toBe(false);
  });

  it.each([
    [SILENT, 'Su uso está aprobado, pero dejé de recibir datos el 19 de febrero.'],
    [NEVER, 'Su uso está aprobado, pero su equipo nunca ha enviado datos.'],
    [UNASSIGNED, 'Su uso está aprobado, pero no tiene un equipo asignado.'],
  ])(
    'm_funciona_callada: sin datos no dice que funciona ni da la cámara por hecha (%#)',
    async (lack, said) => {
      transparency();
      policy(null);
      const view = await open({ route: gates, standings: [zoneOf(SECOND, { ...DONE, ...lack })] });
      const headline = await view.shown('real_headline');
      expect(headline.textContent).toBe(
        `${said}Para usarla en serio: 1 por hacer y 1 por comprobar.`,
      );
      expect(steps(view.container)[0]).toEqual(['camera', 'missing']);
      expect(view.part('silent')?.textContent).toBe(
        lack === SILENT ? 'No recibo datos de su equipo desde el 19 de febrero.' : undefined,
      );
    },
  );

  it('sin el uso aprobado no dice que funcione ni que se pueda activar sin acuerdo', async () => {
    transparency();
    policy(null);
    const view = await open({
      route: gates,
      standings: [zoneOf(SECOND, { ...DONE, ...UNUSED, not_in_use: 'usage_not_approved' })],
    });
    expect((await view.shown('real_headline')).textContent).toBe(
      'Su uso todavía no está aprobado.Los 3 pasos obligatorios tienen su registro. Queda por comprobar el acta.',
    );
    expect(view.container.textContent).not.toMatch(/ya se puede|puedes activar/i);
  });

  it('m_firma_perdida: si un acuerdo espera su firma, se firma aquí', async () => {
    transparency({ pending_confirmation_for_me: '0190a1b2-0505-7000-8000-0000000000a2' });
    policy(null);
    const view = await open({ route: gates });
    await view.shown('confirm');
    expect(view.part('agreement')?.textContent).toContain(
      text('scr05_real.step.agreement.signing'),
    );
  });

  it('las fechas y las compuertas, plegadas y pedidas al abrirlas', async () => {
    transparency();
    policy(null);
    let asked = 0;
    const view = await open({ route: gates });
    server.use(
      http.get(`${API}/zones/:zone/gates`, () => {
        asked += 1;
        return HttpResponse.json({
          ...(exampleFor('gate_state_zones__zone_id__gates_get') as object),
          zone_id: SECOND,
          plant_id: PLANT,
        });
      }),
    );
    const technical = (await view.shown('technical')) as HTMLDetailsElement;
    expect(asked).toBe(0);
    technical.open = true;
    fireEvent(technical, new Event('toggle'));
    await view.shown('gate_state');
    expect(technical.textContent).toContain(text('scr05_real.heartbeat_at'));
    expect(technical.textContent).toContain(text('scr05_real.test_never'));
  });

  it('m_otro_rol: el gerente de planta conserva su pantalla de compuertas', async () => {
    transparency();
    policy(null);
    const view = await open({
      route: gates,
      role: 'plant_manager',
      permissions: effectivePermissions('customer_organization', ['plant_manager']),
    });
    await screen.findByRole('heading', { level: 1, name: text('navigation.scr05') }, WAIT);
    expect(view.part('real_headline')).toBeNull();
  });
});

describe('«Qué mido aquí»', { timeout: 40_000 }, () => {
  const base = payload();
  const [known] = base.standards;
  if (known === undefined) throw new Error('sin estándar');
  const ORG = '0190a1b2-0000-7000-8000-0000000000f1';
  function serve(after: 'action_plan_required' | 'controlled_risk' | 'fails' = 'controlled_risk') {
    const catalog = {
      ...base,
      zone_id: SECOND,
      plant_id: PLANT,
      organization_id: ORG,
      episode: { ...base.episode, grouping_window_ms: 30_000 },
      signals: [
        {
          signal_id: '0190a1b2-0000-7000-8000-0000000000c1',
          code: 'S-1',
          role: 'energy',
          asserted_level: 'high',
          source: { reader: 'lector', channel: 1 },
          description_es: 'Marcha',
        },
      ],
      standards: [
        { ...known, title_es: 'Situación conocida' },
        {
          ...known,
          standard_id: '0190a1b2-0000-7000-8000-000000000019',
          title_es: 'Situación que no sé decir',
          declared_text: 'Texto que declaró la planta.',
          // Con un rol que la zona no tiene en ninguna señal: no se sabe decir.
          family: 'guard_bypass',
          predicate: {
            all_of: [{ presence: true }, { signal_role: 'guard', value: 'asserted' }],
            min_duration_ms: 0,
          },
        },
      ],
    };
    const asked: string[] = [];
    server.use(
      http.get(`${API}/zones/:zone/catalog`, () =>
        HttpResponse.json({ ...version(7), zone_id: SECOND, catalog_version: 7, catalog }),
      ),
      http.get(`${API}/zones/:zone/catalog/versions`, () => {
        asked.push('versions');
        return HttpResponse.json({
          versions: [
            {
              ...version(7),
              catalog: undefined,
              zone_id: SECOND,
              issued_at: '2026-03-05T03:00:00.000Z',
              reason_es: 'TASK-000: motivo sintético del cambio.',
              changed_fields: ['thresholds', 'episode'],
            },
            { ...version(1), catalog: undefined, zone_id: SECOND, reason_es: 'Las primeras.' },
          ],
          next_after: null,
        });
      }),
      http.get(`${API}/loop/zones/:zone/standards/:standard/treatment`, ({ params }) =>
        after === 'fails'
          ? apiError('internal_error', 500)
          : HttpResponse.json({
              zone_id: SECOND,
              standard_id: params.standard,
              treatment: after,
              version: 1,
              effective_from: null,
              set_by: null,
              reason: null,
              record_id: null,
            }),
      ),
      http.get(`${API}/zones/:zone/regression`, () => {
        asked.push('regression');
        return HttpResponse.json({
          zone_id: SECOND,
          state: 'current',
          marked_at: null,
          cause: null,
          catalog_version: null,
          model_version: null,
          affected_row_ids: null,
        });
      }),
    );
    return asked;
  }
  const route = `/zones/${SECOND}/catalog`;
  const situations = (container: HTMLElement) => [
    ...container.querySelectorAll('[data-part="situation"]'),
  ];

  it('m_texto_inventado: la regla en claro, y la que no se sabe decir con su texto declarado', async () => {
    const asked = serve();
    const view = await open({ route });
    await view.shown('situation');
    await waitFor(() => {
      expect(view.container.querySelectorAll('[data-treatment="controlled_risk"]')).toHaveLength(2);
    }, WAIT);
    const [first, second] = situations(view.container);
    expect(first?.querySelector('h2')?.textContent).toBe('1. Situación conocida');
    expect(first?.querySelector('[data-part="when"]')?.textContent).toBe(
      'Hay alguien dentro de la zona mientras la máquina tiene energía. Todo a la vez y sin interrupción durante 1 segundo o más.',
    );
    expect(first?.querySelector('[data-part="after"]')?.textContent).toBe(
      text('scr04_measure.after.controlled_risk'),
    );
    expect(second?.getAttribute('data-said')).toBe('false');
    expect(second?.querySelector('q')?.textContent).toBe('Texto que declaró la planta.');
    expect(view.part('grouping')?.textContent).toBe(
      'Lo veo con 1 cámara. Si alguien sale y vuelve antes de 30 segundos, lo cuento como una sola observación.',
    );
    // Los cambios, sin la primera versión: no fue un cambio.
    const changes = [...view.container.querySelectorAll('[data-part="change"]')];
    expect(changes.map((each) => each.querySelector('p')?.textContent)).toEqual([
      '4 de marzo. Cambió: la confianza que pido a una detección y cómo junto lo que pasa seguido.',
    ]);
    // m_motivo_a_la_vista: el motivo firmado sigue, plegado.
    const reason = changes[0]?.querySelector('details');
    expect(reason).toHaveProperty('open', false);
    expect(reason?.textContent).toBe('Motivo firmadoTASK-000: motivo sintético del cambio.');
    // Ningún término técnico a la vista, ni pedido antes de desplegarlo.
    expect(view.container.querySelector('main')?.textContent).not.toMatch(
      /umbral|estándar|S-1|0190a1b2/i,
    );
    expect(asked).not.toContain('regression');
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('m_tecnico_borrado: los umbrales, las versiones y la prueba siguen, plegados', async () => {
    const asked = serve('action_plan_required');
    const view = await open({ route });
    const technical = (await view.shown('technical')) as HTMLDetailsElement;
    technical.open = true;
    fireEvent(technical, new Event('toggle'));
    await waitFor(() => {
      expect(technical.textContent).toContain(text('scr04.catalog.publication'));
      expect(asked).toContain('regression');
    }, WAIT);
    // Solo lectura: administrar el catálogo no es de este rol.
    expect(within(technical).queryByText(text('scr04.catalog.declare'))).toBeNull();
    expect(situations(view.container)[0]?.querySelector('[data-part="after"]')?.textContent).toBe(
      text('scr04_measure.after.action_plan_required'),
    );
  });

  it('m_despues_supuesto: sin poder leer el tratamiento no se dice qué pasa', async () => {
    serve('fails');
    const view = await open({ route });
    await waitFor(() => {
      expect(view.container.querySelectorAll('[data-treatment="unknown"]')).toHaveLength(2);
    }, WAIT);
  });

  it('m_otro_rol: el gerente de planta conserva su catálogo', async () => {
    serve();
    const view = await open({
      route,
      role: 'plant_manager',
      permissions: effectivePermissions('customer_organization', ['plant_manager']),
    });
    // Con el catálogo ya leído, y no solo mientras llega.
    await screen.findByText(text('scr04.catalog.publication'), {}, WAIT);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe(text('scr04.catalog.title'));
    expect(view.part('situation')).toBeNull();
  });
});

describe('la vista en vivo', { timeout: 40_000 }, () => {
  const serve = () => {
    server.use(
      http.get(`${API}/zones/:zone/transparency`, () =>
        HttpResponse.json({
          ...(exampleFor('transparency_zones__zone_id__transparency_get') as object),
          zone_id: SECOND,
          current_agreement: null,
          pending_confirmation_for_me: null,
        }),
      ),
    );
  };

  it('m_boton_en_vivo: el coordinador lee que todavía no está, sin ningún botón', async () => {
    serve();
    const view = await open({ route: `/transparency/${SECOND}` });
    expect((await view.shown('live_view_not_yet')).textContent).toBe(
      'La vista en vivo todavía no está disponible.',
    );
    expect(
      within(screen.getByRole('region', { name: text('live_view.title') })).queryByRole('button'),
    ).toBeNull();
  });
});

describe('los pasos, de los registros', () => {
  it('el acuerdo no cuenta entre los que faltan', () => {
    expect(mandatoryOf(zoneOf(SECOND))).toEqual({ total: 3, missing: 2, toCheck: 0 });
    expect(mandatoryOf(zoneOf(SECOND, DONE))).toEqual({ total: 3, missing: 0, toCheck: 1 });
    expect(isTrial(zoneOf(SECOND))).toBe(true);
    expect(isTrial(zoneOf(SECOND, DONE))).toBe(false);
    expect(isTrial(zoneOf(SECOND, { in_use: false, not_in_use: 'usage_not_approved' }))).toBe(
      false,
    );
  });

  it.each([
    { node_assigned: false },
    { reporting: false },
    { catalog_version: null },
  ] satisfies Partial<ZoneStanding>[])('cámara y reglas pide las tres cosas: %o', (lack) => {
    expect(stepsOf(zoneOf(SECOND, lack))[0]).toEqual({ id: 'camera', state: 'missing' });
  });

  it('el día, en la hora de la planta y con el año si es otro', () => {
    expect(dayOf('2026-03-11T04:30:00.000Z', 'America/Bogota', NOW)).toBe('10 de marzo');
    expect(dayOf('2025-12-11T23:25:00.000Z', 'America/Bogota', NOW)).toBe(
      '11 de diciembre de 2025',
    );
  });
});
