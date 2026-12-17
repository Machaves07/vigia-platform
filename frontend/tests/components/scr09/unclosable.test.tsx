import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import { reviewInstant, validReviewDate } from '@/pages/scr09/loop/closure/dates';
import { text } from '@/texts';
import { apiError, exampleFor } from '../../msw/handlers';
import { server } from '../../msw/server';
import { changeDate } from '../../support/dateFields';
import { FakeClock } from '../../support/fakeClock';
import {
  DECLARATION,
  DESCRIPTION,
  FINDING,
  LICENSE,
  START,
  WAIT,
  detail,
  ledgerRecord,
  load,
  reasonName,
  renderClosure,
} from './closure_support';

const MORNING = Date.parse('2026-10-24T13:00:00.000Z'); // 08:00 de Bogotá.
const DATE_CASES = [
  ['2026-10-24', false],
  ['2027-10-25', false],
  ['2026-10-25', true],
  ['2027-10-24', true],
] as const;
const REVIEW_CASES = [MORNING, START].flatMap((now) =>
  DATE_CASES.map(([day, accepted]) => ({ now, day, accepted })),
);

/** Oráculo de U-04: at < fecha <= add_months(at, 12), no la validación de la interfaz. */
function reviewResponse(
  body: Record<string, unknown>,
  field: string,
  now: number,
  operation: string,
) {
  const value = body[field];
  const instant = typeof value === 'string' ? Date.parse(value) : NaN;
  const upper = Date.parse(
    now === MORNING ? '2027-10-24T13:00:00.000Z' : '2027-10-25T02:00:00.000Z',
  );
  if (!(now < instant && instant <= upper)) {
    return apiError('invalid_request', 400, {
      detailCode: 'loop_unclosable_review_date_out_of_range',
    });
  }
  return HttpResponse.json({ ...(exampleFor(operation) as object) }, { status: 201 });
}

describe('SCR-09 incerrable', { timeout: 40_000 }, () => {
  it('el borde de doce meses ajusta el 29 de febrero y rechaza fechas imposibles', () => {
    const clock = new FakeClock(Date.parse('2028-02-29T17:00:00.000Z'));
    expect(validReviewDate('2029-02-28', clock, 'America/Bogota')).toBe(true);
    expect(validReviewDate('2029-03-01', clock, 'America/Bogota')).toBe(false);
    expect(validReviewDate('2028-02-30', clock, 'America/Bogota')).toBe(false);
    expect(validReviewDate('2026-10-24', new FakeClock(START), 'America/Bogota')).toBe(false);
  });

  it.each(['00:00', '08:00', '11:59'])(
    'el último día se envía al inicio civil también a las %s de planta',
    (time) => {
      const [hour, minute] = time.split(':').map(Number);
      const clock = new FakeClock(Date.UTC(2026, 9, 24, (hour ?? 0) + 5, minute));
      expect(reviewInstant('2027-10-24', clock, 'America/Bogota')).toBe('2027-10-24T05:00:00.000Z');
    },
  );

  it('acota el inicio civil al aniversario UTC recortado en un año bisiesto', () => {
    const clock = new FakeClock(Date.parse('2028-02-29T07:30:00.000Z'));
    expect(validReviewDate('2029-02-28', clock, 'America/Los_Angeles')).toBe(true);
    expect(reviewInstant('2029-02-28', clock, 'America/Los_Angeles')).toBe(
      '2029-02-28T07:30:00.000Z',
    );
  });

  it.each(REVIEW_CASES)(
    'renueva con fecha $day: envío $accepted con reloj $now en Bogotá',
    async ({ day, accepted, now }) => {
      const bodies: unknown[] = [];
      const { container } = await renderClosure('unclosable', {
        now,
        records: [
          ledgerRecord('unclosable_state_declared', {
            declaration_id: DECLARATION,
            evaluated_alternative: DESCRIPTION,
          }),
        ],
      });
      const user = await load();
      server.use(
        http.post(
          `http://localhost/loop/unclosable/${DECLARATION}/reviews`,
          async ({ request }) => {
            const body = (await request.json()) as Record<string, unknown>;
            bodies.push(body);
            return reviewResponse(
              body,
              'new_review_due_at',
              now,
              'review_loop_unclosable__declaration_id__reviews_post',
            );
          },
        ),
      );
      const review = screen.getByRole('region', { name: text('scr09.unclosable.review') });
      await user.selectOptions(
        within(review).getByLabelText(text('scr09.unclosable.declaration')),
        DECLARATION,
      );
      fireEvent.change(
        within(review).getByRole('textbox', { name: reasonName('scr09.unclosable.review_note') }),
        { target: { value: DESCRIPTION } },
      );
      changeDate(within(review).getByLabelText(text('scr09.unclosable.review_due_at')), day);
      await user.click(
        within(review).getByRole('button', { name: text('components_forms.signature.sign') }),
      );
      expect(await axe(container)).toHaveNoViolations();
      if (!accepted) {
        expect(within(review).getByRole('alert').textContent).toBe(text('scr09.closure.invalid'));
        expect(bodies).toEqual([]);
        return;
      }
      await within(review).findByText(text('scr09.closure.saved'), {}, WAIT);
      expect(bodies).toEqual([
        {
          outcome: 'renewed',
          review_note: DESCRIPTION,
          new_review_due_at: `${day}T05:00:00.000Z`,
          action: null,
          professional_license: LICENSE,
        },
      ]);
    },
  );
});

describe('SCR-09: ya no se declara «sin alternativa segura» (A-143)', () => {
  it('una declaración de antes se abre en su revisión, sin ofrecer otra', async () => {
    await renderClosure('unclosable', {
      records: [ledgerRecord('unclosable_state_declared', { declaration_id: DECLARATION })],
    });
    await load();
    expect(screen.getByRole('region', { name: text('scr09.unclosable.review') })).not.toBeNull();
    expect(document.querySelector('[data-part="wizard"]')).toBeNull();
  });

  it('m_declara_de_nuevo: la dirección de algo que no está declarado lleva a la observación', async () => {
    const { router } = await renderClosure('unclosable', { detail });
    // La consulta queda en la auditoría: se pide a propósito, como en todo el expediente.
    fireEvent.click(await screen.findByRole('button', { name: text('scr09.closure.load') }, WAIT));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe(`/findings/${FINDING}`);
    }, WAIT);
    expect(document.querySelector('[data-part="observation"]')).not.toBeNull();
  });
});
