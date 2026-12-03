/**
 * SCR-04 · Condiciones sobre señales concretas (TASK-628, v1.7.0):
 *
 * - condición 4: ``coexistence`` con «P1 no afirmada» y «jumbo no afirmado»; la tercera fila no se
 *   ofrece y repetir la señal da error en vivo. El selector solo ofrece señales de resguardo
 *   (mutación ``m_selector_con_auxiliares``: ofrecer las que no son ``guard`` la rompe);
 * - condición 3: ``guard_bypass`` en la forma nueva («P1 afirmada», sin energía);
 * - lectura: la vista y la comparación muestran las condiciones con los nombres de las señales.
 *
 * Comprobaciones por clave de texto y ``data-part``; datos sintéticos.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import { validateDeclaredStandard } from '@/contracts';
import { CatalogView } from '@/pages/scr04/catalog/CatalogView';
import { ComparisonView } from '@/pages/scr04/catalog/ComparisonView';
import { predicateLine } from '@/pages/scr04/catalog/conditions';
import { StandardForm } from '@/pages/scr04/catalog/StandardForm';
import type { Catalog } from '@/ports/scr04Catalog';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { server } from '../../msw/server';
import { fill, fixture, next, ORG, payload, PLANT, version, ZONE } from './catalogSupport';

const RUN = '0190a1b2-5555-7000-8000-000000000301';
const P1 = '0190a1b2-5555-7000-8000-000000000302';
const JUMBO = '0190a1b2-5555-7000-8000-000000000303';
const AUX = '0190a1b2-5555-7000-8000-000000000304';

function signal(signal_id: string, code: string, role: string, channel: number) {
  return {
    signal_id,
    code,
    role,
    asserted_level: 'high' as const,
    source: { reader: 'waveshare', channel },
    description_es: `Señal sintética ${code}`,
  };
}
const SIGNALS = [
  signal(RUN, 'MARCHA', 'energy', 0),
  signal(P1, 'P1-CERRADA', 'guard', 1),
  signal(JUMBO, 'JUMBO-POS', 'guard', 2),
  signal(AUX, 'LUZ', 'auxiliary', 3),
] as const;

async function declaring(family: 'coexistence' | 'guard_bypass') {
  const { Wrapper } = await fixture();
  server.use(
    http.get(`http://localhost/plants/${PLANT}/admissions`, () =>
      HttpResponse.json({
        admissions: [
          { family: 'coexistence', result: 'admitted' },
          { family: 'guard_bypass', result: 'admitted' },
        ],
        next_after: null,
      }),
    ),
  );
  const view = render(<StandardForm zoneId={ZONE} plantId={PLANT} signals={SIGNALS} />, {
    wrapper: Wrapper,
  });
  await screen.findByRole('option', { name: label('predicate_family', family) });
  fill('scr04.catalog.family', family);
  fill('scr04.catalog.title_es', 'Estándar sintético de condiciones');
  fill('scr04.catalog.declared_text', 'Presencia en la zona con condiciones de señal.');
  await next();
  return view;
}

function rows(): HTMLElement[] {
  return Array.from(document.querySelectorAll<HTMLElement>('[data-part="guard_condition"]'));
}
function row(index: number): HTMLElement {
  const found = rows()[index];
  if (found === undefined) throw new Error(`sin condición ${String(index)}`);
  return found;
}
function choose(scope: HTMLElement, key: string, value: string) {
  fireEvent.change(within(scope).getByRole('combobox', { name: text(`scr04.catalog.${key}`) }), {
    target: { value },
  });
}
function addButton(): HTMLElement | null {
  return screen.queryByRole('button', { name: text('scr04.catalog.condition_add') });
}
function clickAdd(): void {
  fireEvent.click(screen.getByRole('button', { name: text('scr04.catalog.condition_add') }));
}
function issueKeys(): string[] {
  return Array.from(document.querySelectorAll('[data-part="condition_issue"]')).map(
    (node) => node.getAttribute('data-text-key') ?? '',
  );
}
async function sendAndCapture(): Promise<Record<string, unknown>> {
  const sent: Record<string, unknown>[] = [];
  server.use(
    http.post(`http://localhost/zones/${ZONE}/standards`, async ({ request }) => {
      sent.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json(version(2), { status: 201 });
    }),
  );
  await next();
  fill('scr04.catalog.reason', 'Motivo sintético suficiente');
  await next();
  fireEvent.click(screen.getByRole('button', { name: text('components_structure.wizard.submit') }));
  await waitFor(() => {
    expect(sent).toHaveLength(1);
  });
  const body = sent[0];
  if (body === undefined) throw new Error('sin envío');
  return body;
}
function contractAccepts(body: Record<string, unknown>): boolean {
  return validateDeclaredStandard({
    ...payload().standards[0],
    family: body.family,
    title_es: body.title_es,
    declared_text: body.declared_text,
    predicate: body.predicate,
  });
}

describe('SCR-04 condiciones sobre señales concretas', { timeout: 60_000 }, () => {
  it('condición 4: coexistencia con P1 y el jumbo no afirmados; sin tercera fila ni repeticiones', async () => {
    const view = await declaring('coexistence');
    fireEvent.click(screen.getByRole('button', { name: text('scr04.catalog.use_template') }));
    clickAdd();
    // Solo las señales de resguardo de la zona (``m_selector_con_auxiliares``).
    const offered = within(row(0))
      .getAllByRole<HTMLOptionElement>('option')
      .map((option) => option.value)
      .filter((value) => [RUN, P1, JUMBO, AUX].includes(value));
    expect(offered).toEqual([P1, JUMBO]);
    choose(row(0), 'condition_signal', P1);
    choose(row(0), 'condition_value', 'deasserted');
    clickAdd();
    choose(row(1), 'condition_signal', P1);
    expect(issueKeys()).toEqual([
      'scr04.catalog.condition_repeated',
      'scr04.catalog.condition_repeated',
    ]);
    expect(
      screen
        .getByRole('button', { name: text('components_structure.wizard.next') })
        .hasAttribute('disabled'),
    ).toBe(true);
    choose(row(1), 'condition_signal', JUMBO);
    choose(row(1), 'condition_value', 'deasserted');
    expect(issueKeys()).toEqual([]);
    expect(rows()).toHaveLength(2);
    expect(addButton()).toBeNull();
    expect(
      (await axe(view.container)).violations.filter(
        (item) => item.impact === 'serious' || item.impact === 'critical',
      ),
    ).toEqual([]);

    const body = await sendAndCapture();
    expect(body.predicate).toEqual({
      all_of: [{ presence: true }, { signal_role: 'energy', value: 'asserted' }],
      min_duration_ms: 0,
      guard_conditions: [
        { signal_id: P1, value: 'deasserted' },
        { signal_id: JUMBO, value: 'deasserted' },
      ],
    });
    expect(contractAccepts(body)).toBe(true);
  });

  it('condición 3: la forma nueva de guard_bypass con P1 afirmada y sin energía', async () => {
    await declaring('guard_bypass');
    fireEvent.click(screen.getByRole('checkbox', { name: text('scr04.catalog.signal_bypass') }));
    expect(rows()).toHaveLength(1);
    // En la forma nueva el valor es siempre «afirmada»: no hay selector de valor.
    expect(
      within(row(0)).queryByRole('combobox', { name: text('scr04.catalog.condition_value') }),
    ).toBeNull();
    expect(issueKeys()).toEqual(['scr04.catalog.condition_choose_signal']);
    choose(row(0), 'condition_signal', P1);
    expect(issueKeys()).toEqual([]);

    const body = await sendAndCapture();
    expect(body.family).toBe('guard_bypass');
    expect(body.predicate).toEqual({
      all_of: [{ presence: true }],
      min_duration_ms: 0,
      guard_conditions: [{ signal_id: P1, value: 'asserted' }],
    });
    expect(contractAccepts(body)).toBe(true);
  });

  it('la vista y la comparación muestran las condiciones con los nombres y sus estados', () => {
    const before = payload(1);
    const after = payload(2);
    const standard = after.standards[0];
    if (standard === undefined) throw new Error('sin estándar');
    const withSignals = (catalog: Catalog, predicate: unknown): Catalog => ({
      ...catalog,
      signals: [...SIGNALS] as unknown as Catalog['signals'],
      standards: [
        {
          ...standard,
          family: 'coexistence',
          predicate: predicate as Catalog['standards'][number]['predicate'],
        },
      ],
    });
    const plain = {
      all_of: [{ presence: true }, { signal_role: 'energy', value: 'asserted' }],
      min_duration_ms: 0,
    };
    const conditioned = {
      ...plain,
      guard_conditions: [
        { signal_id: JUMBO, value: 'deasserted' },
        { signal_id: P1, value: 'deasserted' },
      ],
    };
    const expected = [
      [
        `${label('signal_role', 'energy')}: ${label('signal_value', 'asserted')}`,
        text('scr04.catalog.presence'),
      ].sort(),
      [
        `JUMBO-POS ${text('scr04.catalog.condition_deasserted')}`,
        `P1-CERRADA ${text('scr04.catalog.condition_deasserted')}`,
      ],
    ]
      .flat()
      .join(' · ');
    expect(predicateLine(conditioned, SIGNALS)).toBe(expected);

    const view = render(
      <CatalogView
        catalog={withSignals(after, conditioned)}
        version={{ single_occupancy: false, aggregation_window_minutes: 60 }}
        timeZone="America/Bogota"
        organizationId={ORG}
      />,
    );
    expect(view.container.querySelector('[data-part="predicate_line"]')?.textContent).toBe(
      expected,
    );
    view.unmount();

    render(
      <ComparisonView
        before={{
          catalog: withSignals(before, plain),
          single_occupancy: false,
          aggregation_window_minutes: 60,
        }}
        after={{
          catalog: withSignals(after, conditioned),
          single_occupancy: false,
          aggregation_window_minutes: 60,
        }}
        organizationId={ORG}
      />,
    );
    const cells = screen.getAllByRole('cell').map((cell) => cell.textContent);
    expect(cells).toContain(expected);
    expect(cells).toContain(predicateLine(plain, SIGNALS));
  });
});
