/** TASK-625: datos exclusivamente sintéticos (una planta, dos áreas y tres zonas) y el armazón real. */
import { cleanup } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach } from 'vitest';
import { createPortConnection, createTransport, installTransport } from '@/ports/base';
import { IndicatorsView } from '@/pages/scr13/process/IndicatorsView';
import { MinuteView } from '@/pages/scr13/process/MinuteView';
import { measuredPort } from '@/ports/scr13Measured';
import type { Indicators, MinutePoint, MinuteSeries, Totals } from '@/ports/scr13Process';
import {
  createScreenQueryCache,
  policyFor,
  screenKey,
  ScreenQueryProvider,
  useScreenQuery,
} from '@/state/query';
import { createSessionStore, SessionProvider, useUiSession } from '@/state/session';
import { FakeClock } from '../../support/fakeClock';
import { meResponse } from '../../support/session';
import { server } from '../../msw/server';

export const API = 'http://localhost';
export const WAIT = { timeout: 10_000 };
export const TZ = 'America/Bogota';
const PLANT = '0190a1b2-0000-7000-8000-000000000603';
export const FABRICATION = '0190a1b2-0000-7000-8000-0000000006a1';
const CONVERSION = '0190a1b2-0000-7000-8000-0000000006a2';
export const POPE = '0190a1b2-0000-7000-8000-000000000631';
export const FOSO = '0190a1b2-0000-7000-8000-000000000632';
const LINE = '0190a1b2-0000-7000-8000-000000000633';
export const STANDARD = '0190a1b2-0000-7000-8000-0000000006c1';
/** 01-12-2026 a las 00:00 en Bogotá (UTC-5). */
export const DAY_START = Date.parse('2026-12-01T05:00:00.000Z');
const MINUTE = 60_000;

export const READ = ['metrics.read', 'catalog.read'];

export function hierarchy(organizationId: string) {
  return {
    organization: {
      organization_id: organizationId,
      code: 'ORG-SINT',
      name: 'Organización sintética',
      kind: 'client',
      status: 'active',
    },
    plants: [
      {
        plant_id: PLANT,
        code: 'P-SINT',
        name: 'Planta sintética',
        timezone: TZ,
        country: 'CO',
        status: 'active',
        data_region: 'co',
        areas: [
          {
            area_id: FABRICATION,
            plant_id: PLANT,
            code: 'FAB',
            name: 'Fabricación',
            status: 'active',
          },
          {
            area_id: CONVERSION,
            plant_id: PLANT,
            code: 'CON',
            name: 'Conversión',
            status: 'active',
          },
        ],
        zones: [
          { zone_id: POPE, name: 'Zona Azul Pope', area_id: FABRICATION },
          { zone_id: FOSO, name: 'Zona Roja Foso', area_id: FABRICATION },
          { zone_id: LINE, name: 'Zona de línea', area_id: CONVERSION },
        ].map((zone, index) => ({
          ...zone,
          plant_id: PLANT,
          code: `Z-${String(index)}`,
          node_id: null,
        })),
      },
    ],
    nodes: [],
  };
}

/** Catálogo vigente sintético: P1 y el jumbo con rol `guard`, la marcha con su umbral. */
export function catalogVersion(
  zoneId: string,
  { single = false, window = 60, threshold = true } = {},
) {
  return {
    zone_id: zoneId,
    catalog_version: 3,
    issued_at: '2026-11-30T12:00:00.000Z',
    issued_by: STANDARD,
    role_in_use: 'administrator',
    reason_es: 'Versión sintética de prueba.',
    changed_fields: [],
    superseded_at: null,
    single_occupancy: single,
    aggregation_window_minutes: window,
    catalog: {
      zone_id: zoneId,
      standards: [{ standard_id: STANDARD, title_es: 'Persona con la puerta de acceso cerrada' }],
      signals: [
        { code: 'DOOR-P1', role: 'guard' },
        { code: 'JUMBO-IN-POSITION', role: 'guard' },
        { code: 'CRANE-AT-REST', role: 'auxiliary' },
        {
          code: 'RUNNING',
          role: 'energy',
          source: { reader: 'sint', channel: 0 },
          ...(threshold
            ? { analog_threshold: { unit: 'm_min', asserted_above: 100, scale: {} } }
            : {}),
        },
      ],
      process_context: {
        variables: [
          { code: 'JUMBO-METERS', kind: 'analog', source: { reader: 'sint', channel: 1 } },
          { code: 'SPEED', kind: 'analog', source: { reader: 'sint', channel: 0 } },
        ],
      },
    },
  };
}

function signal(code: string, asserted: boolean) {
  return {
    signal_code: code,
    value_at_close: asserted ? 'asserted' : 'deasserted',
    asserted_ms: asserted ? MINUTE : 0,
    invalid_ms: 0,
    changes: 0,
    asserted_running_ms: asserted ? MINUTE : 0,
    deasserts_while_running: 0,
  };
}

/**
 * Las 2 primeras horas del 01-12 minuto a minuto, salvo un hueco de 20 minutos (00:50 a 01:10). P1
 * abierta (0) la primera media hora y cerrada (1) después; presencia de 22,5 s en cada minuto.
 */
function minutePoints(): MinutePoint[] {
  const points: MinutePoint[] = [];
  for (let index = 0; index < 120; index += 1) {
    if (index >= 50 && index < 70) continue;
    points.push({
      minute: new Date(DAY_START + index * MINUTE).toISOString(),
      width_minutes: 1,
      minutes_received: 1,
      node_id: STANDARD,
      running_ms: MINUTE,
      presence_ms: 22_500,
      presence_running_ms: 22_500,
      entries: 1,
      values: { SPEED: 1557, 'JUMBO-METERS': 4597 + index },
      signals: [
        signal('CRANE-AT-REST', true),
        signal('DOOR-P1', index >= 30),
        signal('JUMBO-IN-POSITION', true),
      ],
      conditions: [
        {
          standard_id: STANDARD,
          standard_version: 2,
          true_ms: index >= 30 ? 22_500 : 0,
          entries: 1,
        },
      ],
    });
  }
  return points;
}

export function minuteSeries(zoneId: string, points = minutePoints()): MinuteSeries {
  return {
    zone_id: zoneId,
    single_occupancy: false,
    aggregation_minutes: 1,
    minutes_expected: 120,
    minutes_received: points.length,
    points,
  };
}

/** La exposición de un periodo (A-154, E7): 35 min confirmados, 5 por revisar y 10 controlados. */
export function inZone(overrides: Partial<Totals['in_zone']> = {}): Totals['in_zone'] {
  const confirmed = overrides.confirmed_ms ?? 35 * MINUTE;
  const pending = overrides.pending_ms ?? 5 * MINUTE;
  return {
    status: 'computed',
    in_progress: false,
    confirmed_ms: confirmed,
    pending_ms: pending,
    controlled_ms: 10 * MINUTE,
    counted_ms: confirmed + pending,
    observable_ms: 400 * MINUTE,
    // Entre zonas, «hasta» (R-EXP-10): lo que suma sobre lo observable de la que más tuvo.
    ratio: (confirmed + pending) / (400 * MINUTE),
    zones: 2,
    ...overrides,
  };
}

export function totals(overrides: Partial<Totals> = {}): Totals {
  return {
    minutes_expected: 480,
    minutes_received: 480,
    running_ms: 400 * MINUTE,
    exposure_ms: 90 * MINUTE,
    controlled_exposure_ms: 30 * MINUTE,
    seen_running_ms: 90 * MINUTE,
    in_zone: inZone(),
    signals: [
      {
        signal_code: 'JUMBO-IN-POSITION',
        running_ms: 400 * MINUTE,
        asserted_running_ms: 380 * MINUTE,
        availability: 0.95,
        deasserts_while_running: 2,
      },
      {
        signal_code: 'DOOR-P1',
        running_ms: 400 * MINUTE,
        asserted_running_ms: 392 * MINUTE,
        availability: 0.98,
        deasserts_while_running: 3,
      },
    ],
    conditions: [
      { standard_id: STANDARD, true_ms: 12 * MINUTE, controlled_true_ms: 0, entries: 4 },
    ],
    ...overrides,
  };
}

/** Área Fabricación por turno: dos turnos del 01-12, el segundo parcial (400 de 480). */
export function areaIndicators(groupBy: Indicators['group_by'] = 'shift'): Indicators {
  return {
    level: 'area',
    id: FABRICATION,
    group_by: groupBy,
    first_day: '2026-12-01',
    last_day: '2026-12-01',
    day_basis: 'shift',
    groups: [
      {
        period: '2026-12-01',
        shift_label: groupBy === 'shift' ? '06:00-14:00' : null,
        totals: totals(),
        parts: [
          {
            level: 'zone',
            id: POPE,
            totals: totals({
              exposure_ms: 50 * MINUTE,
              seen_running_ms: 50 * MINUTE,
              in_zone: inZone({
                confirmed_ms: 20 * MINUTE,
                pending_ms: 5 * MINUTE,
                controlled_ms: 4 * MINUTE,
                ratio: 25 / 400,
                zones: 1,
              }),
            }),
          },
          {
            level: 'zone',
            id: FOSO,
            totals: totals({
              exposure_ms: 30 * MINUTE,
              seen_running_ms: 30 * MINUTE,
              in_zone: inZone({
                confirmed_ms: 15 * MINUTE,
                pending_ms: 0,
                controlled_ms: 6 * MINUTE,
                ratio: 15 / 400,
                zones: 1,
              }),
            }),
          },
        ],
      },
      ...(groupBy === 'shift'
        ? [
            {
              period: '2026-12-01',
              shift_label: '14:00-22:00',
              totals: totals({ minutes_received: 400 }),
              parts: [],
            },
          ]
        : []),
    ],
  };
}

/** Como el servidor: la respuesta repite los días pedidos. */
export function echo(data: Indicators, query: URLSearchParams): Indicators {
  return {
    ...data,
    first_day: query.get('from') ?? data.first_day,
    last_day: query.get('to') ?? data.last_day,
  };
}

function useSession() {
  const { principal } = useUiSession();
  return {
    organizationId: principal?.organization.organization_id ?? '',
    concession: principal?.concession_id ?? null,
    permissions: principal?.effective_permissions ?? [],
  };
}

/** El minuto a minuto del 01-12 de una zona, como lo monta el Día de Métricas al abrirlo. */
export function MinuteHost({
  windowMinutes = null,
  descriptions = new Map(),
}: {
  readonly windowMinutes?: number | null;
  readonly descriptions?: ReadonlyMap<string, string>;
}) {
  return (
    <MinuteView
      {...useSession()}
      zoneId={POPE}
      zoneName="Zona Azul Pope"
      day="2026-12-01"
      timeZone={TZ}
      windowMinutes={windowMinutes}
      descriptions={descriptions}
    />
  );
}

/** Los indicadores con la jerarquía de la sesión, como los monta «Mes». */
export function IndicatorsHost({ initialZone = null }: { readonly initialZone?: string | null }) {
  const session = useSession();
  const found = useScreenQuery({
    key: screenKey({
      screen: 'scr13',
      operation: 'GET /hierarchy',
      scope: session.organizationId,
      concession: session.concession,
    }),
    policy: policyFor('GET /hierarchy'),
    read: ({ signal }) => measuredPort.hierarchy.read({}, signal),
  });
  return found.data === undefined ? null : (
    <IndicatorsView
      {...session}
      plants={found.data.plants}
      organizationTarget={found.data.organization.organization_id}
      organizationName={found.data.organization.name}
      initialZone={initialZone}
    />
  );
}

const disposers: (() => void)[] = [];
afterEach(() => {
  cleanup();
  for (const dispose of disposers.splice(0)) dispose();
  installTransport(null);
  server.events.removeAllListeners();
});

export async function fixture(
  permissions: readonly string[] = READ,
  now = Date.parse('2026-12-01T07:00:00.000Z'),
) {
  const clock = new FakeClock(now);
  const connection = createPortConnection(clock);
  const cache = createScreenQueryCache({
    clock,
    gates: { isVisible: () => true, canReadPlatform: () => true, isActive: () => true },
  });
  const me = meResponse({
    idleExpiresAt: clock.now() + 1_800_000,
    absoluteExpiresAt: clock.now() + 28_800_000,
    permissions,
    role: 'plant_manager',
  });
  const session = createSessionStore({
    clock,
    port: { me: { read: () => Promise.resolve(me) }, logout: { write: () => Promise.resolve() } },
    cache,
    clearPreferences: () => undefined,
    currentRoute: () => '/metrics',
    navigate: () => undefined,
    storages: [],
  });
  await session.load();
  installTransport(createTransport({ clock, connection, origin: API }));
  const organizationId = me.organization.organization_id;
  const requests: URL[] = [];
  server.events.on('request:start', ({ request }) => {
    requests.push(new URL(request.url));
  });
  server.use(
    http.get(`${API}/hierarchy`, () => HttpResponse.json(hierarchy(organizationId))),
    http.get(`${API}/zones/:zone_id/catalog`, ({ params }) =>
      HttpResponse.json(catalogVersion(String(params.zone_id))),
    ),
    http.get(`${API}/zones/:zone_id/minutes`, ({ params }) =>
      HttpResponse.json(minuteSeries(String(params.zone_id))),
    ),
    http.get(`${API}/indicators/shifts`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      return HttpResponse.json(
        echo(areaIndicators((query.get('group_by') ?? 'shift') as Indicators['group_by']), query),
      );
    }),
  );
  disposers.push(() => {
    session.dispose();
    cache.dispose();
  });
  function Wrapper({ children }: { readonly children: ReactNode }) {
    return (
      <SessionProvider store={session}>
        <ScreenQueryProvider cache={cache}>
          <MemoryRouter>{children}</MemoryRouter>
        </ScreenQueryProvider>
      </SessionProvider>
    );
  }
  return { Wrapper, clock, organizationId, requests };
}
