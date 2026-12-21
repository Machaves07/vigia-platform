/**
 * «Ensayo» en la consola (A-152): lo que pasó antes del día desde el que cuenta su zona se encuentra
 * en el Historial, se abre entero y no pide nada; una semana o un mes partidos no se confunden con
 * días sin dato. Datos sintéticos. Cada garantía lleva el nombre de su mutación.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { Route, Routes } from 'react-router';
import { beforeEach, describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { RealUse } from '@/pages/scr05/gates/RealUse';
import RootCausePage from '@/pages/scr11/root_cause';
import Metrics from '@/pages/scr13/metrics';
import { fill, longDay } from '@/pages/scr13/metrics/format';
import Weekly from '@/pages/scr13/weekly';
import { allowedOn, isTrialDay, trialOfAll, trialUntil } from '@/pages/shared/Trial';
import { isTrial } from '@/pages/shared/zoneStanding';
import type { ZoneStanding } from '@/ports/zoneStanding';
import { text } from '@/texts';

import { server } from '../msw/server';
import { findingId, measured, measuredDay, measuredZone } from '../support/measured';
import { datesBetween, summary, summaryDay, summaryZone } from '../support/measured_summary';
import { closedRow, lists } from './coordinator/lists_support';
import { fixture as detailFixture, detail, WAIT as DETAIL_WAIT } from './scr08/detail_support';
import { detail as closureDetail, load, renderClosure } from './scr09/closure_support';
import { analysis, fakeLoop, providers as rootCauseFixture, renderAt } from './scr11/support';
import {
  areaIndicators,
  echo,
  FABRICATION,
  fixture as processFixture,
  IndicatorsHost,
  READ,
} from './scr13/process_support';
import { reviewing, scene, SEEN } from './scr13/review_support';
import { API, fixture, OTHER, PLANT, WAIT, ZONE } from './scr13/support';

/** Las dos zonas del área de los indicadores de ejemplo. */
const [ZONA_A = '', ZONA_B = ''] = areaIndicators('day').groups[0]?.parts.map(({ id }) => id) ?? [];
const NOW = Date.parse('2026-03-11T15:00:00.000Z');
const SINCE = '2026-03-10';
const COORDINATOR = [
  'metrics.read',
  'exposure.read',
  'catalog.read',
  'findings.read',
  'findings.classify',
];
const mark = (container: ParentNode) => container.querySelectorAll('[data-part="trial"]');
const note = (container: ParentNode) => container.querySelector('[data-part="trial_note"]');

function standing(changes: Partial<ZoneStanding> = {}): ZoneStanding {
  return {
    plant_id: PLANT,
    zone_id: ZONE,
    in_use: true,
    not_in_use: null,
    mounting_status: 'approved',
    mounting_decided_at: null,
    usage_status: 'approved',
    usage_decided_at: '2026-02-20T15:00:00.000Z',
    node_assigned: true,
    last_heartbeat_at: '2026-03-11T14:59:00.000Z',
    reporting: true,
    catalog_version: 7,
    scope_record: false,
    site_test_closed_at: null,
    site_test_repeat: false,
    usage_basis: 'unrecorded',
    agreement_approved_at: null,
    ...changes,
  };
}

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});

describe('«Ensayo»', { timeout: 60_000 }, () => {
  it('m_dia_de_inicio: ese día ya cuenta; el anterior, no; sin fecha, nunca', () => {
    expect(isTrialDay({ counts_from: SINCE }, '2026-03-09')).toBe(true);
    expect(isTrialDay({ counts_from: SINCE }, SINCE)).toBe(false);
    expect(isTrialDay({ counts_from: null }, '2020-01-01')).toBe(false);
    expect(isTrialDay({}, '2020-01-01')).toBe(false);
    expect(trialUntil([{ counts_from: SINCE }, { counts_from: '2026-03-12' }], '2026-03-01')).toBe(
      '2026-03-12',
    );
    expect(trialUntil([{ counts_from: SINCE }], SINCE)).toBeNull();
    // m_todas: «es del ensayo» se dice de varias zonas solo si lo es en todas.
    expect(trialOfAll([{ counts_from: SINCE }, {}], '2026-03-01')).toBeNull();
    expect(trialOfAll([{ counts_from: SINCE }], '2026-03-01')).toBe(SINCE);
    expect(trialOfAll([], '2026-03-01')).toBeNull();
  });

  it('m_pide_acciones: sobre un caso del ensayo solo queda mirar', () => {
    const all = [
      'findings.read',
      'evidence.read',
      'findings.classify',
      'review_queue.resolve',
      'actions.manage',
      'findings.close_and_sign',
      'root_cause.analyze',
    ];
    expect(allowedOn(all, true)).toEqual(['findings.read', 'evidence.read']);
    expect(allowedOn(all, false)).toEqual(all);
    expect(allowedOn(all, undefined)).toEqual(all);
  });

  it('m_sin_pestana: el Historial los tiene en su lista, también sin responder y abiertos', async () => {
    const view = await lists({
      route: '/history?t=trial',
      summary: {
        zones: [
          { zone_id: ZONE, closed: 1, discarded: 0, controlled_risk: 0, trial: 2 },
          { zone_id: OTHER, closed: 0, discarded: 0, controlled_risk: 0, trial: 1 },
        ],
      },
      closed: [
        closedRow(1, '2026-03-08T08:20', {
          trial: true,
          lifecycle_state: 'received',
          classification_outcome: null,
          reason_category: null,
          closed_at: null,
          action: null,
        }),
        closedRow(2, '2026-03-07T08:20', {
          trial: true,
          lifecycle_state: 'open',
          closed_at: null,
          action: null,
        }),
      ],
    });
    await waitFor(() => {
      expect(view.rows()).toEqual([1, 2].map(findingId));
    }, WAIT);
    expect(view.tabs().at(-1)).toEqual(['trial', 3]);
    const asked = view.asked.closed.at(-1);
    expect(asked?.get('trial')).toBe('true');
    expect(asked?.getAll('lifecycle_state')).toEqual([]);
    for (const id of [1, 2]) {
      const row = view.one(`[data-row="${findingId(id)}"]`);
      expect(row?.querySelector('[data-part="trial"]')?.textContent).toBe(text('common.trial'));
      expect(row?.textContent).toContain(text('scr08_lists.trial.left_open'));
    }
    expect(await axe(document.body)).toHaveNoViolations();
  });

  it('sin ningún caso del ensayo, el Historial es el de siempre', async () => {
    const view = await lists({
      route: '/history',
      summary: {
        zones: [{ zone_id: ZONE, closed: 1, discarded: 0, controlled_risk: 0, trial: 0 }],
      },
      closed: [closedRow(1, '2026-03-09T08:20')],
    });
    await waitFor(() => {
      expect(view.rows()).toEqual([findingId(1)]);
    }, WAIT);
    expect(view.tabs().map(([id]) => id)).toEqual(['closed', 'excluded', 'controlled']);
    expect(view.one('[data-part="trial"]')).toBeNull();
  });

  it.each([true, false])('el detalle por enlace se ve entero; ensayo: %s', async (trial) => {
    const env = await detailFixture({
      permissions: ['findings.read', 'coverage.read', 'actions.manage'],
    });
    env.responses.detail = () => HttpResponse.json({ ...detail(), trial });
    const { container } = env.view();
    await screen.findByRole('region', { name: text('scr08.detail.summary') }, DETAIL_WAIT);
    // m_siguiente_paso: lo que sigue solo se propone si el caso cuenta.
    await waitFor(() => {
      expect(note(container) !== null).toBe(trial);
      expect(container.querySelector('[data-part="next_step"]') !== null).toBe(!trial);
      expect(mark(container).length > 0).toBe(trial);
    }, DETAIL_WAIT);
  });

  it.each([true, false])(
    'la observación en sus pasos no pide respuesta; ensayo: %s',
    async (trial) => {
      const view = await scene({
        route: reviewing(1),
        detail: { trial },
      });
      await waitFor(() => {
        expect(view.asked.detail).toContain(findingId(1));
        expect(note(view.container) !== null).toBe(trial);
        // m_se_puede_clasificar: las respuestas solo están si cuenta.
        expect(view.container.querySelectorAll('[data-answer]').length > 0).toBe(!trial);
      }, WAIT);
      // La cola de lo pendiente del día no sigue por aquí.
      expect(view.container.querySelector('[data-part="left"]') !== null).toBe(!trial);
    },
  );

  async function openMetrics(route: string, ...handlers: Parameters<typeof server.use>) {
    const f = await fixture(COORDINATOR, {
      timeZone: 'America/Bogota',
      now: NOW,
      route: `/metrics${route}`,
      zones: [ZONE, OTHER],
    });
    server.use(...handlers);
    return render(
      <Routes>
        <Route path="/metrics" element={<Metrics />} />
      </Routes>,
      { wrapper: f.Wrapper },
    );
  }

  it('m_ensayo_sin_dato: en una semana partida, lo de antes se pinta como «Ensayo» y no como sin dato', async () => {
    const { container } = await openMetrics(
      `?z=${ZONE}&v=semana&d=2026-03-11`,
      http.get(`${API}/accreditation/measured-exposure/summary`, ({ request }) => {
        const url = new URL(request.url);
        const [from, to] = [url.searchParams.get('from') ?? '', url.searchParams.get('to') ?? ''];
        const days = datesBetween(from, to)
          .filter((day) => day >= SINCE)
          .map((day) =>
            day > '2026-03-11'
              ? summaryDay(day, { received: 0, expected: 0, elapsed: 0 })
              : summaryDay(day, { seconds: 36 }),
          );
        return HttpResponse.json(
          summary(from, to, [{ ...summaryZone(ZONE, days), counts_from: SINCE }]),
        );
      }),
    );
    const days = await waitFor(() => {
      const found = container.querySelector('[data-part="period_days"]');
      if (found === null) throw new Error('Falta la semana');
      return found;
    }, WAIT);
    const gaps = [...days.querySelectorAll<HTMLElement>('li[data-kind]')].map((gap) => [
      gap.dataset.kind,
      gap.textContent,
    ]);
    expect(gaps[0]).toEqual(['trial', expect.stringContaining(text('common.trial'))]);
    expect(gaps.map(([kind]) => kind)).not.toContain('none');
    expect(container.querySelector('[data-part="trial_crossing"]')?.textContent).toBe(
      fill('common.trial_crossing', { day: longDay(SINCE) }),
    );
    // La tabla lo dice con la misma palabra.
    const cells = [...container.querySelectorAll('table tr')].filter((row) =>
      row.textContent.includes(longDay('2026-03-09')),
    );
    expect(cells[0]?.textContent).toContain(text('common.trial'));
    expect(cells[0]?.textContent).not.toContain(text('scr13_day.no_data'));
    expect(await axe(container)).toHaveNoViolations();
  });

  const pendingZone = (zone: string, since: string | null) =>
    measuredZone(zone, measuredDay({ day: '2026-03-09', seen: [...SEEN] }), { counts_from: since });
  const serveDay = (first: string | null, second: string | null) => {
    server.use(
      http.get(`${API}/accreditation/measured-exposure`, ({ request }) => {
        const wanted = new URL(request.url).searchParams.get('zone_id');
        const zones = [pendingZone(ZONE, first), pendingZone(OTHER, second)];
        return HttpResponse.json(
          measured(zones.filter((zone) => wanted === null || zone.zone_id === wanted)),
        );
      }),
    );
  };

  it('un día entero del ensayo se ve completo, con su marca y sin pedir que se revise', async () => {
    serveDay(SINCE, SINCE);
    const { container } = await openMetrics(`?z=${ZONE}&d=2026-03-09`);
    await waitFor(() => {
      expect(note(container)?.textContent).toContain(longDay(SINCE));
    }, WAIT);
    const rows = [...container.querySelectorAll('[data-part="observations"] li[data-state]')];
    expect(rows).toHaveLength(SEEN.filter(({ state }) => state !== 'controlled').length);
    // m_dia_pide_revisar
    expect(rows.every((row) => row.textContent.includes(text('scr13_day.list.see')))).toBe(true);
  });

  it('m_una_calla_a_todas: con una zona del ensayo y otra que cuenta, se empieza por la que cuenta', async () => {
    serveDay(SINCE, null);
    const { container } = await openMetrics('?d=2026-03-09');
    await waitFor(() => {
      expect(container.querySelectorAll('[data-part="zone"]')).toHaveLength(2);
    }, WAIT);
    expect(note(container)).toBeNull();
    expect(mark(container)).toHaveLength(1);
    const links = [...container.querySelectorAll('a')].map((link) => link.getAttribute('href'));
    const reviews = links.filter((href) => href?.includes('ver='));
    expect(reviews.length).toBeGreaterThan(0);
    expect(reviews.every((href) => href?.includes(OTHER))).toBe(true);
  });

  it('el resumen semanal de un mes del ensayo lo dice', async () => {
    const f = await fixture([...COORDINATOR, 'findings.read'], {
      timeZone: 'America/Bogota',
      now: Date.parse('2026-04-03T15:00:00.000Z'),
    });
    server.use(
      http.get(`${API}/zones/standing`, () =>
        HttpResponse.json({ zones: [standing({ counts_from: '2026-04-01' })] }),
      ),
    );
    const { container } = render(<Weekly />, { wrapper: f.Wrapper });
    await waitFor(() => {
      expect(note(container)?.textContent).toContain(longDay('2026-04-01'));
    }, WAIT);
  });

  it.each([true, false])('el cierre no ofrece evidencia ni firma; ensayo: %s', async (trial) => {
    const { container } = await renderClosure('closure', {
      detail: { ...closureDetail, lifecycle_state: 'action_assigned', trial },
    });
    await load();
    await waitFor(() => {
      expect(note(container) !== null).toBe(trial);
      expect(container.querySelectorAll('form').length > 0).toBe(!trial);
    }, WAIT);
  });

  it.each([true, false])('la reapertura no ofrece su formulario; ensayo: %s', async (trial) => {
    const { container } = await renderClosure('reopening', {
      detail: { ...closureDetail, lifecycle_state: 'closed', trial },
    });
    await load();
    await waitFor(() => {
      expect(note(container) !== null).toBe(trial);
    }, WAIT);
    const form = screen.queryByRole('form', { name: text('scr09.reopening.title') });
    expect(form !== null).toBe(!trial);
  });

  it.each([
    ['sin empezar', true, null],
    ['sin empezar', false, null],
    ['guardado', true, analysis()],
    ['guardado', false, analysis()],
  ] as const)(
    'el análisis de causa %s no se empieza ni se retoma; ensayo: %s',
    async (_, trial, saved) => {
      const f = await rootCauseFixture();
      const loop = fakeLoop();
      loop.state.inProgressResponse = () =>
        HttpResponse.json({ analysis: saved, assistant_request_id: null, trial });
      loop.install(f.clock);
      const { container } = renderAt(<RootCausePage />, f.Providers);
      const action = text(saved === null ? 'scr11.start' : 'scr11.continue');
      await waitFor(() => {
        expect(note(container) !== null).toBe(trial);
        expect(screen.queryByRole('button', { name: action }) !== null).toBe(!trial);
      }, WAIT);
    },
  );

  it.each([
    ['todas, con el periodo entero anterior', '2027-01-01', '2027-01-01', null, 'trial_note'],
    ['solo una zona', '2027-01-01', null, null, 'trial_some'],
    ['el servidor cortó el periodo', '2026-12-01', '2026-12-01', '2026-12-01', 'trial_crossing'],
    ['sin fecha', null, null, null, null],
  ] as const)('Indicadores dice si es del ensayo: %s', async (_, first, second, cut, said) => {
    const f = await processFixture([...READ, 'catalog.read']);
    server.use(
      http.get(`${API}/zones/standing`, () =>
        HttpResponse.json({
          zones: [
            standing({ zone_id: ZONA_A, counts_from: first }),
            standing({ zone_id: ZONA_B, counts_from: second }),
          ],
        }),
      ),
      http.get(`${API}/indicators/shifts`, ({ request }) =>
        HttpResponse.json(
          echo({ ...areaIndicators('day'), counts_from: cut }, new URL(request.url).searchParams),
        ),
      ),
    );
    const { container } = render(<IndicatorsHost />, { wrapper: f.Wrapper });
    await screen.findByRole('option', { name: 'Fabricación' }, WAIT);
    fireEvent.change(screen.getByLabelText(text('area_filter.label')), {
      target: { value: FABRICATION },
    });
    fireEvent.click(screen.getByRole('button', { name: text('scr13_process.indicators.consult') }));
    const day = longDay(cut ?? '2027-01-01');
    await waitFor(() => {
      expect(container.querySelector('[data-part="indicators"]')).not.toBeNull();
      const whole = note(container)?.textContent ?? null;
      const partial = container.querySelector('[data-part="trial_crossing"]')?.textContent ?? null;
      if (said === null) expect([whole, partial]).toEqual([null, null]);
      else if (said === 'trial_note') {
        expect(whole).toContain(fill('common.trial_before', { day }));
        expect(partial).toBeNull();
      } else expect([whole, partial]).toEqual([null, fill(`common.${said}`, { day })]);
    }, WAIT);
  });

  it('m_en_uso_desde: la zona dice el día desde el que cuenta y deja de ser un ensayo', async () => {
    // Sin todos sus registros es un ensayo, hasta que llega el día desde el que cuenta.
    expect(isTrial(standing())).toBe(true);
    expect(isTrial(standing({ counts_from: null }))).toBe(true);
    expect(isTrial(standing({ counts_from: '2026-03-01' }))).toBe(false);
    const f = await fixture(COORDINATOR, { timeZone: 'America/Bogota', now: NOW });
    server.use(
      http.get(`${API}/zones/standing`, () =>
        HttpResponse.json({ zones: [standing({ counts_from: '2026-03-01' })] }),
      ),
    );
    const { container } = render(<RealUse zoneId={ZONE} />, {
      wrapper: f.Wrapper,
    });
    await waitFor(() => {
      expect(container.textContent).toContain('1 de marzo');
    }, WAIT);
    expect(container.textContent).not.toContain('20 de febrero');
  });
});
