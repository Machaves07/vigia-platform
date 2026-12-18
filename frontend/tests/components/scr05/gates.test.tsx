/**
 * SCR-05 · estado de compuertas (IF-11 pasos 1, 3 y 6; RV-08; BR-APP-31, 43):
 *
 * - Zona y planta pintan montaje, uso, modo resultante y «actualizado hace X» con `GateStateChip`.
 * - El uso se puede aprobar sin acuerdo firmado, con motivo y en dos pasos, y lo dice hasta que se
 *   firme (A-144).
 * - La revocación exige motivo (10 a 500) y una confirmación explícita aparte; nada se envía sin las
 *   dos, y `axe` no encuentra violaciones en ninguna de las dos fases.
 */
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import Gates from '@/pages/scr05/gates';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { apiError } from '../../msw/handlers';
import { server } from '../../msw/server';
import {
  chips,
  gateState,
  gatesFixture,
  INSTALLER,
  ORIGIN,
  part,
  OTHER_ZONE,
  PLANT,
  serveReads,
  WAIT,
  ZONE,
  type Mode,
} from './support';

const ZONE_PATH = `/zones/${ZONE}/gates`;
const PLANT_PATH = `/plants/${PLANT}/gates`;
const REASON = 'Motivo sintético de la revocación de prueba';

async function renderAt(path: string, permissions: readonly string[] = INSTALLER) {
  const fixture = await gatesFixture(path, permissions);
  return { ...fixture, ...render(<Gates />, { wrapper: fixture.Wrapper }) };
}

describe('SCR-05 estado de compuertas', { timeout: 40_000 }, () => {
  it('la zona pinta montaje, uso, modo resultante y «actualizado hace X» sin violaciones de axe', async () => {
    serveReads({ gates: () => gateState('productive') });
    const { container } = await renderAt(ZONE_PATH);
    await waitFor(() => {
      expect(chips(container)).toEqual(['productive']);
    }, WAIT);
    const panel = part(container, 'gate_state');
    expect(within(panel).getByText(text('scr05.gates.mounting'))).toBeDefined();
    expect(within(panel).getByText(text('scr05.gates.usage'))).toBeDefined();
    expect(panel.querySelector('[data-part="resulting_mode"]')?.textContent).not.toBe('');
    expect(
      screen.getAllByRole('button', { name: text('components_status.refresh.button') }).length,
    ).toBeGreaterThan(0);
    expect(container.querySelector('[data-part="zone"]')?.textContent).toBe(
      `${text('scr05.zone')} Zona de prensas`,
    );
    expect(await axe(container)).toHaveNoViolations();
  });

  it.each<[Mode, string]>([
    ['pending', 'no_scope_record'],
    ['commissioning', 'no_use_agreement'],
    ['productive', 'productive'],
    ['usage_revoked', 'agreement_revoked'],
  ])('el chip refleja lo que decidió el servidor (%s → %s)', async (mode, state) => {
    serveReads({ gates: () => gateState(mode) });
    const { container } = await renderAt(ZONE_PATH);
    await waitFor(() => {
      expect(chips(container)).toEqual([state]);
    }, WAIT);
  });

  it('la planta lista sus zonas con su chip y la política de firmantes', async () => {
    serveReads({
      gates: (zoneId) => gateState(zoneId === OTHER_ZONE ? 'pending' : 'productive', zoneId),
    });
    const { container } = await renderAt(PLANT_PATH);
    await waitFor(() => {
      expect(chips(container)).toEqual(['productive', 'no_scope_record']);
    }, WAIT);
    expect(
      [...container.querySelectorAll('[data-part="zone_row"] h3')].map((node) => node.textContent),
    ).toEqual(['Zona de prensas', 'Zona de empaque']);
    await waitFor(() => {
      expect(container.querySelector('[data-part="signatory_policy"]')).not.toBeNull();
    }, WAIT);
    expect(await axe(container)).toHaveNoViolations();
  });
});

describe('SCR-05 uso sin acuerdo firmado (A-144)', { timeout: 60_000 }, () => {
  const REASON = 'La planta decide empezar mientras se firma el acuerdo';
  const approval = (root: HTMLElement) => part(root, 'without_agreement_approval');
  const withBasis = (basis: 'without_agreement' | 'unrecorded', reason: string | null) => {
    const state = gateState('productive');
    return {
      ...state,
      usage: {
        ...state.usage,
        agreement_id: null,
        basis,
        without_agreement_reason_es: reason,
      },
    };
  };
  const write = (root: HTMLElement, value: string) => {
    const box = approval(root).querySelector('textarea');
    if (box === null) throw new Error('falta el motivo');
    fireEvent.change(box, { target: { value } });
    fireEvent.click(
      within(approval(root)).getByRole('button', { name: text('scr05.without.request') }),
    );
  };

  it('m_sin_motivo: exige el motivo y un segundo paso antes de aprobar', async () => {
    serveReads({ gates: () => gateState('commissioning') });
    const sent: unknown[] = [];
    server.use(
      http.post(
        `${ORIGIN}/zones/:zone_id/gates/usage/approval-without-agreement`,
        async ({ request }) => {
          sent.push(await request.json());
          return apiError('conflict', 409, {
            detailCode: 'catalog_commissioning_record_missing',
          });
        },
      ),
    );
    const { container } = await renderAt(ZONE_PATH);
    await waitFor(() => {
      expect(container.querySelector('[data-part="without_agreement_approval"]')).not.toBeNull();
    }, WAIT);
    // m_excepcion_primero: lo normal (el acuerdo) va antes que empezar sin él, y el título lo dice.
    const own = container.querySelector('[data-part="without_agreement_approval"]');
    expect(own?.querySelector('h3')?.textContent).toBe(
      'Si todavía no hay acuerdo firmado: empezar sin él',
    );
    for (const normal of container.querySelectorAll(
      '[data-part="agreement_form"], [data-part="approval"]',
    ))
      expect(
        normal.compareDocumentPosition(own as Node) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).not.toBe(0);
    write(container, 'corto');
    expect(container.querySelector('[data-part="without_agreement_confirm"]')).toBeNull();
    write(container, REASON);
    expect(sent).toEqual([]);
    expect(await axe(container)).toHaveNoViolations();
    fireEvent.click(
      within(part(container, 'without_agreement_confirm')).getByRole('button', {
        name: text('scr05.without.confirm'),
      }),
    );
    // Lo que falta en la zona lo dice el servidor, y el motivo escrito no se pierde.
    await waitFor(() => {
      expect(approval(container).textContent).toContain(
        label('catalog_detail_code', 'catalog_commissioning_record_missing'),
      );
    }, WAIT);
    expect(sent).toEqual([{ reason_es: REASON }]);
    expect(approval(container).querySelector('textarea')?.value).toBe(REASON);
  });

  it('m_sesion_vencida_a_la_mitad: al volver a entrar, el motivo sigue escrito y nada se envió solo', async () => {
    serveReads({ gates: () => gateState('commissioning') });
    const sent: unknown[] = [];
    server.use(
      http.post(`${ORIGIN}/zones/:zone_id/gates/usage/approval-without-agreement`, () => {
        sent.push(1);
        return HttpResponse.json({});
      }),
    );
    const { session, Wrapper } = await gatesFixture(ZONE_PATH);
    const first = render(<Gates />, { wrapper: Wrapper });
    await waitFor(() => {
      expect(
        first.container.querySelector('[data-part="without_agreement_approval"]'),
      ).not.toBeNull();
    }, WAIT);
    write(first.container, REASON);
    // El servidor dice que la sesión ya no vale: el armazón retira la pantalla.
    act(() => {
      session.transportHooks.onSessionEvent('unauthenticated');
    });
    first.unmount();
    await act(async () => {
      await session.load();
    });
    const { container } = render(<Gates />, { wrapper: Wrapper });
    await waitFor(() => {
      expect(
        container.querySelector<HTMLTextAreaElement>(
          '[data-part="without_agreement_approval"] textarea',
        )?.value,
      ).toBe(REASON);
    }, WAIT);
    expect(container.querySelector('[data-part="without_agreement_confirm"]')).toBeNull();
    expect(sent).toEqual([]);
  });

  it('m_sin_marca: en uso sin acuerdo lo dice, con su motivo, y ya no ofrece aprobarlo', async () => {
    serveReads({ gates: () => withBasis('without_agreement', REASON) });
    const { container } = await renderAt(ZONE_PATH);
    await waitFor(() => {
      expect(part(container, 'without_agreement').textContent).toBe(
        `Sin acuerdo firmado. Se aprobó sin él: «${REASON}»`,
      );
    }, WAIT);
    expect(container.querySelector('[data-part="without_agreement_approval"]')).toBeNull();
  });

  it('m_ensayo_como_aprobada: lo que no consta no se presenta como aprobado por alguien', async () => {
    serveReads({ gates: () => withBasis('unrecorded', null) });
    const { container } = await renderAt(ZONE_PATH);
    await waitFor(() => {
      expect(part(container, 'without_agreement').textContent).toContain(
        text('scr05.gates.without_agreement.unrecorded'),
      );
    }, WAIT);
    // Aprobarlo por su ruta es lo que lo deja registrado.
    expect(approval(container).querySelector('textarea')).not.toBeNull();
    // Ya está en uso: no se dice que empieza ni que quedará en uso.
    expect(approval(container).textContent).toContain(text('scr05.without.intro_in_use'));
    expect(approval(container).textContent).not.toContain(text('scr05.without.intro'));
  });

  it('con acuerdo no dice nada', async () => {
    serveReads({ gates: () => gateState('productive') });
    const { container } = await renderAt(ZONE_PATH);
    await waitFor(() => {
      expect(chips(container)).toEqual(['productive']);
    }, WAIT);
    expect(container.querySelector('[data-part="without_agreement"]')).toBeNull();
  });
});

describe('SCR-05 revocación de compuerta', { timeout: 40_000 }, () => {
  it.each<['mounting' | 'usage']>([['usage'], ['mounting']])(
    'exige motivo y confirmación explícita antes de revocar %s',
    async (gate) => {
      let mode: Mode = 'productive';
      serveReads({ gates: () => gateState(mode) });
      const sent: { gate: string; body: unknown }[] = [];
      server.use(
        http.post(
          `${ORIGIN}/zones/:zone_id/gates/:gate/revocation`,
          async ({ request, params }) => {
            sent.push({ gate: String(params.gate), body: await request.json() });
            mode = 'usage_revoked';
            return HttpResponse.json(gateState('usage_revoked'));
          },
        ),
      );
      const { container } = await renderAt(ZONE_PATH);
      const section = await waitFor(() => {
        const node = container.querySelector('[data-part="revocation"]');
        expect(node).not.toBeNull();
        return node as HTMLElement;
      }, WAIT);
      const reason = within(section).getByRole('textbox');
      const request = () =>
        within(section).getByRole('button', { name: text('scr05.revocation.request') });
      fireEvent.click(within(section).getByRole('radio', { name: text(`scr05.gates.${gate}`) }));

      // Sin motivo: error local y nada se envía ni se pide confirmar.
      fireEvent.click(request());
      await waitFor(() => {
        expect(reason.getAttribute('aria-invalid')).toBe('true');
      }, WAIT);
      expect(section.querySelector('[data-part="revocation_confirm"]')).toBeNull();
      // Motivo por debajo del mínimo de U-03 (10): igual.
      fireEvent.change(reason, { target: { value: 'corto' } });
      fireEvent.click(request());
      expect(section.querySelector('[data-part="revocation_confirm"]')).toBeNull();

      // Con motivo, pide la confirmación explícita y todavía no envía nada.
      fireEvent.change(reason, { target: { value: REASON } });
      fireEvent.click(request());
      const confirm = await within(section).findByRole(
        'group',
        { name: text('scr05.revocation.confirm_title') },
        WAIT,
      );
      expect(within(confirm).getByText(text(`scr05.revocation.confirm_${gate}`))).toBeDefined();
      expect(sent).toEqual([]);
      expect(await axe(container)).toHaveNoViolations();

      // Cancelar no envía.
      fireEvent.click(
        within(confirm).getByRole('button', { name: text('scr05.revocation.cancel') }),
      );
      expect(section.querySelector('[data-part="revocation_confirm"]')).toBeNull();
      expect(sent).toEqual([]);

      // Confirmar envía la compuerta elegida con el motivo y el chip refleja la respuesta.
      fireEvent.click(request());
      fireEvent.click(
        await within(section).findByRole(
          'button',
          { name: text('scr05.revocation.confirm') },
          WAIT,
        ),
      );
      await waitFor(() => {
        expect(sent).toHaveLength(1);
      }, WAIT);
      expect(sent).toEqual([{ gate, body: { reason_es: REASON } }]);
      await waitFor(() => {
        expect(chips(container)).toEqual(['agreement_revoked']);
      }, WAIT);
      await within(section).findByText(text('scr05.revocation.done'), {}, WAIT);
      expect(await axe(container)).toHaveNoViolations();
    },
  );

  it('una compuerta que no está aprobada responde conflict y se ancla a la revocación', async () => {
    serveReads({ gates: () => gateState('commissioning') });
    server.use(
      http.post(`${ORIGIN}/zones/:zone_id/gates/:gate/revocation`, () => apiError('conflict', 409)),
    );
    const { container } = await renderAt(ZONE_PATH);
    const section = await waitFor(() => {
      const node = container.querySelector('[data-part="revocation"]');
      expect(node).not.toBeNull();
      return node as HTMLElement;
    }, WAIT);
    fireEvent.change(within(section).getByRole('textbox'), { target: { value: REASON } });
    fireEvent.click(
      within(section).getByRole('button', { name: text('scr05.revocation.request') }),
    );
    fireEvent.click(
      await within(section).findByRole('button', { name: text('scr05.revocation.confirm') }, WAIT),
    );
    const alert = await within(section).findByRole('alert', {}, WAIT);
    expect(alert.dataset.code).toBe('conflict');
    expect(chips(container)).toEqual(['no_use_agreement']);
  });
});
