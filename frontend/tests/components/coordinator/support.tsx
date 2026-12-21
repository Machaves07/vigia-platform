/**
 * El inicio del coordinador SST (A-141) con datos como los reales: cinco zonas y solo dos con datos,
 * una caída, 17 confirmadas sin acción y 12 por revisar, todas de días anteriores. Todo sintético.
 */
import { render } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import type { ReactNode } from 'react';
import { Link, Route, Routes, useLocation } from 'react-router';

import Metrics from '@/pages/scr13/metrics';
import Zones from '@/pages/scr03/zones';
import Pending from '@/pages/scr08/pending';
import type { PendingWork } from '@/ports/scr08Pending';
import type { ZoneStanding } from '@/ports/zoneStanding';

import { effectivePermissions } from '../../generators';
import { server } from '../../msw/server';
import {
  findingId,
  measured,
  measuredDay,
  measuredZone,
  MEASURED_DAY,
  type Seen,
} from '../../support/measured';
import { API, fixture, PLANT } from '../scr13/support';

const NOW = Date.parse('2026-03-11T15:00:00.000Z');
export const ZONES = [1, 2, 3, 4, 5].map((n) => `0190a1b2-0000-7000-8000-00000000003${String(n)}`);
const NODE = '0190a1b2-0000-7000-8000-0000000000d1';
export const COORDINATOR = effectivePermissions('customer_organization', ['coordinator_sst']);
/** La más antigua por revisar: de ayer a las 23:30 en la planta, ya hoy en UTC. */
export const OLDEST = {
  finding_state_id: findingId(7),
  plant_id: PLANT,
  zone_id: ZONES[1] ?? '',
  subject_kind: 'finding',
  occurred_at: '2026-03-10T04:30:00.000Z',
};
export const UNACTED = { ...OLDEST, finding_state_id: findingId(8) };

export function workOf(overrides: Partial<PendingWork> = {}): PendingWork {
  const work = {
    to_review: 12,
    doubtful: 0,
    without_action: 17,
    in_progress: 0,
    overdue: 0,
    due_soon: 0,
    late_reviews: 0,
    zones: [],
    first_to_review: OLDEST,
    first_without_action: UNACTED,
    partitions: [],
    ...overrides,
  };
  return {
    total: work.to_review + work.doubtful + work.without_action + work.in_progress + work.overdue,
    ...work,
  };
}

type Standing = readonly [state: string, causes: readonly string[]];
/** Cómo se ve cada zona: la tercera, sin conexión; la cuarta, con la cámara tapada. */
const STANDINGS: readonly Standing[] = [
  ['observable', []],
  ['degraded', []],
  ['not_observable', ['no_communication']],
  ['not_observable', []],
  ['not_observable', ['zone_not_active']],
];

export interface World {
  readonly permissions?: readonly string[];
  readonly role?: 'coordinator_sst' | 'plant_manager' | 'administrator';
  readonly work?: PendingWork | 'fails';
  readonly route?: string;
  readonly standings?: readonly (Standing | 'fails')[];
  /** La comprobación de cada zona espera a que se resuelva. */
  readonly held?: Promise<void>;
  readonly seen?: readonly Seen[];
  /** Lo que contesta `GET /zones/standing`; por omisión, nada: se enseñan todas. */
  readonly zoneStandings?: readonly ZoneStanding[] | 'fails';
  /** `GET /zones/standing` espera a que se resuelva. */
  readonly standingHeld?: Promise<void>;
}

function Where(): ReactNode {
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

export async function world({
  permissions = COORDINATOR,
  role = 'coordinator_sst',
  work = workOf(),
  route = '/metrics',
  standings = STANDINGS,
  held = Promise.resolve(),
  seen = [{ at: 43, state: 'confirmed', seconds: 6 }],
  zoneStandings = [],
  standingHeld = Promise.resolve(),
}: World = {}) {
  const f = await fixture([...permissions], {
    timeZone: 'America/Bogota',
    now: NOW,
    route,
    zones: ZONES,
    role,
  });
  let served = work;
  const asked = { pending: 0, coverage: [] as string[], days: [] as string[] };
  server.use(
    http.get(`${API}/accreditation/measured-exposure`, ({ request }) => {
      const { searchParams } = new URL(request.url);
      const day = searchParams.get('from') ?? MEASURED_DAY;
      const only = searchParams.get('zone_id');
      asked.days.push(day);
      const silent = measuredDay({ day, gaps: [[0, 1440]], activeFrom: null, runningMs: 0 });
      const zones = ZONES.map((id, index) =>
        index < 2
          ? measuredZone(id, measuredDay({ day, seen: index === 0 ? seen : [] }), { node_id: NODE })
          : measuredZone(id, silent),
      );
      return HttpResponse.json(
        measured(only === null ? zones : zones.filter((zone) => zone.zone_id === only)),
      );
    }),
    http.get(`${API}/loop/pending`, () => {
      asked.pending += 1;
      return served === 'fails'
        ? HttpResponse.json({}, { status: 500 })
        : HttpResponse.json(served);
    }),
    // Cuáles están en uso no se sabe aquí: se enseñan todas (`zones.test.tsx` lo prueba).
    http.get(`${API}/zones/standing`, async () => {
      await standingHeld;
      return zoneStandings === 'fails'
        ? HttpResponse.json({}, { status: 500 })
        : HttpResponse.json({ zones: zoneStandings });
    }),
    http.get(`${API}/zones/:zone/coverage/at`, async ({ params, request }) => {
      const zone = String(params.zone);
      asked.coverage.push(zone);
      await held;
      const standing = standings[ZONES.indexOf(zone)];
      if (standing === undefined || standing === 'fails')
        return HttpResponse.json({}, { status: 500 });
      return HttpResponse.json({
        zone_id: zone,
        instant: new URL(request.url).searchParams.get('instant'),
        state: standing[0],
        causes: standing[1],
        layer: 'node_report',
        clock_basis: 'node',
        source_record_ids: [],
      });
    }),
  );
  const view = render(
    <>
      <Routes>
        <Route path="/metrics" element={<Metrics />} />
        <Route path="/zones" element={<Zones />} />
        <Route path="/pending" element={<Pending />} />
        <Route path="*" element={null} />
      </Routes>
      <Where />
    </>,
    { wrapper: f.Wrapper },
  );
  const part = (name: string) => view.container.querySelector(`[data-part="${name}"]`);
  /** Lo que el servidor responde desde ahora a «cuántas hay». */
  const serve = (next: PendingWork | 'fails') => {
    served = next;
  };
  return { ...f, ...view, asked, part, serve };
}
