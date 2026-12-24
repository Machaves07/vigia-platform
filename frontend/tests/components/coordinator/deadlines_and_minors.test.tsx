/**
 * Ajustes del recorrido del dueño (A2 y A3): plazos en días cuando la planta cuenta todos, un solo
 * nombre para «No se puede cerrar todavía», los cargos de «¿Quién lo hizo?» y «Es lo mismo» solo de
 * una confirmada. Todo sintético; los cargos son ejemplos genéricos.
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { axe } from 'vitest-axe';

import loop from '../../../../backend/resources/labels.loop.es.json';
import { LoopConfigurationView } from '@/pages/scr01/hierarchy/LoopConfiguration';
import { fill } from '@/pages/scr13/metrics/format';
import { countsEveryDay } from '@/pages/shared/businessDays';
import type { LoopConfiguration } from '@/ports/scr01Hierarchy';
import type { LoopConfiguration as StepsConfiguration } from '@/ports/scr09Classify';
import { loadObservationWords, sayObservation, text, texts } from '@/texts';
import { label } from '@/texts/labels';
import { duration } from '@/texts/duration';
import words from '@/texts/vocabulary/observation.json';

import { exampleFor } from '../../msw/handlers';
import { server } from '../../msw/server';
import { findingId, type Seen } from '../../support/measured';
import { ASSIGNEES } from '../scr13/loop_server';
import {
  need,
  one,
  part,
  ready,
  reviewing,
  withPhotos,
  scene,
  shown,
  submit,
  textarea,
  type View,
} from '../scr13/review_support';
import { API, PLANT, WAIT } from '../scr13/support';

/** Cargos de ejemplo, como los pondría un despliegue en sus ayudas privadas. */
const JOBS = ['Mantenimiento', 'Producción', 'Calidad', 'Seguridad y salud'] as const;

vi.mock('@marca/ayudas', async (original) => {
  const { helps } = await original<typeof import('@/marca/ayudas')>();
  return { helps: { ...helps, common: { ...helps.common, jobTitles: JOBS } } };
});

beforeEach(() => {
  Element.prototype.scrollIntoView = () => undefined;
});

const EVERY_DAY = { working_weekdays: [1, 2, 3, 4, 5, 6, 7], non_working_dates: [] };
const WEEK = { working_weekdays: [1, 2, 3, 4, 5], non_working_dates: [] };

describe('plazos en días cuando la planta cuenta todos (R-2)', { timeout: 60_000 }, () => {
  it('m_dias_mal_dichos: solo con los siete días y ninguna fecha excluida son «días»', () => {
    expect(countsEveryDay(EVERY_DAY)).toBe(true);
    expect(countsEveryDay({ ...EVERY_DAY, working_weekdays: [7, 6, 5, 4, 3, 2, 1] })).toBe(true);
    expect(countsEveryDay(WEEK)).toBe(false);
    expect(countsEveryDay({ ...EVERY_DAY, non_working_dates: ['2026-12-25'] })).toBe(false);
    expect(countsEveryDay({ ...EVERY_DAY, working_weekdays: [1, 1, 2, 3, 4, 5, 6] })).toBe(false);
    expect(countsEveryDay(undefined)).toBe(false);
  });

  const withCalendar = (calendar: typeof EVERY_DAY) => () => {
    server.use(
      http.get(`${API}/loop/plants/:plant/configuration`, () =>
        HttpResponse.json({
          ...(exampleFor(
            'configuration_loop_plants__plant_id__configuration_get',
          ) as StepsConfiguration),
          plant_id: PLANT,
          timezone: 'America/Bogota',
          action_deadline_default_days: 15,
          action_deadline_min_days: 1,
          action_deadline_max_days: 90,
          business_calendar: calendar,
        }),
      ),
    );
  };

  it('m_dias_habiles_de_mas: la acción dice «días» y su último día cuenta los fines de semana', async () => {
    const view = await scene({ route: reviewing(2), before: withCalendar(EVERY_DAY) });
    await ready(view, 2);
    fireEvent.click(one(view, '[data-action-type="process"]'));
    await waitFor(() => {
      expect(view.container.textContent).toContain(text('scr13_steps.action.when_calendar'));
    }, WAIT);
    fireEvent.click(one(view, '[data-days="15"]'));
    // Desde el miércoles 11 de marzo, quince días después.
    expect(part(view, 'due')?.textContent).toBe(
      fill('scr13_steps.action.due', { amount: '15 días', day: 'jueves 26 de marzo' }),
    );
    view.unmount();
    // Con lunes a viernes, como siempre: días hábiles.
    const week = await scene({ route: reviewing(2), before: withCalendar(WEEK) });
    await ready(week, 2);
    fireEvent.click(one(week, '[data-action-type="process"]'));
    fireEvent.click(await waitFor(() => one(week, '[data-days="15"]'), WAIT));
    expect(part(week, 'due')?.textContent).toContain('15 días hábiles');
    expect(week.container.textContent).toContain(text('scr13_steps.action.when'));
  });

  it('m_configuracion_habil: la configuración de la planta dice sus plazos en la unidad del calendario', () => {
    const base = exampleFor(
      'configuration_loop_plants__plant_id__configuration_get',
    ) as LoopConfiguration;
    const names = (calendar: typeof EVERY_DAY) => {
      const { container, unmount } = render(
        <LoopConfigurationView configuration={{ ...base, business_calendar: calendar }} />,
      );
      const shown = [...container.querySelectorAll('dt')].map((each) => each.textContent);
      unmount();
      return shown;
    };
    expect(names(EVERY_DAY)).toEqual(
      expect.arrayContaining([
        text('scr01_hierarchy.classification_deadline_calendar_days'),
        text('scr01_hierarchy.review_deadline_calendar_days'),
      ]),
    );
    expect(names(WEEK)).toEqual(
      expect.arrayContaining([
        text('scr01_hierarchy.classification_deadline_business_days'),
        text('scr01_hierarchy.review_deadline_business_days'),
      ]),
    );
  });
});

describe('un solo nombre: «No se puede cerrar todavía»', () => {
  /** Lo que sigue con su nombre formal, y por qué. */
  const FORMAL: Readonly<Record<string, string>> = {
    'navigation.menu.policy': 'la política de la planta',
    'scr05.policy.title': 'la política de la planta',
    'scr05.policy.link': 'la política de la planta',
    'scr05.policy.not_loaded': 'la política de la planta',
    'scr05.policy.recorded': 'la política de la planta',
    'scr01_hierarchy.unclosable_review_default_months': 'la configuración de la política',
    'scr01_hierarchy.unclosable_review_max_months': 'la configuración de la política',
    'scr09.closure.record.unclosable_state_declared': 'nombra un registro firmado del expediente',
    'label.loop_detail_code.loop_unclosable_policy_not_signed': 'la política de la planta',
    'label.loop_detail_code.loop_unclosable_policy_unavailable': 'la política de la planta',
    'label.loop_detail_code.loop_unclosable_policy_revoked': 'la política de la planta',
  };
  const OTHER_NAME = /incerrable|alternativa segura/i;

  beforeAll(loadObservationWords);
  afterEach(() => {
    sayObservation(false);
  });

  it('m_tres_nombres: quien responde no lee «incerrable» ni «sin alternativa segura»', () => {
    const own: Readonly<Record<string, string>> = words;
    const base = [
      ...Object.entries(texts),
      ...Object.entries(loop as Record<string, Record<string, string>>).flatMap(([name, values]) =>
        Object.entries(values).map(
          ([value, caption]) => [`label.${name}.${value}`, caption] as const,
        ),
      ),
    ];
    const read = base.map(([key, caption]) => [key, own[key] ?? caption] as const);
    expect(
      read
        .filter(([key, caption]) => OTHER_NAME.test(caption) && !(key in FORMAL))
        .map(([key]) => key),
    ).toEqual([]);
    sayObservation(true);
    expect(label('finding_lifecycle_state', 'unclosable')).toBe('No se puede cerrar todavía');
    expect(text('status_chip.unclosable')).toBe('No se puede cerrar todavía');
  });
});

/** La evidencia de la acción comprometida de la observación `id`. */
async function evidenceOf(view: View, id: number) {
  await ready(view, id);
  await waitFor(() => submit(view), WAIT);
  fireEvent.change(textarea(view), {
    target: { value: 'Se puso la barrera y se probó con la máquina detenida.' },
  });
}

const ACTION = {
  action_type: 'engineering',
  action_description: 'Instalar una barrera física en el acceso a la zona.',
  assignee_user_id: ASSIGNEES[0].user_id,
  deadline_days: 15,
};

describe('«¿Quién lo hizo?» con los cargos de la planta', { timeout: 60_000 }, () => {
  const job = (view: View, name: string) => one(view, `[data-job="${name}"]`);
  const posted = (view: View) =>
    view.loop.posted
      .filter((each) => each.kind === 'evidence')
      .map((each) => each.body.performed_by_role);

  it('m_cargo_con_faltas: un toque registra el cargo tal cual; lo recordado sale marcado si está en la lista', async () => {
    const view = await scene({
      route: reviewing(1),
      before: (loop) => {
        loop.assign(findingId(1), ACTION);
        loop.assign(findingId(2), ACTION);
      },
    });
    await evidenceOf(view, 1);
    const group = one(view, '[data-part="job_titles"]');
    expect([...group.querySelectorAll('button')].map((each) => each.textContent)).toEqual([
      ...JOBS,
      text('scr13_steps.evidence.other_job'),
    ]);
    expect(view.container.querySelector('input[name="performed_by_role"]')).toBeNull();
    // Sin elegir, no sale, y lo dice.
    fireEvent.click(submit(view));
    expect((await shown(view, 'missing_role')).textContent).toBe(
      text('scr13_steps.evidence.missing_job'),
    );
    fireEvent.click(job(view, 'Calidad'));
    expect(job(view, 'Calidad').getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(posted(view)).toEqual(['Calidad']);
    }, WAIT);
    expect(await axe(view.container)).toHaveNoViolations();
    // La siguiente la trae marcada.
    await view.router.navigate(`/metrics${reviewing(2)}`);
    await evidenceOf(view, 2);
    expect(job(view, 'Calidad').getAttribute('aria-pressed')).toBe('true');
  });

  it('m_otro_arrastrado: «Otro, ¿cuál?» abre el campo, obligatorio; lo escrito no se recuerda como otro', async () => {
    const view = await scene({
      route: reviewing(1),
      before: (loop) => {
        loop.assign(findingId(1), ACTION);
        loop.assign(findingId(2), ACTION);
      },
    });
    await evidenceOf(view, 1);
    fireEvent.click(job(view, 'Producción'));
    fireEvent.click(job(view, ''));
    const field = () => one(view, 'input[name="performed_by_role"]') as HTMLInputElement;
    // La opción elegida antes no pasa al campo.
    expect(field().value).toBe('');
    fireEvent.click(submit(view));
    expect((await shown(view, 'missing_role')).textContent).toBe(
      text('scr13_steps.evidence.missing_who'),
    );
    fireEvent.change(field(), { target: { value: 'Cargo sintético de prueba' } });
    fireEvent.click(submit(view));
    await waitFor(() => {
      expect(posted(view)).toEqual(['Cargo sintético de prueba']);
    }, WAIT);
    // No coincide con ninguno: en la siguiente no sale nada marcado ni escrito.
    await view.router.navigate(`/metrics${reviewing(2)}`);
    await evidenceOf(view, 2);
    expect([
      ...one(view, '[data-part="job_titles"]').querySelectorAll('[aria-pressed="true"]'),
    ]).toEqual([]);
    expect(view.container.querySelector('input[name="performed_by_role"]')).toBeNull();
  });
});

describe('«Es lo mismo», solo de una confirmada', { timeout: 60_000 }, () => {
  const near = (state: Seen['state']): readonly Seen[] => [
    { at: 470, state: 'confirmed', seconds: 10 },
    { at: 485, state, seconds: 10 },
    { at: 500, state: 'pending', seconds: 12 },
  ];

  it('m_falsa_copiada: si la de antes fue una falsa alarma o autorizada, no se ofrece', async () => {
    for (const state of ['false_alarm', 'authorized'] as const) {
      const view = await scene({ route: reviewing(2), seen: near(state) });
      await ready(view, 2);
      expect(part(view, 'same_as')).toBeNull();
      view.unmount();
    }
  });

  it('m_sin_mirar: de una confirmada se ofrece, y pide mirar las fotos antes', async () => {
    // Con fotos que mirar: sin ninguna, no se pide (`steps.test.tsx`, m_mira_sin_fotos).
    const view = await scene({
      route: reviewing(2),
      seen: near('confirmed'),
      detail: { records: [withPhotos(1)] },
    });
    await ready(view, 2);
    const offer = need(part(view, 'same_as'));
    expect(offer.textContent).toContain(text('scr13_steps.same.look'));
    expect(offer.textContent).toContain(
      fill('scr13_steps.same.before', { duration: duration(15 * 60_000) }),
    );
    expect(screen.queryAllByRole('alert')).toEqual([]);
  });
});
