/**
 * A-154, E6 · La exposición de la consola es el tiempo en zona de la serie, en un solo punto
 * (`@/pages/shared/inZone`): la cifra de cada observación, sus notas, las marcas del periodo, el
 * porcentaje, el ensayo (A-152) y la zona unipersonal (R-EXP-9), en la revisión, en las listas de
 * SCR-08, en la foto y en el contrato del detalle. Todo sintético.
 */
import { render } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import { EpisodePhotoPanel } from '@/components/EpisodePhotoPanel/EpisodePhotoPanel';
import { ContractPart } from '@/pages/scr08/detail/DetailView';
import { ObservationRow } from '@/pages/scr08/observations/ObservationRow';
import { figureOfRow, seenOfRow } from '@/pages/scr08/observations/rows';
import { fill, percent } from '@/pages/scr13/metrics/format';
import { InZoneCard, RatioCard } from '@/pages/scr13/metrics/InZoneCards';
import { Facts } from '@/pages/scr13/metrics/review/Facts';
import {
  figureOf,
  inZoneMarks,
  inZoneValue,
  ratioValue,
  TRIAL,
  trialText,
  type InZone,
} from '@/pages/shared/inZone';
import { text } from '@/texts';
import { duration } from '@/texts/duration';
import { label } from '@/texts/labels';

import { measuredDay, measuredZone } from '../support/measured';
import { validFinding } from './scr08/detail_support';

const ZONE = '0190a1b2-0000-7000-8000-0000000000e6';
/** El caso de prueba sintético: 38 200 ms en zona, 26 900 ms vistos con la máquina en marcha. */
const CASE = { at: 973, state: 'confirmed', seconds: 26.9, inZoneMs: 38_200 } as const;
const SAID = duration(38_200);
const SEEN = duration(26_900);

const figures = (changes: Partial<InZone> = {}): InZone => ({
  status: 'computed',
  in_progress: false,
  confirmed_ms: 30_000,
  pending_ms: 8_200,
  controlled_ms: 12_000,
  counted_ms: 38_200,
  observable_ms: 600_000,
  ratio: 38_200 / 600_000,
  trial_ms: null,
  ...changes,
});

const part = (container: ParentNode, name: string) =>
  container.querySelector<HTMLElement>(`[data-part="${name}"]`);

describe('la cifra de una observación (R-EXP-8, D5, D7)', () => {
  it('m_lista_con_visto: es su tiempo en zona, nunca lo visto en marcha', () => {
    expect(figureOf({ time_in_zone_ms: 38_200, counted_status: 'counts' }, false)).toEqual({
      ms: 38_200,
      value: SAID,
      notes: [],
    });
  });

  it('dice por qué no suma entera: compartido, sin cobertura, controlado, no suma, ensayo, sin señal', () => {
    const notes = (observed: Parameters<typeof figureOf>[0]) => figureOf(observed, false).notes;
    expect(notes({ time_in_zone_ms: 38_200, counted_status: 'counts', shared_ms: 4_000 })).toEqual([
      fill('common.in_zone.note.shared', { duration: duration(4_000) }),
    ]);
    expect(
      notes({
        time_in_zone_ms: 38_200,
        counted_status: 'counts',
        uncovered_ms: 2_000,
        shared_ms: 0,
      }),
    ).toEqual([fill('common.in_zone.note.uncovered', { duration: duration(2_000) })]);
    expect(notes({ time_in_zone_ms: 1, counted_status: 'controlled' })).toEqual([
      text('common.in_zone.note.controlled'),
    ]);
    expect(notes({ time_in_zone_ms: 1, counted_status: 'not_counted_standard' })).toEqual([
      text('common.in_zone.note.not_counted'),
    ]);
    expect(notes({ time_in_zone_ms: 1, counted_status: 'not_counted_state' })).toEqual([
      text('common.in_zone.note.not_counted'),
    ]);
    expect(notes({ time_in_zone_ms: 1, counted_status: 'trial' })).toEqual([
      text('common.in_zone.trial_plain'),
    ]);
    expect(notes({ time_in_zone_ms: 1, counted_status: 'not_computable' })).toEqual([
      text('common.in_zone.note.no_signal'),
    ]);
  });

  it('aproximada lleva «≈»; sin cifra del servidor, «Sin dato», nunca 0', () => {
    expect(figureOf({ time_in_zone_ms: 38_200, time_in_zone_approximate: true }, false).value).toBe(
      fill('common.in_zone.approximate', { duration: SAID }),
    );
    expect(figureOf({ time_in_zone_ms: null }, false)).toEqual({
      ms: null,
      value: text('common.in_zone.no_figure'),
      notes: [],
    });
  });

  it('m_unipersonal_con_cifra: en una zona unipersonal no hay ninguna cifra por observación', () => {
    expect(figureOf({ time_in_zone_ms: 38_200, counted_status: 'counts' }, true)).toEqual({
      ms: null,
      value: null,
      notes: [],
    });
  });
});

describe('la exposición de un periodo (R-EXP-7, R-EXP-10, D8, D9, D11)', () => {
  it('m_no_calculable_cero: sin señal dura, «No calculable»; sin insumo o sin la exposición, «Sin dato»', () => {
    const none = figures({ status: 'not_computable', counted_ms: null, ratio: null });
    expect(inZoneValue(none)).toBe(label('in_zone_status', 'not_computable'));
    expect(inZoneValue(none)).not.toBe(duration(0));
    expect(ratioValue(none)).toBeNull();
    expect(inZoneValue(figures({ status: 'unavailable', counted_ms: null }))).toBe(
      label('in_zone_status', 'unavailable'),
    );
    expect(inZoneValue(undefined)).toBe(label('in_zone_status', 'unavailable'));
    // Un 0 calculado sí es 0.
    expect(inZoneValue(figures({ counted_ms: 0 }))).toBe(duration(0));
  });

  it('m_marca_en_curso · m_marcas_contradictorias: «en curso, hasta ahora» o «parcial», nunca las dos', () => {
    expect(inZoneMarks(figures({ in_progress: true }))).toEqual([
      text('common.in_zone.in_progress'),
    ]);
    expect(inZoneMarks(figures({ status: 'partial' }))).toEqual([text('common.in_zone.partial')]);
    expect(inZoneMarks(figures({ status: 'partial', in_progress: true }))).toEqual([
      text('common.in_zone.in_progress'),
    ]);
    expect(inZoneMarks(figures({ status: 'not_computable', counted_ms: null }))).toEqual([]);
  });

  it('m_suma_de_zonas · m_porcentaje_exacto_entre_zonas: varias zonas, «suma de las zonas» y «hasta»', () => {
    expect(inZoneMarks(figures(), 2)).toEqual([text('common.in_zone.zones_sum')]);
    expect(ratioValue(figures(), 2)).toBe(
      fill('common.in_zone.up_to', { percent: percent(38_200 / 600_000) }),
    );
    expect(ratioValue(figures())).toBe(percent(38_200 / 600_000));
  });

  it('m_porcentaje_sobre_marcha: el porcentaje es el del servidor sobre lo observable', () => {
    const view = render(<RatioCard inZone={figures({ ratio: 0.25 })} />);
    expect(view.container.querySelector('p + p')?.textContent).toBe(percent(0.25));
    expect(part(view.container, 'ratio_hint')?.textContent).toContain(
      text('common.in_zone.ratio_hint'),
    );
  });

  it('m_controlado_suma: la tarjeta suma confirmado y por revisar; el controlado va aparte, sin sumar', () => {
    const view = render(<InZoneCard inZone={figures()} seenMs={26_900} />);
    expect(view.container.querySelector('p + p')?.textContent).toBe(SAID);
    const parts = [
      ...(part(view.container, 'in_zone_breakdown')?.querySelectorAll<HTMLElement>('li') ?? []),
    ];
    expect(parts.map((each) => each.dataset.state)).toEqual(['confirmed', 'pending', 'controlled']);
    expect(parts[2]?.textContent).toBe(
      `${fill('scr13_day.excluded', { state: label('minute_state', 'controlled') })} ${duration(12_000)}`,
    );
    expect(
      [...(part(view.container, 'in_zone_segments')?.children ?? [])].map(
        (each) => (each as HTMLElement).dataset.state,
      ),
    ).toEqual(['confirmed', 'pending']);
    expect(part(view.container, 'seen_running')?.textContent).toBe(
      fill('common.in_zone.seen_running', { duration: SEEN }),
    );
  });
});

describe('el ensayo (A-152), en un solo punto', () => {
  it('m_ensayo_sin_marca: con su cifra y la marca «Ensayo, no cuenta»; sin nada, no se dice', () => {
    expect(TRIAL.withFigures).toBe(true);
    expect(trialText(30_000)).toBe(fill('common.in_zone.trial', { duration: duration(30_000) }));
    expect(trialText(0)).toBeNull();
    expect(trialText(null)).toBeNull();
    const view = render(<InZoneCard inZone={figures({ trial_ms: 30_000 })} />);
    const trial = part(view.container, 'in_zone_trial');
    expect(trial?.querySelector('[data-part="trial"]')?.textContent).toBe(text('common.trial'));
    expect(trial?.textContent).toContain(duration(30_000));
    // m_ensayo_suma: la cifra principal sigue siendo la que suma.
    expect(view.container.querySelector('p + p')?.textContent).toBe(SAID);
  });
});

describe('la revisión (SCR-13): «Exposición» es el tiempo en zona', () => {
  const entry = (single = false) => {
    const day = measuredDay({ seen: [CASE], single });
    return {
      zone: measuredZone(ZONE, day, {
        single_occupancy: single,
        aggregation_minutes: single ? 60 : 1,
      }),
      day,
      name: 'Zona sintética',
    };
  };
  const fact = (container: ParentNode, name: string) =>
    container.querySelector(`[data-fact="${name}"] dd`)?.textContent;

  it('m_revision_con_visto: 38,2 s como exposición; 26,9 s como «Visto en marcha», aparte', () => {
    const view = render(<Facts entry={entry()} index={0} />);
    expect(view.container.querySelector('[data-fact="exposure"] dt')?.textContent).toBe(
      text('common.in_zone.title'),
    );
    expect(fact(view.container, 'exposure')).toBe(SAID);
    expect(fact(view.container, 'seen')).toBe(SEEN);
  });

  it('en una zona unipersonal, ninguna de las dos', () => {
    const view = render(<Facts entry={entry(true)} index={0} />);
    expect(fact(view.container, 'exposure')).toBeUndefined();
    expect(fact(view.container, 'seen')).toBeUndefined();
  });
});

describe('las listas de SCR-08', () => {
  const item = (changes: Record<string, unknown> = {}) => ({
    finding_state_id: '0190a1b2-2222-7000-8000-0000000000e6',
    subject_kind: 'finding',
    plant_id: ZONE,
    zone_id: ZONE,
    occurred_at: '2026-03-10T21:13:00.000Z',
    time_aggregated: false,
    aggregation_window_minutes: null,
    exposure_ms: 26_900,
    time_in_zone_ms: 38_200,
    time_in_zone_approximate: false,
    counted_ms: 38_200,
    controlled_ms: 0,
    counted_status: 'counts' as const,
    uncovered_ms: 0,
    shared_ms: 0,
    ...changes,
  });
  const row = (observed: ReturnType<typeof item>) =>
    render(
      <MemoryRouter>
        <ObservationRow
          id="fila"
          day="2026-03-10"
          time="16:13"
          zoneName="Zona sintética"
          showZone={false}
          figure={figureOfRow(observed)}
          seenMs={seenOfRow(observed)}
          longest={38_200}
          note={null}
          action="Ver"
          to="/"
          returned={false}
          onOpen={() => undefined}
        />
      </MemoryRouter>,
    );

  it('m_scr08_con_visto: la fila dice 38,2 s en zona y 26,9 s visto en marcha, aparte', () => {
    const view = row(item());
    expect(part(view.container, 'in_zone')?.textContent).toBe(SAID);
    expect(part(view.container, 'seen_running')?.textContent).toContain(
      fill('scr08_lists.seen_running_value', { duration: SEEN }),
    );
  });

  it('m_unipersonal_con_cifra: en una zona unipersonal, ninguna cifra por observación', () => {
    const view = row(item({ time_aggregated: true, aggregation_window_minutes: 60 }));
    expect(part(view.container, 'in_zone')).toBeNull();
    expect(part(view.container, 'seen_running')).toBeNull();
    expect(part(view.container, 'single')?.textContent).toBe(text('scr08_lists.single'));
    expect(view.container.textContent).not.toContain(SAID);
    expect(view.container.textContent).not.toContain(SEEN);
  });
});

describe('la foto y el contrato del detalle, en una zona unipersonal (seguimiento de E7)', () => {
  const photo = {
    frame_at: '2026-03-10T21:13:02.000Z',
    started_at: '2026-03-10T21:13:00.000Z',
    ended_at: '2026-03-10T21:14:08.000Z',
    received_at: '2026-03-10T21:14:10.000Z',
    camera_id: null,
    camera_code: 'CAM-SINT',
    classified_as: 'finding',
    family: 'dwell',
    standard: { version: 1, title_es: 'Estándar sintético' },
    max_confidence: 0.9,
    has_image: false,
    image_absent_reason: null,
  };
  const panel = (single: boolean) =>
    render(
      <EpisodePhotoPanel
        mode="finding"
        photo={photo}
        segment={1}
        durationMs={68_200}
        conditionMs={19_900}
        single={single}
        instant={(value) => value}
        media={null}
      />,
    );

  it('m_foto_unipersonal_con_cifra: la foto no da las duraciones del tramo', () => {
    const shared = panel(false);
    expect(part(shared.container, 'fact_condition_duration')).not.toBeNull();
    shared.unmount();
    const view = panel(true);
    expect(part(view.container, 'fact_condition_duration')).toBeNull();
    expect(part(view.container, 'fact_duration')).toBeNull();
    expect(part(view.container, 'fact_single_occupancy')).not.toBeNull();
    expect(view.container.textContent).not.toContain(duration(19_900));
    expect(view.container.textContent).not.toContain(duration(68_200));
  });

  it('m_contrato_unipersonal_con_cifra: el contrato del tramo tampoco', () => {
    const record = { record_id: 'r', ok: true, finding: validFinding() } as const;
    const shared = render(
      <ContractPart
        record={record}
        receivedAt={photo.received_at}
        timeZone="UTC"
        aggregated={false}
      />,
    );
    expect(shared.container.textContent).toContain(text('scr08.detail.condition_duration'));
    shared.unmount();
    const view = render(
      <ContractPart record={record} receivedAt={photo.received_at} timeZone="UTC" aggregated />,
    );
    expect(view.container.textContent).not.toContain(text('scr08.detail.condition_duration'));
    expect(view.container.textContent).not.toContain(text('scr08.detail.record_duration'));
    expect(part(view.container, 'contract_single')?.textContent).toBe(
      text('scr08.detail.time_in_zone_single'),
    );
  });
});
