/**
 * El saludo de AngeLIA en el inicio: cuenta lo pendiente que la sesión puede resolver, propone por
 * dónde empezar según la urgencia y, sin pendientes, no dice que la zona esté bien. Datos
 * sintéticos.
 */
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import { Greeting, pendingWork } from '@/pages/scr08/home/Greeting';
import { homeSummary, type HomeSummary } from '@/pages/scr08/home/summary';
import { NEXT_STEP } from '@/pages/shared/nextStep';
import type { Finding } from '@/ports/scr08Findings';
import { text } from '@/texts';
import { finding, gate, INSTANT, page, zone } from './support';

const DAY = 86_400_000;
const NOW = Date.parse(INSTANT);
const COORDINATOR = new Set([
  'findings.read',
  'findings.classify',
  'review_queue.resolve',
  'actions.manage',
  'findings.close_and_sign',
  'closure_attachments.read',
]);

function at(days: number): string {
  return new Date(NOW + days * DAY).toISOString();
}

function item(
  index: number,
  lifecycle_state: Finding['lifecycle_state'],
  extra: Partial<Finding> = {},
): Finding {
  return { ...finding(index), lifecycle_state, ...extra };
}

/** La zona de los hallazgos sintéticos, productiva o no. */
function gates(resulting_mode: ReturnType<typeof gate>['resulting_mode'] = 'productive') {
  return [{ zone_id: zone().zone_id, regression: 'current', gate: { ...gate(), resulting_mode } }];
}

function summaryOf(items: readonly Finding[]): HomeSummary {
  return homeSummary(page([...items]), gates(), NOW);
}

const ALL = [
  item(1, 'overdue', { overdue_days: 2, due_at: at(-2) }),
  item(2, 'overdue', { overdue_days: 9, due_at: at(-9) }),
  item(3, 'received', { occurred_at: at(-1) }),
  item(4, 'received', { occurred_at: at(-6) }),
  item(5, 'received', { occurred_at: at(-3) }),
  item(6, 'in_review'),
  item(7, 'action_assigned', { due_at: at(5) }),
  item(8, 'action_assigned', { due_at: at(2) }),
];

function show(
  summary: HomeSummary,
  {
    permissions = COORDINATOR,
    complete = true,
  }: { permissions?: ReadonlySet<string>; complete?: boolean } = {},
) {
  return render(
    <MemoryRouter>
      <Greeting summary={summary} complete={complete} permissions={permissions} />
    </MemoryRouter>,
  );
}

function sentence(container: HTMLElement): string | undefined {
  return container.querySelectorAll('[data-part="greeting"] p')[1]?.textContent;
}

describe('pendientes por urgencia', () => {
  const id = (index: number) => finding(index).finding_state_id;

  it('cada grupo cuenta lo suyo y empieza por su caso más urgente', () => {
    expect(pendingWork(summaryOf(ALL), COORDINATOR)).toEqual([
      { id: 'overdue', count: 2, to: `/findings/${id(2)}/loop` },
      { id: 'received', count: 3, to: `/findings/${id(4)}` },
      { id: 'in_review', count: 1, to: '/review-queue' },
      { id: 'due_week', count: 2, to: `/findings/${id(8)}/loop` },
    ]);
  });

  /** No urgen: el lazo cerrado y el incerrable (su fecha de revisión no llega en la bandeja). */
  const NOT_URGENT = ['closed', 'unclosable'];

  it.each(
    Object.entries(NEXT_STEP)
      .filter(([state, step]) => step.primary !== null && !NOT_URGENT.includes(state))
      .map(([state]) => state),
  )('%s tiene paso principal: el saludo lo cuenta y tiene sus textos', (state) => {
    const summary = summaryOf([
      item(1, state as Finding['lifecycle_state'], {
        due_at: state === 'overdue' ? at(-1) : at(2),
      }),
    ]);
    const work = pendingWork(summary, COORDINATOR);
    expect(work.map((group) => group.count)).toEqual([1]);
    const { container } = show(summary);
    expect(screen.getByRole('link').getAttribute('href')).toBe(work[0]?.to);
    expect(sentence(container)).toMatch(/^Hay 1 \S.+\. Te propongo /u);
  });

  it('una acción con plazo posterior a esta semana no urge, pero tampoco se niega que exista', () => {
    const { container } = show(summaryOf([item(1, 'action_assigned', { due_at: at(20) })]));
    expect(container.querySelector('p')?.textContent).toBe(text('scr08.home.greeting.title_none'));
  });

  it('solo cuenta lo que la sesión puede resolver', () => {
    const classifier = new Set(['findings.read', 'findings.classify']);
    expect(pendingWork(summaryOf(ALL), classifier).map((group) => group.id)).toEqual(['received']);
  });
});

describe('saludo', () => {
  it('dice lo pendiente en una frase y un solo botón lleva al caso más urgente', async () => {
    const { container } = show(summaryOf(ALL.slice(2, 5)));
    expect(sentence(container)).toBe(
      `${text('scr08.home.greeting.there_is')} 3 ${text('scr08.home.greeting.received_other')}. ` +
        text('scr08.home.greeting.start_received_other'),
    );
    const links = screen.getAllByRole('link');
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      `/findings/${finding(4).finding_state_id}`,
    ]);
    expect(container.querySelector('img')?.getAttribute('data-gesture')).toBe('accompanies');
    expect(await axe(container)).toHaveNoViolations();
  });

  it('en singular, y enlaza los grupos con «y»', () => {
    const { container } = show(summaryOf([item(1, 'received'), item(2, 'in_review')]));
    expect(sentence(container)).toBe(
      'Hay 1 hallazgo sin clasificar y 1 detección por revisar. ' +
        'Te propongo empezar por el que está sin clasificar.',
    );
  });

  it('con lectura parcial dice «al menos» y no afirma cuál es el más antiguo de todos', () => {
    const { container } = show(summaryOf([item(1, 'received')]), { complete: false });
    expect(sentence(container)).toBe(
      'Hay al menos 1 hallazgo sin clasificar. ' +
        'Te propongo empezar por lo más urgente de lo que leí.',
    );
  });

  it('con lectura parcial y sin pendientes, dice que falta una parte: nunca que no los haya', () => {
    const { container } = show(summaryOf([]), { complete: false });
    expect(container.querySelector('p')?.textContent).toBe(
      text('scr08.home.greeting.title_unread'),
    );
    expect(sentence(container)).toBe(text('scr08.home.greeting.unread'));
  });

  it('sin pendientes no afirma nada de la zona, no celebra y no ofrece botón', () => {
    const { container } = show(summaryOf([item(1, 'closed')]));
    expect(sentence(container)).toBe(text('scr08.home.greeting.none'));
    expect(screen.queryByRole('link')).toBeNull();
    expect(container.querySelector('img')?.getAttribute('data-gesture')).toBe('observes');
  });

  it('quien solo consulta no recibe saludo: no tiene pendientes suyos', () => {
    const { container } = show(summaryOf(ALL), { permissions: new Set(['findings.read']) });
    expect(container.innerHTML).toBe('');
  });

  it('un hallazgo de una zona no productiva no se cuenta (P9)', () => {
    const hidden = homeSummary(page([item(1, 'received')]), gates('commissioning'), NOW);
    expect(pendingWork(hidden, COORDINATOR)).toEqual([]);
  });
});
