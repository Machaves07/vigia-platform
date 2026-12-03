/**
 * SCR-04 · Señales (TASK-628, v1.7.0): el umbral analógico de la marcha (escala 0-2 000 m/min y
 * «mayor que 100») y el antirrebote del jumbo (3 s → ``hold_ms = 3000``), con las reglas (9) y
 * (10) en vivo: escala plana, umbral fuera de la escala y umbral en una señal sin dato. Con un
 * problema nada se envía. Comprobaciones por clave de texto y ``data-part``; datos sintéticos.
 */
import { fireEvent, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { http, HttpResponse } from 'msw';
import { axe } from 'vitest-axe';
import Page from '@/pages/scr04/parameters';
import { signalDrafts, signalIssues, signalsBody } from '@/pages/scr04/parameters/SignalFields';
import { bodyIssues, PARAMETER_OPERATIONS, type Catalog } from '@/ports/scr04Parameters';
import { text } from '@/texts';
import { server } from '../../msw/server';
import { catalog, REASON, renderPage, WAIT, ZONE } from './support';

const RUN = '0190a1b2-4444-7000-8000-000000000201';
const P1 = '0190a1b2-4444-7000-8000-000000000202';
const JUMBO = '0190a1b2-4444-7000-8000-000000000203';
const DOOR = '0190a1b2-4444-7000-8000-000000000204';

function signal(signal_id: string, code: string, role: string, channel: number) {
  return {
    signal_id,
    code,
    role,
    asserted_level: 'high',
    source: { reader: 'waveshare', channel },
    description_es: `Señal sintética ${code}`,
  };
}

function withSignals(version = 1): Catalog {
  const base = catalog(version);
  return {
    ...base,
    catalog: {
      ...base.catalog,
      signals: [
        signal(RUN, 'MARCHA', 'energy', 0),
        signal(P1, 'P1-CERRADA', 'guard', 1),
        signal(JUMBO, 'JUMBO-POS', 'guard', 2),
        { ...signal(DOOR, 'P2-CERRADA', 'guard', 3), no_data: true },
      ],
    },
  };
}

async function ready() {
  const view = await renderPage(<Page />, undefined, withSignals());
  await screen.findByRole('form', { name: text('scr04.parameters.title') }, WAIT);
  fireEvent.change(screen.getByRole('combobox', { name: text('scr04.parameters.parameter') }), {
    target: { value: 'signals' },
  });
  return view;
}

function signals(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-part="signal"]'));
}
function at(index: number): HTMLElement {
  const found = signals()[index];
  if (found === undefined) throw new Error(`sin señal ${String(index)}`);
  return found;
}
function check(scope: HTMLElement, key: string) {
  fireEvent.click(within(scope).getByRole('checkbox', { name: text(`scr04.parameters.${key}`) }));
}
function number(scope: HTMLElement, key: string, value: string) {
  fireEvent.change(
    within(scope).getByRole('spinbutton', { name: text(`scr04.parameters.${key}`) }),
    {
      target: { value },
    },
  );
}
function issueKeys(scope: ParentNode = document): string[] {
  return Array.from(scope.querySelectorAll('[data-part="signal_issue"]')).map(
    (node) => node.getAttribute('data-text-key') ?? '',
  );
}
function reason() {
  fireEvent.change(
    screen.getByRole('textbox', {
      name: `${text('scr04.parameters.reason')} (${text('components_forms.reason.required')})`,
    }),
    { target: { value: REASON } },
  );
}
function submit() {
  fireEvent.submit(screen.getByRole('form', { name: text('scr04.parameters.title') }));
}

describe('SCR-04 umbral analógico y antirrebote', { timeout: 60_000 }, () => {
  it('pone a la marcha la escala 0-2 000 y «mayor que 100», 3 s al jumbo, guarda y ve el acuse', async () => {
    const view = await ready();
    const calls: unknown[] = [];
    server.use(
      http.put('http://localhost/zones/:zone/signals', async ({ request, params }) => {
        expect(params.zone).toBe(ZONE);
        calls.push(await request.json());
        return HttpResponse.json({ ...withSignals(2), changed_fields: ['signals'] });
      }),
    );
    const run = at(0);
    check(run, 'signal_threshold');
    const level = within(run).getByRole<HTMLSelectElement>('combobox', {
      name: text('scr04.parameters.asserted_level'),
    });
    expect(level.disabled).toBe(true);
    expect(level.value).toBe('high');
    number(run, 'process_at_20_ma', '2000');
    number(run, 'signal_asserted_above', '100');
    expect(issueKeys()).toEqual([]);
    number(at(2), 'signal_hold_seconds', '3');

    reason();
    submit();
    await screen.findByText(`${text('scr04.parameters.version')} 2`, {}, WAIT);
    expect(calls).toHaveLength(1);
    const sent = calls[0] as { signals: Record<string, unknown>[] };
    expect(sent.signals[0]).toEqual({
      ...signal(RUN, 'MARCHA', 'energy', 0),
      analog_threshold: {
        scale: { at_4_ma: 0, at_20_ma: 2000 },
        unit: 'm_per_min',
        asserted_above: 100,
      },
    });
    expect(sent.signals[2]?.hold_ms).toBe(3000);
    // La señal sin dato se conserva tal cual; las demás no ganan campos.
    expect(sent.signals[3]).toEqual({ ...signal(DOOR, 'P2-CERRADA', 'guard', 3), no_data: true });
    expect(sent.signals[1]).toEqual(signal(P1, 'P1-CERRADA', 'guard', 1));
    expect(bodyIssues(PARAMETER_OPERATIONS.signals, sent)).toEqual([]);
    const note = document.querySelector('[data-part="regression_note"]');
    expect(note?.getAttribute('data-text-key')).toBe('scr04.parameters.regression_note');
    expect(
      (await axe(view.container)).violations.filter(
        (item) => item.impact === 'serious' || item.impact === 'critical',
      ),
    ).toEqual([]);
  });

  it.each([
    ['escala plana', '0', '100', 'scr04.parameters.signal_scale_flat'],
    ['umbral 2 500', '2000', '2500', 'scr04.parameters.signal_threshold_outside'],
  ])('%s: error en vivo y nada se envía', async (_name, at20, above, expected) => {
    await ready();
    let writes = 0;
    server.use(
      http.put('http://localhost/zones/:zone/signals', () => {
        writes += 1;
        return HttpResponse.json(withSignals(2));
      }),
    );
    const run = at(0);
    check(run, 'signal_threshold');
    number(run, 'process_at_20_ma', at20);
    number(run, 'signal_asserted_above', above);
    expect(issueKeys(run)).toContain(expected);
    reason();
    submit();
    const alert = await screen.findByRole('alert', {}, WAIT);
    expect(alert.textContent).toBe(text('scr04.parameters.signal_fix_fields'));
    expect(writes).toBe(0);
  });

  it('umbral o antirrebote en una señal sin dato: error en vivo (regla 10)', async () => {
    await ready();
    const door = at(3);
    check(door, 'signal_threshold');
    expect(issueKeys(door)).toEqual(['scr04.parameters.signal_threshold_no_data']);
    check(door, 'signal_threshold');
    number(door, 'signal_hold_seconds', '1');
    expect(issueKeys(door)).toEqual(['scr04.parameters.signal_hold_no_data']);
  });

  it('las reglas puras: antirrebote con décimas, en ms y dentro de 0 a 60 s', () => {
    const drafts = signalDrafts(withSignals());
    const jumbo = (hold: string) =>
      drafts.map((draft, index) => (index === 2 ? { ...draft, hold_seconds: hold } : draft));
    expect(signalsBody(jumbo('2.5'))[2]?.hold_ms).toBe(2500);
    expect(signalIssues(jumbo('60')).size).toBe(0);
    for (const bad of ['60.1', '-1', '0.05', 'tres'])
      expect([...signalIssues(jumbo(bad)).values()]).toEqual([
        'scr04.parameters.signal_hold_range',
      ]);
    // Lo publicado vuelve al borrador sin perder nada.
    const published = withSignals();
    const signals = published.catalog.signals as Record<string, unknown>[];
    signals[0] = {
      ...signals[0],
      analog_threshold: {
        scale: { at_4_ma: 0, at_20_ma: 2000 },
        unit: 'm_per_min',
        asserted_above: 100,
      },
      hold_ms: 1500,
    };
    expect(signalsBody(signalDrafts(published))).toEqual(signals);
  });
});
