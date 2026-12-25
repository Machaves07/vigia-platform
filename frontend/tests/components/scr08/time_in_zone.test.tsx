/**
 * SCR-08, el tiempo en zona del episodio en el resumen del detalle (A-153; BR-LAZ-118): «Entró»,
 * «Última vez vista» y «Tiempo en zona», sin la espera de cierre; la condición como dato aparte y
 * el fin como hora, «Fin del episodio (incluye la espera de cierre)»; con el episodio abierto
 * (`continues_open`), «hasta ahora» y sin fila de fin. Con MSW y el transporte real; datos solo
 * sintéticos. Las aserciones comparan claves del catálogo, atributos y textos completos, nunca
 * subcadenas (VIG-194).
 *
 * Mutaciones con nombre que estas pruebas detectan (ver el PR): `m_total_como_duracion_del_episodio`
 * (la duración hasta el cierre vuelve a presentarse como duración con el tiempo en zona),
 * `m_sin_marca_aproximada`, `m_lectura_no_tolerante` (un campo que falta rompe la pantalla o se
 * rellena), `m_acepta_tipo_ajeno` (un campo con otro tipo cuenta como dato) y
 * `m_cierre_como_ultima_vez` (la última vez vista sale del cierre); de la ronda 2,
 * `m_abierto_con_fin` (con `continues_open`, la fila de fin y «sin la espera»),
 * `m_ultima_vez_sin_marca` (la última vez vista aproximada sin «≈» ni aclaración),
 * `m_condicion_sin_aclaracion` y `m_ignora_continues` (un `continues_open` ajeno cuenta como dato).
 */
import { render, screen, waitFor } from '@testing-library/react';
import { HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';

import { timeInZoneOf } from '@/components/EpisodePhotoPanel/TimeInZone';
import { ContractPart } from '@/pages/scr08/detail/DetailView';
import type { FindingDetail } from '@/ports/scr08Detail';
import { text } from '@/texts';
import { formatDuration } from '@/texts/duration';

import { detail, fixture, validFinding, WAIT } from './detail_support';

type Episode = NonNullable<FindingDetail['episode']>;

/** Episodio sintético: entra, se ve por última vez 42 s después y cierra tras 30 s de espera. */
const ENTERED = '2026-01-01T11:58:10.000Z';
const LAST_SEEN = '2026-01-01T11:58:52.000Z';
const CLOSED = '2026-01-01T11:59:22.000Z';

function episode(changes: Partial<Episode> = {}): Episode {
  return {
    episode_id: '0190a1b2-1530-7000-8000-000000000002',
    segment_record_ids: ['0190a1b2-4444-7000-8000-000000000001'],
    segment_count: 1,
    expected_segment_count: 1,
    missing_segment_indexes: [],
    started_at: ENTERED,
    ended_at: CLOSED,
    total_episode_duration_ms: 72_000,
    total_condition_duration_ms: 12_500,
    continues_open: false,
    entered_at: ENTERED,
    last_seen_at: LAST_SEEN,
    time_in_zone_ms: 42_000,
    time_in_zone_approximate: false,
    ...changes,
  };
}

/** El episodio tal como lo daba el servidor antes de A-153: sin los cuatro campos. */
function before(): Record<string, unknown> {
  const old: Record<string, unknown> = { ...episode() };
  delete old.entered_at;
  delete old.last_seen_at;
  delete old.time_in_zone_ms;
  delete old.time_in_zone_approximate;
  return old;
}

async function opened(episodeBody: unknown, single = false) {
  const env = await fixture();
  const aggregation = single ? { time_aggregated: true, aggregation_window_minutes: 60 } : {};
  env.responses.detail = () =>
    HttpResponse.json({ ...detail(), ...aggregation, episode: episodeBody });
  const view = env.view();
  const summary = await screen.findByRole('region', { name: text('scr08.detail.summary') }, WAIT);
  await waitFor(() => {
    expect(env.cache.client.isFetching()).toBe(0);
  }, WAIT);
  return { view, summary };
}

/** Los pares nombre → valor del resumen, en orden. */
function fields(summary: HTMLElement): [string, HTMLElement][] {
  return [...summary.querySelectorAll('dt')].map((name) => [
    name.textContent,
    name.nextElementSibling as HTMLElement,
  ]);
}

function field(summary: HTMLElement, key: string): HTMLElement {
  const found = fields(summary).find(([name]) => name === text(key));
  if (found === undefined) throw new Error(`Falta «${text(key)}» en el resumen.`);
  return found[1];
}

function names(summary: HTMLElement): string[] {
  return fields(summary).map(([name]) => name);
}

function instantOf(value: HTMLElement): string | null {
  return value.querySelector('time')?.getAttribute('dateTime') ?? null;
}

describe('SCR-08 detalle: tiempo en zona del episodio (A-153)', { timeout: 60_000 }, () => {
  it('entró, última vez vista y tiempo en zona; la condición aparte y el cierre como hora (m_total_como_duracion_del_episodio, m_cierre_como_ultima_vez)', async () => {
    const { summary } = await opened(episode());
    const order = names(summary);
    const expected = [
      'scr08.detail.entered_at',
      'scr08.detail.last_seen_at',
      'scr08.detail.time_in_zone',
      'scr08.detail.condition_duration',
      'scr08.detail.episode_ended_at',
      'scr08.detail.segments',
    ].map((key) => text(key));
    expect(order.filter((name) => expected.includes(name))).toEqual(expected);
    expect(order).not.toContain(text('scr08.detail.episode_duration'));
    expect(instantOf(field(summary, 'scr08.detail.entered_at'))).toBe(ENTERED);
    expect(instantOf(field(summary, 'scr08.detail.last_seen_at'))).toBe(LAST_SEEN);
    expect(instantOf(field(summary, 'scr08.detail.episode_ended_at'))).toBe(CLOSED);
    expect(
      field(summary, 'scr08.detail.last_seen_at').querySelector('[data-part="hint"]'),
    ).toBeNull();
    const shown = field(summary, 'scr08.detail.time_in_zone');
    expect(shown.textContent).toBe(
      `${formatDuration(42_000) ?? ''} · ${text('episode_photo_panel.time_in_zone_hint')}`,
    );
    expect(shown.querySelector('[data-part="approximate_mark"]')).toBeNull();
    // La duración hasta el cierre (72 s) no aparece en ninguna parte del resumen.
    expect([...summary.querySelectorAll('dd')].map((value) => value.textContent)).not.toContain(
      formatDuration(72_000),
    );
  });

  it('la condición lleva la aclaración de dato aparte (m_condicion_sin_aclaracion)', async () => {
    const { summary } = await opened(episode());
    expect(field(summary, 'scr08.detail.condition_duration').textContent).toBe(
      `${formatDuration(12_500) ?? ''} · ${text('episode_photo_panel.condition_duration_secondary_hint')}`,
    );
  });

  it('episodio abierto: «hasta ahora», lo último recibido y sin fila de fin (m_abierto_con_fin)', async () => {
    // El servidor da la última vez vista en el fin y la cifra entera, sin restar espera.
    const { view, summary } = await opened(
      episode({ continues_open: true, last_seen_at: CLOSED, time_in_zone_ms: 72_000 }),
    );
    const order = names(summary);
    expect(order).not.toContain(text('scr08.detail.episode_ended_at'));
    expect(order).not.toContain(text('scr08.detail.episode_duration'));
    const shown = field(summary, 'scr08.detail.time_in_zone');
    expect(shown.textContent).toBe(
      `${formatDuration(72_000) ?? ''} · ${text('episode_photo_panel.time_in_zone_open')}`,
    );
    expect(shown.querySelector('[data-part="time_in_zone"]')?.getAttribute('data-continues')).toBe(
      'true',
    );
    const seen = field(summary, 'scr08.detail.last_seen_at');
    expect(instantOf(seen)).toBe(CLOSED);
    expect(seen.querySelector('[data-part="hint"]')?.getAttribute('data-text-key')).toBe(
      'episode_photo_panel.last_seen_open',
    );
    expect(seen.querySelector('[data-part="approximate_mark"]')).toBeNull();
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('una entrada ilegible dice «Fecha no disponible» y la cifra sigue', async () => {
    const { summary } = await opened(episode({ entered_at: 'no-es-una-fecha' }));
    const entered = field(summary, 'scr08.detail.entered_at');
    expect(entered.querySelector('time')).toBeNull();
    expect(entered.textContent).toBe(text('components_status.timestamp.unavailable'));
    expect(field(summary, 'scr08.detail.time_in_zone').textContent).toBe(
      `${formatDuration(42_000) ?? ''} · ${text('episode_photo_panel.time_in_zone_hint')}`,
    );
  });

  it('aproximado: «≈» oculto al lector de pantalla, la aclaración en palabras y axe sin violaciones (m_sin_marca_aproximada)', async () => {
    const { view, summary } = await opened(episode({ time_in_zone_approximate: true }));
    const shown = field(summary, 'scr08.detail.time_in_zone');
    expect(shown.textContent).toBe(
      `${text('episode_photo_panel.approximate_mark')} ${formatDuration(42_000) ?? ''} · ${text(
        'episode_photo_panel.time_in_zone_approximate',
      )}`,
    );
    expect(
      shown.querySelector('[data-part="time_in_zone"]')?.getAttribute('data-approximate'),
    ).toBe('true');
    expect(shown.querySelector('[data-part="approximate_mark"]')?.getAttribute('aria-hidden')).toBe(
      'true',
    );
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('aproximada, la última vez vista lleva «≈» y su aclaración (m_ultima_vez_sin_marca)', async () => {
    const { summary } = await opened(
      episode({ time_in_zone_approximate: true, last_seen_at: CLOSED, time_in_zone_ms: 72_000 }),
    );
    const seen = field(summary, 'scr08.detail.last_seen_at');
    expect(instantOf(seen)).toBe(CLOSED);
    expect(seen.querySelector('[data-part="approximate_mark"]')?.getAttribute('aria-hidden')).toBe(
      'true',
    );
    expect(seen.querySelector('[data-part="hint"]')?.getAttribute('data-text-key')).toBe(
      'episode_photo_panel.last_seen_approximate',
    );
  });

  it('respuesta anterior a A-153: las duraciones de antes, sin inventar nada (m_lectura_no_tolerante)', async () => {
    const { view, summary } = await opened(before());
    const order = names(summary);
    expect(order).toContain(text('scr08.detail.episode_duration'));
    expect(order).toContain(text('scr08.detail.condition_duration'));
    for (const key of [
      'scr08.detail.entered_at',
      'scr08.detail.last_seen_at',
      'scr08.detail.time_in_zone',
      'scr08.detail.episode_ended_at',
    ])
      expect(order).not.toContain(text(key));
    expect(field(summary, 'scr08.detail.episode_duration').textContent).toBe(
      formatDuration(72_000),
    );
    expect(await axe(view.container)).toHaveNoViolations();
  });

  it('el tramo del contrato ya no dice «Duración total del episodio»', () => {
    const { container } = render(
      <ContractPart
        record={{ record_id: 'registro', ok: true, finding: validFinding() }}
        receivedAt="2026-01-01T12:00:00.000Z"
        timeZone="America/Bogota"
        aggregated={false}
      />,
    );
    const shown = [...container.querySelectorAll('dt')].map((name) => name.textContent);
    expect(shown).toContain(text('scr08.detail.record_duration'));
    expect(shown).not.toContain(text('scr08.detail.episode_duration'));
  });
});

describe('timeInZoneOf: lectura tolerante del episodio (A-153)', () => {
  it('con los cuatro campos, el tiempo en zona; cero es un dato', () => {
    expect(timeInZoneOf(episode())).toEqual({
      enteredAt: ENTERED,
      lastSeenAt: LAST_SEEN,
      ms: 42_000,
      approximate: false,
      continues: false,
    });
    expect(timeInZoneOf(episode({ continues_open: true }))?.continues).toBe(true);
    expect(timeInZoneOf(episode({ time_in_zone_ms: 0 }))?.ms).toBe(0);
  });

  it('sin episodio, o con uno que no es un objeto, nada (m_lectura_no_tolerante)', () => {
    expect(timeInZoneOf(null)).toBeNull();
    expect(timeInZoneOf(undefined)).toBeNull();
    expect(timeInZoneOf('episodio')).toBeNull();
  });

  it.each([
    'entered_at',
    'last_seen_at',
    'time_in_zone_ms',
    'time_in_zone_approximate',
    'continues_open',
  ])('sin %s, nada: no se rellena (m_lectura_no_tolerante)', (name) => {
    const partial = Object.fromEntries(
      Object.entries(episode()).filter(([field]) => field !== name),
    );
    expect(timeInZoneOf(partial)).toBeNull();
  });

  it.each([
    ['entered_at', 1_767_268_690_000],
    ['last_seen_at', null],
    ['time_in_zone_ms', '42000'],
    ['time_in_zone_ms', -1],
    ['time_in_zone_ms', Number.NaN],
    ['time_in_zone_ms', Number.POSITIVE_INFINITY],
    ['time_in_zone_approximate', 'false'],
    ['time_in_zone_approximate', 0],
    ['continues_open', 'true'],
    ['continues_open', null],
  ])('%s = %s no cuenta como dato (m_acepta_tipo_ajeno, m_ignora_continues)', (name, wrong) => {
    expect(timeInZoneOf({ ...episode(), [name]: wrong })).toBeNull();
  });

  it('A-154 E7 · aproximado: el fin del episodio «puede incluir» la espera de cierre (m_fin_aproximado_dice_incluye)', async () => {
    const { summary } = await opened(episode({ time_in_zone_approximate: true }));
    const order = names(summary);
    expect(order).toContain(text('scr08.detail.episode_ended_at_approximate'));
    expect(order).not.toContain(text('scr08.detail.episode_ended_at'));
    expect(instantOf(field(summary, 'scr08.detail.episode_ended_at_approximate'))).toBe(CLOSED);
  });

  it('A-154 E7 · zona unipersonal: ninguna cifra por observación, ni el tiempo en zona ni las duraciones (m_detalle_unipersonal_con_cifra)', async () => {
    const { view, summary } = await opened(
      episode({ time_in_zone_ms: null, time_in_zone_approximate: null }),
      true,
    );
    expect(field(summary, 'scr08.detail.time_in_zone').textContent).toBe(
      text('scr08.detail.time_in_zone_single'),
    );
    const order = names(summary);
    for (const key of [
      'scr08.detail.episode_duration',
      'scr08.detail.condition_duration',
      'scr08.detail.episode_ended_at',
    ])
      expect(order).not.toContain(text(key));
    const shown = [...summary.querySelectorAll('dd')].map((value) => value.textContent);
    for (const ms of [42_000, 72_000, 12_500]) expect(shown).not.toContain(formatDuration(ms));
    expect(await axe(view.container)).toHaveNoViolations();
  });
});
