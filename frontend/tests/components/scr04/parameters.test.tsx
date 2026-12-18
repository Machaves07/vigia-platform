import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeAll, describe, expect, it } from 'vitest';
import { http, HttpResponse } from 'msw';
import { axe } from 'vitest-axe';
import { loadBodies } from '@/ports/validation';
import Page from '@/pages/scr04/parameters';
import { ParameterView } from '@/pages/scr04/parameters/ParameterView';
import {
  bodyIssues,
  type Catalog,
  parametersPort,
  screenLabel,
  parameterReasonLimits,
  vocabularyReasonLimits,
} from '@/ports/scr04Parameters';
import { readFileSync } from 'node:fs';
import { text } from '@/texts';
import { server } from '../../msw/server';
import { assertNoPersonData } from '../../support/viewProperties';
import views from '../../views/scr04_parameters';
import { CAMERA, catalog, errorResponse, INSTANT, REASON, renderPage, WAIT, ZONE } from './support';

async function ready() {
  const view = await renderPage(<Page />);
  await screen.findByRole('form', { name: text('scr04.parameters.title') }, WAIT);
  return view;
}
function change(key: string, value: string, role = 'spinbutton') {
  fireEvent.change(screen.getByRole(role, { name: text(`scr04.parameters.${key}`) }), {
    target: { value },
  });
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

// En la aplicación llegan con el primer gesto (`loadBodiesOnFirstGesture`).
beforeAll(loadBodies);

describe('SCR-04 parámetros', { timeout: 60_000 }, () => {
  it.each([
    ['America/Bogota', '02/03/2026, 07:00:00', '(America/Bogota, UTC-05:00)'],
    ['Europe/Madrid', '02/03/2026, 13:00:00', '(Europe/Madrid, UTC+01:00)'],
  ])('presenta la emisión en %s con zona y desplazamiento visibles', (timeZone, local, zone) => {
    const { container } = render(<ParameterView data={catalog()} timeZone={timeZone} />);
    const instant = container.querySelector('time');
    expect(instant?.getAttribute('datetime')).toBe(INSTANT);
    expect(instant?.textContent).toBe(local);
    expect(screen.getByText(zone)).toBeTruthy();
  });

  it.each([
    ['blocked_term_category', '__proto__'],
    ['blocked_term_origin', 'constructor'],
    ['blocked_term_form', 'toString'],
    ['__proto__', 'constructor'],
    ['constructor', 'name'],
    ['toString', 'name'],
    ['grupo_desconocido', 'valor_desconocido'],
  ])('etiqueta desconocida %s / %s usa el fallback común', (group, value) => {
    expect(screenLabel(group, value)).toBe(text('common.unknown'));
  });

  it.each(Object.entries(views))(
    'RV-07 %s no filtra campos inyectados',
    (_name, view) => {
      assertNoPersonData(view);
    },
    180_000,
  );
  it('contrasta los límites de motivo con las dos políticas exportadas del backend', () => {
    const corpus = JSON.parse(readFileSync('../backend/openapi/u05-fixtures.json', 'utf8')) as {
      free_text: { routes: { route: string; min_length: number; max_length: number }[] };
    };
    for (const [route, limits] of [
      ['catalog_version_published/reason_es', parameterReasonLimits],
      ['vocabulary_list_changed/reason', vocabularyReasonLimits],
    ] as const) {
      const policy = corpus.free_text.routes.find((entry) => entry.route === route);
      expect(policy).toBeDefined();
      expect(limits).toEqual({ minLength: policy?.min_length, maxLength: policy?.max_length });
    }
  });

  it.each([0, 1, 8, 9])('espejo de cámaras: límite %s', (count) => {
    const cameras = Array.from({ length: count }, () => ({
      camera_id: CAMERA,
      code: 'CAM-SINT',
      role_in_zone: 'primary',
      declared_min_fps: 12,
      stream_reference: 'camara-sintetica',
    }));
    expect(
      bodyIssues('cameras_zones__zone_id__cameras_put', { cameras, reason_es: REASON }).length ===
        0,
    ).toBe(count >= 1 && count <= 8);
  });

  it.each([0, 32, 33])('espejo de señales: límite %s', (count) => {
    const signals = Array.from({ length: count }, () => ({}));
    expect(
      bodyIssues('signals_zones__zone_id__signals_put', { signals, reason_es: REASON }).length ===
        0,
    ).toBe(count <= 32);
  });

  it('envía cámaras con función, fps y referencia por el puerto propio', async () => {
    await ready();
    change('parameter', 'cameras', 'combobox');
    const calls: unknown[] = [];
    server.use(
      http.put('http://localhost/zones/:zone/cameras', async ({ request }) => {
        calls.push(await request.json());
        return HttpResponse.json(catalog(2));
      }),
    );
    change('camera_id', CAMERA, 'textbox');
    change('code', 'CAM-SINT', 'textbox');
    change('declared_min_fps', '12');
    change('stream_reference', 'camara-sintetica', 'textbox');
    reason();
    submit();
    await screen.findByText(`${text('scr04.parameters.version')} 2`, {}, WAIT);
    expect(calls).toEqual([
      {
        cameras: [
          {
            camera_id: CAMERA,
            code: 'CAM-SINT',
            role_in_zone: 'primary',
            declared_min_fps: 12,
            stream_reference: 'camara-sintetica',
          },
        ],
        reason_es: REASON,
      },
    ]);
  });

  it('configura una señal con campos estructurados y permite retirar todas las señales', async () => {
    await ready();
    change('parameter', 'signals', 'combobox');
    const calls: unknown[] = [];
    server.use(
      http.put('http://localhost/zones/:zone/signals', async ({ request }) => {
        calls.push(await request.json());
        return HttpResponse.json(catalog(2));
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: text('scr04.parameters.add_signal') }));
    change('signal_id', CAMERA, 'textbox');
    change('code', 'SIG-SINT', 'textbox');
    change('description_es', 'Señal sintética de guarda', 'textbox');
    change('reader', 'lector-sintetico', 'textbox');
    change('channel', '2');
    reason();
    submit();
    await screen.findByText(`${text('scr04.parameters.version')} 2`, {}, WAIT);
    expect(calls).toEqual([
      {
        signals: [
          {
            signal_id: CAMERA,
            code: 'SIG-SINT',
            description_es: 'Señal sintética de guarda',
            role: 'auxiliary',
            asserted_level: 'high',
            source: { reader: 'lector-sintetico', channel: 2 },
          },
        ],
        reason_es: REASON,
      },
    ]);
    fireEvent.click(screen.getByRole('button', { name: text('scr04.parameters.remove_signal') }));
    reason();
    submit();
    await screen.findByText(`${text('scr04.parameters.version')} 2`, {}, WAIT);
    expect(calls[1]).toEqual({ signals: [], reason_es: REASON });
  });

  it('envía ambas ventanas con motivo sin mezclar los parámetros de otros formularios', async () => {
    await ready();
    change('parameter', 'windows', 'combobox');
    const calls: unknown[] = [];
    server.use(
      http.put('http://localhost/zones/:zone/windows', async ({ request }) => {
        calls.push(await request.json());
        return HttpResponse.json(catalog(2));
      }),
    );
    reason();
    submit();
    await screen.findByText(`${text('scr04.parameters.version')} 2`, {}, WAIT);
    expect(calls).toEqual([
      {
        clip_window: { pre_seconds: 10, post_seconds: 10 },
        episode: { grouping_window_ms: 3000, max_segment_ms: 900000 },
        reason_es: REASON,
      },
    ]);
  });
  it('declara las trece operaciones fixed y sin ocultar escrituras por reglas locales', () => {
    expect(parametersPort.operations).toHaveLength(13);
    expect(
      parametersPort.operations.every(
        (operation) => operation.status === 'fixed' && operation.api_operation_id !== null,
      ),
    ).toBe(true);
  });
  it.each([
    [0.8, 0.8],
    [0.9, 0.8],
    [0, 0.8],
    [0.5, 1.1],
  ])('no envía umbrales inválidos %s / %s', async (review, publication) => {
    await ready();
    let calls = 0;
    server.use(
      http.put('http://localhost/zones/:zone/thresholds', () => {
        calls += 1;
        return HttpResponse.json(catalog(2));
      }),
    );
    reason();
    change('review', String(review));
    change('publication', String(publication));
    submit();
    await screen.findByRole('alert', {}, WAIT);
    expect(calls).toBe(0);
  });
  it('envía 0 < revisión < publicación = 1 con motivo, recibe versión y refresca regresión', async () => {
    const view = await ready();
    const calls: unknown[] = [];
    server.use(
      http.put('http://localhost/zones/:zone/thresholds', async ({ request, params }) => {
        expect(params.zone).toBe(ZONE);
        calls.push(await request.json());
        return HttpResponse.json(catalog(2));
      }),
    );
    reason();
    change('review', '0.5');
    change('publication', '1');
    submit();
    await screen.findByText(`${text('scr04.parameters.version')} 2`, {}, WAIT);
    expect(calls).toEqual([{ review: 0.5, publication: 1, reason_es: REASON }]);
    expect(
      view.container.querySelector('[data-role-in-use]')?.getAttribute('data-role-in-use'),
    ).toBe('administrator');
    expect(
      (await axe(view.container)).violations.filter(
        (item) => item.impact === 'serious' || item.impact === 'critical',
      ),
    ).toEqual([]);
  });
  it('prevalece el aviso del servidor y conserva el borrador sin reintentar', async () => {
    const { clock } = await ready();
    let writes = 0;
    server.use(
      http.put('http://localhost/zones/:zone/thresholds', () => {
        writes += 1;
        return errorResponse('catalog_invalid_thresholds');
      }),
    );
    reason();
    submit();
    await screen.findByText('Mensaje sintético del servidor.', {}, WAIT);
    expect(
      screen.getByRole<HTMLInputElement>('spinbutton', { name: text('scr04.parameters.review') })
        .value,
    ).toBe('0.4');
    await act(async () => {
      clock.advance(60_000);
      await Promise.resolve();
    });
    expect(writes).toBe(1);
  });
  it('ancla catalog_unsatisfiable_coverage sin repetir la decisión de cobertura del servidor', async () => {
    await ready();
    change('parameter', 'minimum_coverage', 'combobox');
    reason();
    server.use(
      http.put('http://localhost/zones/:zone/minimum-coverage', () =>
        errorResponse('catalog_unsatisfiable_coverage'),
      ),
    );
    submit();
    const alert = await screen.findByRole('alert', {}, WAIT);
    expect(alert.getAttribute('data-code')).toBe('invalid_request');
    expect(alert.textContent).not.toBe('');
    expect(
      screen.getByText(screenLabel('catalog_detail_code', 'catalog_unsatisfiable_coverage')),
    ).toBeTruthy();
  });
  it('O-70: la lectura de referencias exige el mismo permiso que la escritura de cámaras', () => {
    const byId = (id: string) =>
      parametersPort.operations.find((operation) => operation.api_operation_id === id);
    expect(byId('camera_references_zones__zone_id__cameras_get')?.permission).toBe(
      byId('cameras_zones__zone_id__cameras_put')?.permission,
    );
    expect(byId('camera_references_zones__zone_id__cameras_get')?.permission).toBe(
      'catalog.manage',
    );
  });

  it('O-70: prellena la referencia guardada y la reenvía al cambiar solo los fps', async () => {
    const OTHER = '0190a1b2-2222-7000-8000-000000000102';
    const current: Catalog = {
      ...catalog(),
      catalog: {
        ...catalog().catalog,
        cameras: [
          { camera_id: CAMERA, code: 'CAM-101', role_in_zone: 'primary', declared_min_fps: 12 },
          { camera_id: OTHER, code: 'CAM-102', role_in_zone: 'redundant', declared_min_fps: 12 },
        ],
      },
    };
    await renderPage(<Page />, undefined, current, {
      zone_id: ZONE,
      cameras: [
        { camera_id: OTHER, stream_reference: 'cam102' },
        { camera_id: CAMERA, stream_reference: 'cam101' },
      ],
    });
    await screen.findByRole('form', { name: text('scr04.parameters.title') }, WAIT);
    change('parameter', 'cameras', 'combobox');
    const references = screen.getAllByRole<HTMLInputElement>('textbox', {
      name: text('scr04.parameters.stream_reference'),
    });
    expect(references.map((input) => input.value)).toEqual(['cam101', 'cam102']);
    const calls: unknown[] = [];
    server.use(
      http.put('http://localhost/zones/:zone/cameras', async ({ request }) => {
        calls.push(await request.json());
        return HttpResponse.json(catalog(2));
      }),
    );
    const fps = screen.getAllByRole<HTMLInputElement>('spinbutton', {
      name: text('scr04.parameters.declared_min_fps'),
    });
    fireEvent.change(fps[1] as HTMLElement, { target: { value: '8' } });
    reason();
    submit();
    await screen.findByText(`${text('scr04.parameters.version')} 2`, {}, WAIT);
    expect(calls).toEqual([
      {
        cameras: [
          {
            camera_id: CAMERA,
            code: 'CAM-101',
            role_in_zone: 'primary',
            declared_min_fps: 12,
            stream_reference: 'cam101',
          },
          {
            camera_id: OTHER,
            code: 'CAM-102',
            role_in_zone: 'redundant',
            declared_min_fps: 8,
            stream_reference: 'cam102',
          },
        ],
        reason_es: REASON,
      },
    ]);
  });

  it('O-70: una referencia repetida o vacía se marca en su cámara y no se envía', async () => {
    await ready();
    change('parameter', 'cameras', 'combobox');
    let writes = 0;
    server.use(
      http.put('http://localhost/zones/:zone/cameras', () => {
        writes += 1;
        return HttpResponse.json(catalog(2));
      }),
    );
    fireEvent.click(screen.getByRole('button', { name: text('scr04.parameters.add_camera') }));
    const references = () =>
      screen.getAllByRole<HTMLInputElement>('textbox', {
        name: text('scr04.parameters.stream_reference'),
      });
    fireEvent.change(references()[0] as HTMLElement, { target: { value: 'cam100' } });
    fireEvent.change(references()[1] as HTMLElement, { target: { value: 'cam100' } });
    const repeated = `${text('scr04.parameters.stream_reference_repeated')} 2.`;
    const message = await screen.findByText(repeated, {}, WAIT);
    const second = references()[1] as HTMLElement;
    expect(second.getAttribute('aria-invalid')).toBe('true');
    expect(second.getAttribute('aria-describedby')).toBe(
      message.closest('[data-part="field_error"]')?.id,
    );
    expect(references()[0]?.getAttribute('aria-invalid')).toBeNull();
    reason();
    submit();
    await screen.findByText(text('scr04.parameters.camera_fix_fields'), {}, WAIT);
    expect(writes).toBe(0);
    // Vacía: se marca al intentar guardar, sin «La petición no es válida».
    fireEvent.change(second, { target: { value: '' } });
    submit();
    await screen.findByText(text('scr04.parameters.stream_reference_invalid'), {}, WAIT);
    expect(writes).toBe(0);
    fireEvent.change(references()[1] as HTMLElement, { target: { value: 'cam101' } });
    expect(screen.queryByText(repeated)).toBeNull();
    expect(screen.queryByText(text('scr04.parameters.stream_reference_invalid'))).toBeNull();
  });

  it('O-70: sin la lectura de referencias el formulario sale y pide escribirlas', async () => {
    await renderPage(<Page />, undefined, catalog(), null);
    await screen.findByRole('form', { name: text('scr04.parameters.title') }, WAIT);
    expect(screen.getByText(text('scr04.parameters.stream_references_unavailable'))).toBeTruthy();
  });

  it('O-70: el rechazo del servidor sin cámara que lo explique dice su motivo, no el genérico', async () => {
    await ready();
    change('parameter', 'cameras', 'combobox');
    server.use(
      http.put('http://localhost/zones/:zone/cameras', () =>
        errorResponse('catalog_camera_stream_reference_repeated'),
      ),
    );
    change('camera_id', CAMERA, 'textbox');
    change('code', 'CAM-SINT', 'textbox');
    change('stream_reference', 'camara-sintetica', 'textbox');
    reason();
    submit();
    await screen.findByText(
      screenLabel('catalog_detail_code', 'catalog_camera_stream_reference_repeated'),
      {},
      WAIT,
    );
    expect(
      screen
        .getByRole('textbox', { name: text('scr04.parameters.stream_reference') })
        .getAttribute('aria-invalid'),
    ).toBeNull();
  });

  it('un motivo no válido impide el envío de cualquier parámetro', async () => {
    await ready();
    let writes = 0;
    server.use(
      http.put('http://localhost/zones/:zone/thresholds', () => {
        writes += 1;
        return HttpResponse.json(catalog(2));
      }),
    );
    submit();
    await screen.findByText(text('validation.required'), {}, WAIT);
    expect(writes).toBe(0);
  });
});
