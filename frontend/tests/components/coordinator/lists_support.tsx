/**
 * «Pendientes» e «Historial» del coordinador SST (A-141) con filas como las reales: de varios días, sin
 * exposición, dos en el mismo minuto, una zona unipersonal y cientos de riesgo controlado. Todo
 * sintético.
 */
import { render, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import type { ReactNode } from 'react';
import { Route, Routes, useLocation, useNavigate } from 'react-router';
import { expect } from 'vitest';

import Pending from '@/pages/scr08/pending';
import Record from '@/pages/scr08/record';
import type { Finding } from '@/ports/scr08Findings';
import type { ClosedFinding, ClosedSummary } from '@/ports/scr08History';

import { server } from '../../msw/server';
import { findingId } from '../../support/measured';
import { finding } from '../scr08/support';
import { API, fixture, OTHER, PLANT, WAIT, ZONE } from '../scr13/support';
import { COORDINATOR } from './support';

/** El miércoles 11 de marzo de 2026, a las 10:00 en la planta. */
const NOW = Date.parse('2026-03-11T15:00:00.000Z');

/** La hora `at` de la planta (UTC-5), como instante. */
const instant = (at: string) => new Date(Date.parse(`${at}:00.000-05:00`)).toISOString();

/** La fila `index` de la bandeja, ocurrida a la hora `at` de la planta. */
export function row(index: number, at: string, changes: Partial<Finding> = {}): Finding {
  return {
    ...finding(index),
    finding_state_id: findingId(index),
    subject_id: findingId(900 + index),
    plant_id: PLANT,
    zone_id: ZONE,
    lifecycle_state: 'received',
    occurred_at: instant(at),
    exposure_ms: 10_000,
    // Su tiempo en zona (A-154, E6): distinto de lo visto en marcha, para no confundirlos.
    time_in_zone_ms: 14_000,
    time_in_zone_approximate: false,
    counted_ms: 14_000,
    controlled_ms: 0,
    counted_status: 'counts',
    uncovered_ms: 0,
    shared_ms: 0,
    ...changes,
  };
}

export const ACTION = {
  control_review_due_at: null,
  summary: 'Poner un resguardo fijo en el acceso',
  assignee_role: 'plant_manager',
  has_evidence: false,
};

export function closedRow(
  index: number,
  at: string,
  changes: Partial<ClosedFinding> = {},
): ClosedFinding {
  return {
    finding_state_id: findingId(index),
    subject_kind: 'finding',
    plant_id: PLANT,
    zone_id: ZONE,
    family: 'coexistence',
    tier: 'tier_1',
    lifecycle_state: 'closed',
    classification_outcome: 'confirmed',
    reason_category: 'guard_bypassed',
    has_action: true,
    has_signed_root_cause: false,
    occurred_at: instant(at),
    time_aggregated: false,
    aggregation_window_minutes: null,
    exposure_ms: 10_000,
    // Su tiempo en zona (A-154, E6): distinto de lo visto en marcha, para no confundirlos.
    time_in_zone_ms: 14_000,
    time_in_zone_approximate: false,
    counted_ms: 14_000,
    controlled_ms: 0,
    counted_status: 'counts',
    uncovered_ms: 0,
    shared_ms: 0,
    closed_at: '2026-03-10T15:00:00.000Z',
    action: { ...ACTION, has_evidence: true },
    trial: false,
    ...changes,
  };
}

function Elsewhere(): ReactNode {
  const location = useLocation();
  return <output data-testid="state">{JSON.stringify(location.state)}</output>;
}

function Where(): ReactNode {
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  return (
    <>
      <output data-testid="where">{`${pathname}${search}`}</output>
      <button
        type="button"
        data-testid="back"
        onClick={() => {
          void navigate(-1);
        }}
      >
        {'atrás'}
      </button>
    </>
  );
}

interface Lists {
  readonly route: string;
  readonly items?: readonly Finding[];
  readonly partitions?: readonly { plant_id: string; notice: string }[];
  /** La bandeja nunca se acaba. */
  readonly endless?: boolean;
  readonly closed?: readonly ClosedFinding[];
  readonly summary?: Partial<ClosedSummary>;
  /** El resumen de los días anteriores a cada `before`; sin él, no hay más. */
  readonly earlier?: (before: string) => Partial<ClosedSummary>;
  readonly permissions?: readonly string[];
  readonly zones?: readonly string[];
}

export async function lists({
  route,
  items = [],
  partitions = [],
  endless = false,
  closed = [],
  summary = {},
  earlier = () => ({}),
  permissions = COORDINATOR,
  zones = [ZONE, OTHER],
}: Lists) {
  const f = await fixture([...permissions], {
    timeZone: 'America/Bogota',
    now: NOW,
    route,
    zones,
    role: 'coordinator_sst',
  });
  const asked = {
    inbox: [] as URLSearchParams[],
    closed: [] as URLSearchParams[],
    before: [] as (string | null)[],
  };
  server.use(
    http.get(`${API}/loop/findings`, ({ request }) => {
      const { searchParams } = new URL(request.url);
      asked.inbox.push(searchParams);
      return HttpResponse.json({
        items:
          searchParams.get('cursor') === null
            ? items.filter((each) => searchParams.get('pending') !== 'true' || each.pending)
            : [],
        zones: [],
        partitions,
        next_cursor: endless ? `sigue-${String(asked.inbox.length)}` : null,
      });
    }),
    http.get(`${API}/loop/closed-findings/summary`, ({ request }) => {
      const before = new URL(request.url).searchParams.get('before');
      asked.before.push(before);
      return HttpResponse.json({
        zones: [],
        partitions: [],
        controlled_days: [],
        next_before: null,
        ...(before === null ? summary : earlier(before)),
      });
    }),
    http.get(`${API}/loop/closed-findings`, ({ request }) => {
      const { searchParams } = new URL(request.url);
      asked.closed.push(searchParams);
      const states = searchParams.getAll('lifecycle_state');
      const wanted = searchParams.getAll('zone_id');
      const trial = searchParams.get('trial') === 'true';
      const found = closed.filter(
        (each) =>
          (trial ? each.trial : states.includes(each.lifecycle_state)) &&
          (wanted.length === 0 || wanted.includes(each.zone_id)) &&
          each.occurred_at >= (searchParams.get('from') ?? '') &&
          each.occurred_at < (searchParams.get('to') ?? '9'),
      );
      const from = Number(searchParams.get('cursor') ?? '0');
      const limit = Number(searchParams.get('limit'));
      return HttpResponse.json({
        items: found.slice(from, from + limit),
        partitions: [],
        next_cursor: from + limit < found.length ? String(from + limit) : null,
      });
    }),
  );
  const view = render(
    <>
      <Routes>
        <Route path="/pending" element={<Pending />} />
        <Route path="/history" element={<Record />} />
        <Route path="*" element={<Elsewhere />} />
      </Routes>
      <Where />
    </>,
    { wrapper: f.Wrapper },
  );
  const all = (selector: string) => [...view.container.querySelectorAll<HTMLElement>(selector)];
  const one = (selector: string) => view.container.querySelector<HTMLElement>(selector);
  return {
    ...f,
    ...view,
    asked,
    all,
    one,
    loaded: () =>
      waitFor(() => {
        expect(one('[data-part="group"]')).not.toBeNull();
      }, WAIT),
    where: () => view.getByTestId('where').textContent,
    state: () => JSON.parse(view.getByTestId('state').textContent) as unknown,
    /** Cada pestaña con su número. */
    tabs: () =>
      all('[data-tab]').map((tab) => [
        tab.dataset.tab,
        Number(tab.querySelector<HTMLElement>('[data-value]')?.dataset.value),
      ]),
    rows: () => all('[data-row]').map((each) => each.dataset.row),
    /** Pulsa lo que encuentra `selector`. */
    press: (selector: string) => {
      const found = one(selector);
      if (found === null) throw new Error(`Falta ${selector}`);
      found.click();
    },
  };
}
