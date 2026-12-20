/** «Expediente para una auditoría» del coordinador SST (entrega 7, 7C). */
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { integrityOf, periodName, periodOf, shownState } from '@/pages/scr14/exports/periods';
import type { ExportRequest, IntegrityResult, OwnExport, Plant } from '@/ports/scr14Exports';
import type { ZoneStanding } from '@/ports/zoneStanding';
import { text, texts } from '@/texts';

import { server } from '../../msw/server';
import { changeDate } from '../../support/dateFields';
import { standingOf } from '../../support/retired';
import { API, EXPORT, PLANT, WAIT, fixture, plant as wide } from './support';

const NOW = '2026-03-16T15:00:00.000Z';
const BOGOTA = 'America/Bogota';
const OTHER = '0190a1b2-1414-7000-8000-0000000000b2';
const [first, second] = wide.zones;
if (first === undefined || second === undefined) throw new Error('Faltan las zonas');
const small: Plant = { ...wide, zones: [first, second] };

function own(changes: Partial<OwnExport> = {}): OwnExport {
  return {
    export_id: EXPORT,
    plant_id: PLANT,
    zone_ids: [first?.zone_id ?? ''],
    // Del 11 al 12 de marzo: el final es la medianoche que sigue.
    period: { from: '2026-03-11T05:00:00.000Z', to: '2026-03-13T05:00:00.000Z' },
    package_form: 'without_clips',
    export_state: 'ready',
    progress_percent: 100,
    requested_at: '2026-03-12T16:40:00.000Z',
    completed_at: '2026-03-12T16:49:00.000Z',
    expires_at: '2026-04-11T16:40:00.000Z',
    ...changes,
  };
}

const chain = (changes: Partial<IntegrityResult> = {}): IntegrityResult => ({
  chain: { kind: 'ledger', plant_id: PLANT },
  mode: 'incremental',
  result: 'intact',
  from_sequence: 1,
  to_sequence: 9,
  head_sequence: 9,
  broken_sequence: null,
  broken_entry_id: null,
  reason: null,
  verified_at: '2026-03-16T10:35:00.000Z',
  ...changes,
});
const audit: IntegrityResult['chain'] = { kind: 'audit', plant_id: null };

async function dossier({
  items = [own()],
  clips = [],
  results = [chain(), chain({ chain: audit, verified_at: '2026-03-16T10:36:00.000Z' })],
  path = '/exports',
  plants = [small],
  held = Promise.resolve(),
  standings = [],
}: {
  readonly items?: OwnExport[];
  readonly clips?: string[];
  readonly results?: IntegrityResult[] | null;
  readonly path?: string;
  readonly plants?: Plant[];
  /** La lectura de la integridad espera a que se resuelva. */
  readonly held?: Promise<void>;
  /** Las compuertas de cada zona (`GET /zones/standing`). */
  readonly standings?: ZoneStanding[];
} = {}) {
  const asked: ExportRequest[] = [];
  const lists: URL[] = [];
  const mounted = fixture(false, path, {
    now: NOW,
    roles: ['coordinator_sst'],
    plants,
    ready: () => screen.findByRole('form', { name: text('scr14_dossier.new') }, WAIT),
    handlers: [
      http.get(`${API}/zones/standing`, () => HttpResponse.json({ zones: standings })),
      http.get(`${API}/accreditation/exports`, ({ request }) => {
        const url = new URL(request.url);
        lists.push(url);
        const limit = Number(url.searchParams.get('limit'));
        const after = url.searchParams.get('after_export_id');
        const start = items.findIndex((item) => item.export_id === after) + 1;
        const page = items.slice(start, start + limit);
        const last = page.at(-1);
        return HttpResponse.json({
          items: page,
          next_cursor:
            last === undefined || start + limit >= items.length
              ? null
              : { requested_at: last.requested_at, export_id: last.export_id },
          clip_zone_ids: clips,
        });
      }),
      http.get(`${API}/integrity/results`, async () => {
        await held;
        return results === null
          ? HttpResponse.json(
              {
                code: 'internal_error',
                message_es: 'x',
                correlation_id: EXPORT,
                retry_after_seconds: null,
              },
              { status: 500 },
            )
          : HttpResponse.json({ results });
      }),
      http.post(`${API}/accreditation/exports`, async ({ request }) => {
        asked.push((await request.json()) as ExportRequest);
        items.unshift(
          own({
            export_id: OTHER,
            export_state: 'requested',
            progress_percent: 0,
            completed_at: null,
            requested_at: NOW,
          }),
        );
        return HttpResponse.json(
          {
            ...own({ export_id: OTHER, export_state: 'requested' }),
            current_artifact: null,
            attempt_count: 0,
            failure_code: null,
            started_at: null,
            correlation_id: OTHER,
            manifest_summary: null,
          },
          { status: 202 },
        );
      }),
    ],
  });
  const { view, clock, session, again } = await mounted;
  return { view, clock, asked, lists, session, again };
}

const press = (name: string) => {
  fireEvent.click(screen.getByRole('button', { name }));
};
const prepare = () => {
  press(text('scr14_dossier.prepare'));
};
const line = () =>
  waitFor(() => {
    const found = document.querySelector<HTMLElement>('[data-integrity]');
    if (found === null) throw new Error('Falta la línea de integridad');
    return found;
  }, WAIT);

describe('SCR-14 · el expediente del coordinador', { timeout: 60_000 }, () => {
  it('m_pide_identificador: los que ya pidió están, con sus fechas, sin identificador a la vista', async () => {
    const { view } = await dossier();
    const row = await waitFor(() => {
      const found = document.querySelector<HTMLElement>(`[data-export="${EXPORT}"]`);
      if (found === null) throw new Error('Falta el expediente');
      return found;
    }, WAIT);
    expect(row.querySelector('b')?.textContent).toBe('Del 11 al 12 de marzo');
    expect(row.textContent).toContain(first.name);
    expect(row.textContent).toContain('Preparado: 12 de marzo, 11:49');
    expect(view.container.textContent).not.toContain(EXPORT);
    // Ninguna caja donde escribir.
    expect(screen.queryAllByRole('textbox')).toEqual([]);
    await line();
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('pide este mes y todas las zonas con un toque, y la lista enseña la nueva', async () => {
    const { asked } = await dossier();
    prepare();
    await screen.findByText(text('scr14_dossier.asked'), {}, WAIT);
    expect(asked).toEqual([
      {
        plant_id: PLANT,
        zone_ids: [first.zone_id, second.zone_id],
        period: { from: '2026-03-01T05:00:00.000Z', to: NOW },
        package_form: 'without_clips',
      },
    ]);
    await waitFor(() => {
      expect(document.querySelector(`[data-export="${OTHER}"]`)?.getAttribute('data-state')).toBe(
        'working',
      );
    }, WAIT);
  });

  it('«Todas las zonas» son las reales: la retirada solo entra si se pide', async () => {
    const third = wide.zones[2];
    if (third === undefined) throw new Error('Falta la tercera zona');
    const { asked } = await dossier({
      plants: [{ ...wide, zones: [first, second, third] }],
      standings: [
        standingOf(PLANT, first.zone_id, 'in_use'),
        standingOf(PLANT, second.zone_id, 'commissioning'),
        standingOf(PLANT, third.zone_id, 'retired'),
      ],
    });
    const form = screen.getByRole('form', { name: text('scr14_dossier.new') });
    // La de puesta en marcha se ofrece; la retirada, no.
    expect(within(form).getByRole('button', { name: second.name })).toBeDefined();
    expect(within(form).queryByRole('button', { name: new RegExp(third.name) })).toBeNull();
    prepare();
    await screen.findByText(text('scr14_dossier.asked'), {}, WAIT);
    expect(asked.map(({ zone_ids }) => zone_ids)).toEqual([[first.zone_id, second.zone_id]]);
    // Pedida explícitamente, entra y se dice que está retirada.
    fireEvent.click(
      within(form).getByRole('checkbox', {
        name: text('scr14_dossier.with_retired').replace('{count}', '1'),
      }),
    );
    expect(
      within(form).getByRole('button', {
        name: text('scr14_dossier.retired_zone').replace('{name}', third.name),
      }),
    ).toBeDefined();
    prepare();
    await waitFor(() => {
      expect(asked.map(({ zone_ids }) => zone_ids)).toEqual([
        [first.zone_id, second.zone_id],
        [first.zone_id, second.zone_id, third.zone_id],
      ]);
    }, WAIT);
  });

  it('lo que ya se pidió de una zona retirada se sigue nombrando', async () => {
    const third = wide.zones[2];
    if (third === undefined) throw new Error('Falta la tercera zona');
    await dossier({
      items: [own({ zone_ids: [third.zone_id] })],
      plants: [{ ...wide, zones: [first, second, third] }],
      standings: [standingOf(PLANT, third.zone_id, 'retired')],
    });
    const row = await waitFor(() => {
      const found = document.querySelector<HTMLElement>(`[data-export="${EXPORT}"]`);
      if (found === null) throw new Error('Falta el expediente');
      return found;
    }, WAIT);
    expect(row.textContent).toContain(third.name);
  });

  it('con fechas elegidas, el último día entra entero; unas que no valen no se piden', async () => {
    const { asked } = await dossier();
    press(text('scr14_dossier.range.custom'));
    const from = screen.getByLabelText(text('scr14_dossier.date_from'));
    const to = screen.getByLabelText(text('scr14_dossier.date_to'));
    prepare();
    expect(screen.getByRole('alert').textContent).toBe(text('scr14_dossier.bad_dates'));
    changeDate(from, '2026-03-12');
    changeDate(to, '2026-03-11');
    prepare();
    expect(screen.getByRole('alert').textContent).toBe(text('scr14_dossier.bad_dates'));
    changeDate(from, '2026-03-11');
    press(second.name);
    prepare();
    await screen.findByText(text('scr14_dossier.asked'), {}, WAIT);
    expect(asked.map(({ period, zone_ids }) => ({ period, zone_ids }))).toEqual([
      {
        period: { from: '2026-03-11T05:00:00.000Z', to: '2026-03-12T05:00:00.000Z' },
        zone_ids: [second.zone_id],
      },
    ]);
  });

  it('más de veinte zonas no se piden juntas: lo dice antes de enviar', async () => {
    const { asked } = await dossier({ plants: [wide] });
    prepare();
    expect(screen.getByRole('alert').textContent).toBe(text('scr14_dossier.bad_zones'));
    expect(asked).toEqual([]);
  });

  it('m_videos_que_no_hay: solo los ofrece si alguna zona elegida los tiene', async () => {
    const { asked } = await dossier({ clips: [second.zone_id] });
    const box = await screen.findByRole('checkbox', { name: text('scr14_dossier.clips') }, WAIT);
    fireEvent.click(box);
    press(first.name);
    expect(screen.queryByRole('checkbox')).toBeNull();
    // Aunque estuviera marcado: en esa zona no hay ninguno.
    prepare();
    await screen.findByText(text('scr14_dossier.asked'), {}, WAIT);
    press(first.name);
    prepare();
    await waitFor(() => {
      expect(asked.map((body) => body.package_form)).toEqual(['without_clips', 'with_clips']);
    }, WAIT);
  });

  it('sin videos en ninguna zona, no hay opción', async () => {
    await dossier();
    await line();
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(document.body.textContent).not.toMatch(/video|clip/i);
  });

  it('m_sesion_vencida_a_la_mitad: al volver a entrar está lo que se había elegido', async () => {
    const { view, asked, session, again } = await dossier({ clips: [second.zone_id] });
    press(text('scr14_dossier.range.custom'));
    changeDate(screen.getByLabelText(text('scr14_dossier.date_from')), '2026-03-02');
    changeDate(screen.getByLabelText(text('scr14_dossier.date_to')), '2026-03-05');
    press(second.name);
    fireEvent.click(
      await screen.findByRole('checkbox', { name: text('scr14_dossier.clips') }, WAIT),
    );
    // El servidor dice que la sesión ya no vale: el armazón retira la pantalla.
    act(() => {
      session.transportHooks.onSessionEvent('unauthenticated');
    });
    view.unmount();
    await act(async () => {
      await session.load();
    });
    again();
    const form = within(await screen.findByRole('form', { name: text('scr14_dossier.new') }, WAIT));
    const pressed = form
      .getAllByRole('button', { pressed: true })
      .map((button) => button.textContent);
    expect(pressed).toEqual([text('scr14_dossier.range.custom'), second.name]);
    const clips = await form.findByRole('checkbox', { name: text('scr14_dossier.clips') }, WAIT);
    expect((clips as HTMLInputElement).checked).toBe(true);
    expect(asked).toEqual([]);
    prepare();
    await waitFor(() => {
      expect(asked).toEqual([
        {
          plant_id: PLANT,
          zone_ids: [second.zone_id],
          period: { from: '2026-03-02T05:00:00.000Z', to: '2026-03-06T05:00:00.000Z' },
          package_form: 'with_clips',
        },
      ]);
    }, WAIT);
  });

  it('descarga con enlaces de 15 minutos, pedidos al pulsar', async () => {
    const { clock } = await dossier();
    const button = await screen.findByRole(
      'button',
      { name: 'Descargar: Del 11 al 12 de marzo' },
      WAIT,
    );
    expect(screen.queryByRole('link', { name: /Guardar/ })).toBeNull();
    server.use(
      http.get(`${API}/accreditation/exports/:export_id/download`, ({ params }) =>
        HttpResponse.json({
          export_id: params.export_id,
          archive_sha256: 'a'.repeat(64),
          volumes: [
            {
              volume: 1,
              name: 'vol-01.zip',
              size_bytes: 43_000_000,
              sha256: 'a'.repeat(64),
              url: 'https://downloads.example.test/vol-01.zip',
              expires_at: new Date(clock.now() + 900_000).toISOString(),
            },
          ],
        }),
      ),
    );
    fireEvent.click(button);
    const link = await screen.findByRole('link', { name: /Guardar el expediente/ }, WAIT);
    expect(link.textContent).toBe('Guardar el expediente (43 MB)');
    expect(link.getAttribute('href')).toBe('https://downloads.example.test/vol-01.zip');
  });

  it('m_preparando_para_siempre: la fila pasa sola a «Descargar» y lo dice', async () => {
    const items = [
      own({
        export_state: 'in_progress',
        progress_percent: 10,
        completed_at: null,
        requested_at: NOW,
      }),
    ];
    const { clock, lists } = await dossier({ items });
    const row = () => document.querySelector<HTMLElement>(`[data-export="${EXPORT}"]`);
    await waitFor(() => {
      expect(row()?.dataset.state).toBe('working');
    }, WAIT);
    const asked = lists.length;
    // Diez segundos después vuelve a mirar; aún no está.
    await act(async () => {
      clock.advance(10_000);
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(lists.length).toBe(asked + 1);
    }, WAIT);
    items[0] = own();
    await act(async () => {
      clock.advance(10_000);
      await Promise.resolve();
    });
    await waitFor(() => {
      expect(row()?.dataset.state).toBe('ready');
    }, WAIT);
    expect(document.querySelector('[data-part="just_ready"]')?.textContent).toBe(
      'Ya puedes descargar: Del 11 al 12 de marzo.',
    );
  });

  it('m_fallo_callado: si no puede comprobarlo, lo dice en la fila', async () => {
    const items = [
      own({
        export_state: 'in_progress',
        progress_percent: 10,
        completed_at: null,
        requested_at: NOW,
      }),
    ];
    const { clock } = await dossier({ items });
    await waitFor(() => {
      expect(document.querySelector(`[data-export="${EXPORT}"]`)).not.toBeNull();
    }, WAIT);
    server.use(
      http.get(`${API}/accreditation/exports`, () => HttpResponse.json({}, { status: 500 })),
    );
    await act(async () => {
      clock.advance(10_000);
      await Promise.resolve();
    });
    // Los reintentos de la lectura, con su espera.
    for (let n = 0; n < 4; n += 1)
      await act(async () => {
        clock.advance(10_000);
        await Promise.resolve();
      });
    await waitFor(() => {
      expect(
        document.querySelector(`[data-export="${EXPORT}"] [data-part="unchecked"]`)?.textContent,
      ).toBe(text('scr14_dossier.unchecked'));
    }, WAIT);
  });

  it('el aviso abre el suyo, aunque esté en otra página', async () => {
    const many = Array.from({ length: 30 }, (_, n) =>
      own({ export_id: `0190a1b2-1414-7000-8000-${String(n + 100).padStart(12, '0')}` }),
    );
    const wanted = many[25]?.export_id ?? '';
    const { lists } = await dossier({ items: many, path: `/exports?export_id=${wanted}` });
    await waitFor(() => {
      expect(document.activeElement?.getAttribute('data-export')).toBe(wanted);
    }, WAIT);
    expect(lists).toHaveLength(2);
  });

  it('«Ver más» sigue donde iba, sin repetir', async () => {
    const many = Array.from({ length: 30 }, (_, n) =>
      own({ export_id: `0190a1b2-1414-7000-8000-${String(n + 100).padStart(12, '0')}` }),
    );
    await dossier({ items: many });
    fireEvent.click(await screen.findByRole('button', { name: text('scr14_dossier.more') }, WAIT));
    await waitFor(() => {
      expect(document.querySelectorAll('[data-export]')).toHaveLength(30);
    }, WAIT);
    expect(screen.queryByRole('button', { name: text('scr14_dossier.more') })).toBeNull();
  });

  it('m_integridad_callada: intacto con la hora de la comprobación más vieja', async () => {
    await dossier();
    const found = await line();
    expect(found.dataset.integrity).toBe('intact');
    expect(found.textContent).toBe('Ningún registro fue alterado. Comprobado hoy, 05:35.');
  });

  it.each([
    ['rota', [chain(), chain({ chain: audit, result: 'broken' })], 'broken'],
    ['vieja', [chain({ verified_at: '2026-03-14T10:35:00.000Z' }), chain({ chain: audit })], 'old'],
    ['sin la de auditoría', [chain()], 'unknown'],
    ['sin la de la planta', [chain({ chain: audit })], 'unknown'],
    ['sin ninguna', [], 'unknown'],
    ['sin respuesta', null, 'unknown'],
  ] as const)(
    'm_bien_de_mas: %s, la línea lo dice y nunca enseña un «bien»',
    async (_, results, kind) => {
      await dossier({ results: results === null ? null : [...results] });
      const found = await line();
      expect(found.dataset.integrity).toBe(kind);
      expect(found.textContent).toContain(text(`scr14_dossier.integrity.${kind}`));
      expect(found.textContent).not.toContain(text('scr14_dossier.integrity.intact'));
      expect(found.getAttribute('role')).toBe(kind === 'broken' ? 'alert' : 'status');
    },
  );

  it('m_linea_que_empuja: la línea de integridad ocupa lo mismo antes y después de saberse', async () => {
    let arrive: () => void = () => undefined;
    const held = new Promise<void>((done) => {
      arrive = done;
    });
    const { view } = await dossier({ held });
    const place = () => view.container.querySelector<HTMLElement>('[data-part="integrity"]');
    const waiting = { box: place()?.className, reserve: place()?.dataset.reserve ?? '' };
    expect(place()?.textContent).toBe(text('scr14_dossier.integrity.checking'));
    act(() => {
      arrive();
    });
    const found = await line();
    expect({ box: found.className, reserve: found.dataset.reserve }).toEqual(waiting);
    // Cabe lo que diga, menos una cadena rota: esa sí puede empujar.
    expect(waiting.reserve.length).toBeGreaterThanOrEqual(found.textContent.length);
    for (const kind of ['old', 'unknown'])
      expect(waiting.reserve.length).toBeGreaterThanOrEqual(
        text(`scr14_dossier.integrity.${kind}`).length,
      );
    // El sitio lo guarda la hoja de estilo, sin repetir la frase para quien la oye.
    const here = dirname(fileURLToPath(import.meta.url));
    const sheet = resolve(here, '../../../src/pages/scr14/exports/dossier.module.css');
    const css = readFileSync(sheet, 'utf8');
    expect(css).toMatch(
      /\.integrity::after \{\s*visibility: hidden;\s*content: attr\(data-reserve\);/,
    );
  });

  it('lo técnico está plegado, y los textos no dicen los nombres técnicos', async () => {
    await dossier();
    const details = document.querySelector('details');
    expect(details?.open).toBe(false);
    expect(
      within(details ?? document.body).getByText(text('scr14_dossier.technical_open')),
    ).toBeTruthy();
    for (const [key, caption] of Object.entries(texts))
      if (key.startsWith('scr14_dossier.'))
        expect(caption, key).not.toMatch(/hash|manifiesto|exportación|UUID|hallazgo|segur[ao]\b/i);
  });
});

describe('las fechas del expediente', () => {
  const now = Date.parse(NOW);
  it.each([
    ['month', '2026-03-16T15:00:00Z', '2026-03-01T05:00:00.000Z'],
    ['quarter', '2026-03-16T15:00:00Z', '2025-12-16T05:00:00.000Z'],
    // Tres meses antes del 31 de mayo no hay 31: el último de febrero.
    ['quarter', '2026-05-31T15:00:00Z', '2026-02-28T05:00:00.000Z'],
    // A las 03:00 UTC del 1 todavía es el último día del mes anterior en la planta.
    ['month', '2026-04-01T03:00:00Z', '2026-03-01T05:00:00.000Z'],
  ] as const)('%s en %s empieza en %s y llega hasta ahora', (range, at, from) => {
    expect(periodOf(range, { from: '', to: '' }, Date.parse(at), BOGOTA)).toEqual({
      from,
      to: new Date(at).toISOString(),
    });
  });

  it('m_futuro: hoy entra hasta ahora, y mañana no se puede pedir', () => {
    expect(periodOf('custom', { from: '2026-03-16', to: '2026-03-16' }, now, BOGOTA)).toEqual({
      from: '2026-03-16T05:00:00.000Z',
      to: NOW,
    });
    expect(periodOf('custom', { from: '2026-03-16', to: '2026-03-17' }, now, BOGOTA)).toBeNull();
  });

  it.each([
    ['2026-03-11T05:00:00Z', '2026-03-12T05:00:00Z', 'El 11 de marzo'],
    ['2026-02-15T05:00:00Z', '2026-03-02T05:00:00Z', 'Del 15 de febrero al 1 de marzo'],
    [
      '2025-11-15T05:00:00Z',
      '2025-12-02T05:00:00Z',
      'Del 15 de noviembre al 1 de diciembre de 2025',
    ],
    ['2025-12-16T05:00:00Z', NOW, 'Del 16 de diciembre de 2025 al 16 de marzo'],
  ])('de %s a %s: «%s»', (from, to, name) => {
    expect(periodName({ from, to }, BOGOTA, '2026-03-16')).toBe(name);
  });

  it('m_promesa_vieja: una que lleva más de un día no se sigue prometiendo', () => {
    const item = own({ export_state: 'in_progress', requested_at: '2026-03-15T15:00:00.000Z' });
    expect(shownState(item, now)).toBe('working');
    expect(shownState(item, now + 1)).toBe('late');
    expect(shownState(own({ export_state: 'expired' }), now)).toBe('expired');
  });

  it('la comprobación vale 36 horas, y manda la más vieja', () => {
    const at = Date.parse('2026-03-16T10:35:00.000Z') + 36 * 3_600_000;
    const results = [chain(), chain({ chain: audit, verified_at: '2026-03-16T22:00:00.000Z' })];
    expect(integrityOf(results, [small], at).kind).toBe('intact');
    expect(integrityOf(results, [small], at + 1)).toEqual({
      kind: 'old',
      at: '2026-03-16T10:35:00.000Z',
    });
    expect(
      integrityOf([chain({ verified_at: null }), chain({ chain: audit })], [small], at).kind,
    ).toBe('unknown');
  });
});
