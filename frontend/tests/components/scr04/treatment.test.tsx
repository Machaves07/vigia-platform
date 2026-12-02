/**
 * SCR-04 · Tratamiento por estándar (TASK-623; V3.1 y V3.2; condición 4 del dueño):
 *
 * - el administrador cambia el estándar a «Riesgo controlado, sin plan», escribe el motivo,
 *   confirma con el aviso «vale para los hallazgos que lleguen desde ahora» y ve el acuse con la
 *   versión nueva; sin motivo, o sin cambiar el tratamiento, no se envía;
 * - un rechazo del motivo se ancla al campo y conserva lo escrito;
 * - con `catalog.read` y sin `catalog.manage` el tratamiento vigente se ve en solo lectura, sin
 *   controles; sin `catalog.read`, nada (ni la lectura);
 * - axe sin violaciones con el formulario, la confirmación y el acuse.
 *
 * Comprobaciones por clave de texto, etiquetas de las unidades dueñas y `data-part`; datos
 * sintéticos.
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';
import { axe } from 'vitest-axe';
import Page from '@/pages/scr04/catalog';
import { TreatmentField } from '@/pages/scr04/catalog/TreatmentField';
import { TREATMENT_REASON_LIMITS } from '@/ports/scr04Catalog';
import { text } from '@/texts';
import { label } from '@/texts/labels';
import { server } from '../../msw/server';
import { CLIENT, fixture, STANDARD, treatment, ZONE } from './catalogSupport';

const URL = `http://localhost/loop/zones/${ZONE}/standards/${STANDARD}/treatment`;
const RECORD = '0190a1b2-0000-7000-8000-0000000000a1';
const USER = '0190a1b2-0000-7000-8000-0000000000a2';
const REASON = 'Condición 4 sintética: riesgo controlado por el resguardo';
const CHANGED = treatment({
  treatment: 'controlled_risk',
  version: 1,
  effective_from: '2026-01-01T12:05:00.000Z',
  set_by: { user_id: USER, display_name: 'Administración sintética', role_in_use: 'administrator' },
  reason: REASON,
  record_id: RECORD,
});

/** El servidor del tratamiento: lo vigente cambia solo con un `PUT` aceptado. */
function treatmentServer(reject?: () => Response, initial = treatment()) {
  const puts: unknown[] = [];
  let gets = 0;
  let current = initial;
  server.use(
    http.get(URL, () => {
      gets += 1;
      return HttpResponse.json(current);
    }),
    http.put(URL, async ({ request }) => {
      puts.push(await request.json());
      if (reject !== undefined) return reject();
      current = CHANGED;
      return HttpResponse.json(CHANGED);
    }),
  );
  return {
    puts,
    gets: () => gets,
  };
}

function section(): HTMLElement {
  return screen.getByRole('region', { name: text('scr04.treatment.title') });
}
function part(name: string): Element | null {
  return section().querySelector(`[data-part="${name}"]`);
}
function reasonField(): HTMLElement {
  return within(section()).getByLabelText(
    `${text('scr04.treatment.reason')} (${text('components_forms.reason.required')})`,
  );
}
function radio(value: string): HTMLInputElement {
  const found = within(section())
    .getAllByRole<HTMLInputElement>('radio')
    .find((input) => input.value === value);
  if (found === undefined) throw new Error(`sin opción ${value}`);
  return found;
}
async function opened() {
  await waitFor(() => {
    expect(part('treatment_value')?.getAttribute('data-value')).toBe('action_plan_required');
  });
  fireEvent.click(within(section()).getByRole('button', { name: text('scr04.treatment.change') }));
  return within(section()).getByRole('form', { name: text('scr04.treatment.change') });
}

describe('SCR-04 tratamiento por estándar', { timeout: 30_000 }, () => {
  it('el motivo usa los límites del esquema generado del PUT (10 a 500)', () => {
    expect(TREATMENT_REASON_LIMITS).toEqual({ minLength: 10, maxLength: 500 });
  });

  it('muestra el tratamiento de por defecto: «Requiere plan de acción», versión 0, sin autor', async () => {
    const { Wrapper } = await fixture();
    treatmentServer();
    render(<Page />, { wrapper: Wrapper });
    await waitFor(() => {
      expect(part('treatment_value')?.textContent).toBe(
        label('standard_treatment', 'action_plan_required'),
      );
    });
    expect(part('treatment_version')?.textContent).toBe(text('scr04.treatment.default_version'));
    expect(part('treatment_set_by')).toBeNull();
    expect(part('treatment_since')).toBeNull();
    expect(part('treatment_meaning')?.getAttribute('data-text-key')).toBe(
      'scr04.treatment.meaning.action_plan_required',
    );
  });

  it('condición 4: cambia a «Riesgo controlado» con motivo, confirma y ve el acuse con la versión nueva', async () => {
    const { Wrapper } = await fixture();
    const env = treatmentServer();
    render(<Page />, { wrapper: Wrapper });
    const form = await opened();
    // Se ofrece de partida el tratamiento que no está vigente.
    expect(radio('controlled_risk').checked).toBe(true);
    // Sin motivo no se envía: el error local y ninguna confirmación.
    fireEvent.click(within(form).getByRole('button', { name: text('scr04.treatment.review') }));
    expect(within(form).getByText(text('validation.required')).getAttribute('data-text-key')).toBe(
      'validation.required',
    );
    expect(part('treatment_confirm')).toBeNull();
    expect(env.puts).toEqual([]);
    fireEvent.change(reasonField(), { target: { value: `  ${REASON}  ` } });
    fireEvent.click(within(form).getByRole('button', { name: text('scr04.treatment.review') }));
    // La confirmación lleva el aviso: vale para los hallazgos nuevos.
    const confirm = within(section()).getByRole('group', {
      name: text('scr04.treatment.confirm_title'),
    });
    const notice = confirm.querySelector('[data-part="treatment_new_findings_only"]');
    expect(notice?.getAttribute('data-text-key')).toBe('scr04.treatment.new_findings_only');
    expect(notice?.textContent).toBe(text('scr04.treatment.new_findings_only'));
    expect(env.puts).toEqual([]);
    expect(await axe(section())).toHaveNoViolations();
    fireEvent.click(within(confirm).getByRole('button', { name: text('scr04.treatment.confirm') }));
    const receipt = await within(section()).findByRole('status');
    expect(env.puts).toEqual([{ treatment: 'controlled_risk', reason: REASON }]);
    expect(receipt.querySelector('[data-part="record"]')?.textContent).toBe(
      `${text('scr04.treatment.receipt')}: ${label('standard_treatment', 'controlled_risk')} · ${text('scr04.treatment.version')} 1`,
    );
    expect(receipt.getAttribute('data-role-in-use')).toBe('administrator');
    // Lo vigente se vuelve a leer del servidor: la versión nueva, quién y el motivo.
    await waitFor(() => {
      expect(part('treatment_value')?.getAttribute('data-value')).toBe('controlled_risk');
    });
    expect(part('treatment_version')?.textContent).toBe('1');
    expect(part('treatment_set_by')?.textContent).toBe(
      `Administración sintética · ${label('role', 'administrator')}`,
    );
    expect(part('treatment_reason')?.textContent).toBe(REASON);
    expect(part('treatment_since')).not.toBeNull();
    expect(part('treatment_meaning')?.getAttribute('data-text-key')).toBe(
      'scr04.treatment.meaning.controlled_risk',
    );
    expect(part('treatment_form')).toBeNull();
    expect(env.gets()).toBeGreaterThan(1);
    expect(await axe(section())).toHaveNoViolations();
  });

  it('elegir el tratamiento vigente no se envía y lo dice', async () => {
    const { Wrapper } = await fixture();
    const env = treatmentServer();
    render(<Page />, { wrapper: Wrapper });
    const form = await opened();
    fireEvent.click(radio('action_plan_required'));
    fireEvent.change(reasonField(), { target: { value: REASON } });
    fireEvent.click(within(form).getByRole('button', { name: text('scr04.treatment.review') }));
    expect(part('treatment_unchanged')?.getAttribute('data-text-key')).toBe(
      'scr04.treatment.unchanged',
    );
    expect(part('treatment_confirm')).toBeNull();
    expect(env.puts).toEqual([]);
  });

  it('«Volver a editar» no envía nada y conserva lo escrito', async () => {
    const { Wrapper } = await fixture();
    const env = treatmentServer();
    render(<Page />, { wrapper: Wrapper });
    const form = await opened();
    fireEvent.change(reasonField(), { target: { value: REASON } });
    fireEvent.click(within(form).getByRole('button', { name: text('scr04.treatment.review') }));
    fireEvent.click(within(section()).getByRole('button', { name: text('scr04.treatment.back') }));
    expect(part('treatment_confirm')).toBeNull();
    expect((reasonField() as HTMLTextAreaElement).value).toBe(REASON);
    expect(env.puts).toEqual([]);
  });

  it('un rechazo del motivo se ancla al campo, conserva lo escrito y no da acuse', async () => {
    const { Wrapper } = await fixture();
    const env = treatmentServer(() =>
      HttpResponse.json(
        {
          code: 'invalid_request',
          detail_code: 'loop_configuration_change_reason_required',
          message_es: 'Mensaje sintético del servidor.',
          correlation_id: RECORD,
        },
        { status: 400 },
      ),
    );
    render(<Page />, { wrapper: Wrapper });
    const form = await opened();
    fireEvent.change(reasonField(), { target: { value: REASON } });
    fireEvent.click(within(form).getByRole('button', { name: text('scr04.treatment.review') }));
    fireEvent.click(
      within(section()).getByRole('button', { name: text('scr04.treatment.confirm') }),
    );
    await waitFor(() => {
      expect(reasonField().getAttribute('aria-invalid')).toBe('true');
    });
    expect(env.puts).toHaveLength(1);
    expect((reasonField() as HTMLTextAreaElement).value).toBe(REASON);
    // Ningún acuse: el único estado vivo es el del aviso del servidor.
    expect(section().querySelector('[data-part="record"]')).toBeNull();
    expect(part('treatment_value')?.getAttribute('data-value')).toBe('action_plan_required');
  });

  it('con catalog.read y sin catalog.manage: el tratamiento vigente se ve y no hay controles', async () => {
    const { Wrapper } = await fixture(`/zones/${ZONE}/catalog`, { permissions: ['catalog.read'] });
    const env = treatmentServer(undefined, CHANGED);
    render(<Page />, { wrapper: Wrapper });
    await waitFor(() => {
      expect(part('treatment_value')?.getAttribute('data-value')).toBe('controlled_risk');
    });
    expect(part('treatment_value')?.textContent).toBe(
      label('standard_treatment', 'controlled_risk'),
    );
    expect(part('treatment_version')?.textContent).toBe('1');
    expect(part('treatment_set_by')?.textContent).toBe(
      `Administración sintética · ${label('role', 'administrator')}`,
    );
    expect(part('treatment_reason')?.textContent).toBe(REASON);
    expect(part('treatment_meaning')?.getAttribute('data-text-key')).toBe(
      'scr04.treatment.meaning.controlled_risk',
    );
    // Solo lectura: ningún botón, formulario ni campo.
    expect(within(section()).queryAllByRole('button')).toEqual([]);
    expect(within(section()).queryByRole('form')).toBeNull();
    expect(within(section()).queryAllByRole('radio')).toEqual([]);
    expect(within(section()).queryAllByRole('textbox')).toEqual([]);
    expect(env.gets()).toBe(1);
    expect(env.puts).toEqual([]);
    expect(await axe(section())).toHaveNoViolations();
  });

  it.each([
    { name: 'sin catalog.read', canRead: false, underConcession: false },
    { name: 'bajo concesión de proveedor', canRead: true, underConcession: true },
  ])('$name no se pide ni se muestra el tratamiento', async ({ canRead, underConcession }) => {
    const { Wrapper } = await fixture();
    const env = treatmentServer();
    const { container } = render(
      <TreatmentField
        zoneId={ZONE}
        standardId={STANDARD}
        timeZone="America/Bogota"
        canRead={canRead}
        canManage
        underConcession={underConcession}
      />,
      { wrapper: Wrapper },
    );
    await waitFor(() => {
      expect(container.querySelector('[data-part="treatment"]')).toBeNull();
    });
    expect(env.gets()).toBe(0);
  });

  it('la página bajo concesión de proveedor no pide ni muestra el tratamiento del cliente', async () => {
    // El mismo fixture que «una concesión no permite leer catálogos de un tercer cliente», con el
    // catálogo del cliente de la concesión: el estándar se ve, su tratamiento no.
    const { Wrapper } = await fixture(`/zones/${ZONE}/catalog`, {
      permissions: ['catalog.read'],
      concessionOrganizationId: CLIENT,
    });
    const env = treatmentServer();
    render(<Page />, { wrapper: Wrapper });
    await screen.findByRole('heading', { name: 'Estándar sintético 1' });
    await screen.findByRole('table', { name: text('scr04.catalog.history') });
    expect(screen.queryByRole('region', { name: text('scr04.treatment.title') })).toBeNull();
    expect(document.querySelector('[data-part="treatment"]')).toBeNull();
    expect(env.gets()).toBe(0);
    expect(env.puts).toEqual([]);
  });
});
