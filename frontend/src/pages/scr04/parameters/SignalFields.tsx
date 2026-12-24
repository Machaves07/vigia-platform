/**
 * Declaración de señales como configuración, sin pedir código ni JSON al administrador.
 *
 * Desde v1.7.0 (TASK-628, V3.2): por señal, el umbral analógico (escala 4-20 mA, unidad y «afirmada
 * si es mayor que …») y el antirrebote en segundos (se envía en milisegundos). Las reglas (9) y
 * (10) del contrato se validan en vivo antes de enviar: escala plana, umbral fuera de la escala y
 * umbral o antirrebote en una señal sin dato. El servidor vuelve a validar y su aviso prevalece.
 */
import { useState } from 'react';
import {
  PROCESS_UNITS,
  screenLabel,
  type Catalog,
  type ProcessUnit,
  type Signal,
} from '@/ports/scr04Parameters';
import { text } from '@/texts';

const MAX_SCALE = 1e12;
const MAX_HOLD_SECONDS = 60;
/** De 0 a 60 segundos con décimas como mucho (``hold_ms`` de 0 a 60 000). */
const HOLD = /^\d{1,2}(\.\d)?$/u;

export interface ThresholdDraft {
  readonly at_4_ma: string;
  readonly at_20_ma: string;
  readonly unit: ProcessUnit;
  readonly above: string;
}

export interface SignalDraft {
  readonly signal_id: string;
  readonly code: string;
  readonly description_es: string;
  readonly role: Signal['role'];
  readonly asserted_level: Signal['asserted_level'];
  readonly source: { readonly reader: string; readonly channel: number };
  readonly no_data: boolean;
  readonly threshold: ThresholdDraft | null;
  /** Antirrebote en segundos; vacío, sin antirrebote (la forma de v1.6.x). */
  readonly hold_seconds: string;
}

type Field = 'at_4_ma' | 'at_20_ma' | 'above' | 'hold_seconds';
/** ``<índice>.<campo>`` → clave del texto del problema. */
export type SignalIssues = ReadonlyMap<string, string>;

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
const string = (value: unknown) => (typeof value === 'string' ? value : '');
const numeric = (value: unknown) =>
  typeof value === 'number' && Number.isFinite(value) ? String(value) : '';

function number(value: string): number {
  return value.trim() === '' ? NaN : Number(value);
}
function inScale(value: string): boolean {
  const parsed = number(value);
  return Number.isFinite(parsed) && Math.abs(parsed) <= MAX_SCALE;
}

/** El borrador desde la versión vigente: conserva ``no_data``, el umbral y el antirrebote. */
export function signalDrafts(initial: Catalog): SignalDraft[] {
  if (!Array.isArray(initial.catalog.signals)) return [];
  return initial.catalog.signals.map((value: unknown) => {
    const signal = record(value);
    const source = record(signal.source);
    const role = signal.role;
    const threshold = record(signal.analog_threshold);
    const scale = record(threshold.scale);
    const unit = PROCESS_UNITS.find((item) => item === threshold.unit);
    const hold = signal.hold_ms;
    return {
      signal_id: string(signal.signal_id),
      code: string(signal.code),
      description_es: string(signal.description_es),
      role: role === 'energy' || role === 'guard' || role === 'start_command' ? role : 'auxiliary',
      asserted_level: signal.asserted_level === 'low' ? 'low' : 'high',
      source: {
        reader: string(source.reader),
        channel: typeof source.channel === 'number' ? source.channel : 0,
      },
      no_data: signal.no_data === true,
      threshold:
        signal.analog_threshold === undefined || signal.analog_threshold === null
          ? null
          : {
              at_4_ma: numeric(scale.at_4_ma),
              at_20_ma: numeric(scale.at_20_ma),
              unit: unit ?? 'm_per_min',
              above: numeric(threshold.asserted_above),
            },
      // eslint-disable-next-line no-restricted-syntax -- A-154: valor de un campo de formulario que se edita en segundos
      hold_seconds: typeof hold === 'number' && Number.isInteger(hold) ? String(hold / 1000) : '',
    };
  });
}

/** Las reglas (9) y (10) del contrato, por campo y antes de enviar. */
export function signalIssues(drafts: readonly SignalDraft[]): SignalIssues {
  const issues = new Map<string, string>();
  drafts.forEach((draft, index) => {
    const at = (field: Field, key: string) => {
      if (!issues.has(`${String(index)}.${field}`)) issues.set(`${String(index)}.${field}`, key);
    };
    const threshold = draft.threshold;
    if (threshold !== null) {
      if (draft.no_data) at('above', 'scr04.parameters.signal_threshold_no_data');
      if (!inScale(threshold.at_4_ma)) at('at_4_ma', 'scr04.parameters.process_scale_number');
      if (!inScale(threshold.at_20_ma)) at('at_20_ma', 'scr04.parameters.process_scale_number');
      else if (number(threshold.at_4_ma) === number(threshold.at_20_ma))
        at('at_20_ma', 'scr04.parameters.signal_scale_flat');
      const low = Math.min(number(threshold.at_4_ma), number(threshold.at_20_ma));
      const high = Math.max(number(threshold.at_4_ma), number(threshold.at_20_ma));
      const above = number(threshold.above);
      if (!inScale(threshold.above)) at('above', 'scr04.parameters.signal_threshold_number');
      else if (!(low < above && above < high))
        at('above', 'scr04.parameters.signal_threshold_outside');
    }
    if (draft.hold_seconds.trim() !== '') {
      if (draft.no_data) at('hold_seconds', 'scr04.parameters.signal_hold_no_data');
      else if (
        !HOLD.test(draft.hold_seconds.trim()) ||
        number(draft.hold_seconds) > MAX_HOLD_SECONDS
      )
        at('hold_seconds', 'scr04.parameters.signal_hold_range');
    }
  });
  return issues;
}

/** Las ``SignalDeclaration`` del cuerpo de ``PUT /zones/{zone_id}/signals``. */
export function signalsBody(drafts: readonly SignalDraft[]): Signal[] {
  return drafts.map((draft) => {
    const signal: Signal = {
      signal_id: draft.signal_id,
      code: draft.code,
      description_es: draft.description_es,
      role: draft.role,
      // Con umbral, la señal está afirmada por encima del valor: siempre nivel alto (regla 9).
      asserted_level: draft.threshold === null ? draft.asserted_level : 'high',
      source: { reader: draft.source.reader, channel: draft.source.channel },
    };
    if (draft.no_data) signal.no_data = true;
    if (draft.threshold !== null)
      signal.analog_threshold = {
        scale: {
          at_4_ma: number(draft.threshold.at_4_ma),
          at_20_ma: number(draft.threshold.at_20_ma),
        },
        unit: draft.threshold.unit,
        asserted_above: number(draft.threshold.above),
      };
    if (draft.hold_seconds.trim() !== '')
      signal.hold_ms = Math.round(number(draft.hold_seconds) * 1000);
    return signal;
  });
}

const NEW_THRESHOLD: ThresholdDraft = { at_4_ma: '0', at_20_ma: '', unit: 'm_per_min', above: '' };

export function SignalFields({
  signals,
  onChange,
  showAll = false,
}: {
  readonly signals: readonly SignalDraft[];
  readonly onChange: (signals: SignalDraft[]) => void;
  /** Tras un intento de envío, todos los problemas; antes, solo los de lo ya tocado. */
  readonly showAll?: boolean;
}) {
  const [touched, setTouched] = useState<ReadonlySet<string>>(() => new Set());
  const issues = signalIssues(signals);
  const issueOf = (key: string) => (showAll || touched.has(key) ? issues.get(key) : undefined);
  const set = (index: number, change: Partial<SignalDraft>, fields: readonly Field[] = []) => {
    if (fields.length > 0)
      setTouched((previous) => {
        const next = new Set(previous);
        for (const field of fields) next.add(`${String(index)}.${field}`);
        return next;
      });
    onChange(signals.map((item, position) => (position === index ? { ...item, ...change } : item)));
  };
  const issueNode = (key: string) => {
    const issue = issueOf(key);
    return issue === undefined ? null : (
      <span id={`signal-${key}-issue`} data-part="signal_issue" data-text-key={issue}>
        {text(issue)}
      </span>
    );
  };
  const described = (key: string) =>
    issueOf(key) === undefined
      ? {}
      : { 'aria-invalid': true, 'aria-describedby': `signal-${key}-issue` };
  return (
    <>
      {signals.map((signal, index) => {
        const key = (field: Field) => `${String(index)}.${field}`;
        const threshold = signal.threshold;
        const setThreshold = (change: Partial<ThresholdDraft>, field: Field) => {
          if (threshold === null) return;
          set(index, { threshold: { ...threshold, ...change } }, [field]);
        };
        return (
          <fieldset key={index} data-part="signal">
            <legend>{`${text('scr04.parameters.signals')} ${String(index + 1)}`}</legend>
            {(['signal_id', 'code', 'description_es'] as const).map((field) => (
              <label key={field}>
                {text(`scr04.parameters.${field}`)}
                <input
                  value={signal[field]}
                  onChange={(event) => {
                    set(index, { [field]: event.target.value });
                  }}
                />
              </label>
            ))}
            <label>
              {text('scr04.parameters.signal_role')}
              <select
                value={signal.role}
                onChange={(event) => {
                  set(index, { role: event.target.value as Signal['role'] });
                }}
              >
                {(['energy', 'guard', 'start_command', 'auxiliary'] as const).map((role) => (
                  <option key={role} value={role}>
                    {screenLabel('signal_role', role)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {text('scr04.parameters.asserted_level')}
              <select
                value={threshold === null ? signal.asserted_level : 'high'}
                disabled={threshold !== null}
                onChange={(event) => {
                  set(index, { asserted_level: event.target.value as Signal['asserted_level'] });
                }}
              >
                {(['high', 'low'] as const).map((level) => (
                  <option key={level} value={level}>
                    {screenLabel('signal_level', level)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {text('scr04.parameters.reader')}
              <input
                value={signal.source.reader}
                onChange={(event) => {
                  set(index, { source: { ...signal.source, reader: event.target.value } });
                }}
              />
            </label>
            <label>
              {text('scr04.parameters.channel')}
              <input
                type="number"
                value={signal.source.channel}
                onChange={(event) => {
                  set(index, { source: { ...signal.source, channel: Number(event.target.value) } });
                }}
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={signal.no_data}
                onChange={(event) => {
                  set(index, { no_data: event.target.checked }, ['above', 'hold_seconds']);
                }}
              />
              {text('scr04.parameters.signal_no_data')}
            </label>
            <label>
              <input
                type="checkbox"
                checked={threshold !== null}
                onChange={(event) => {
                  // En una señal sin dato el aviso de la regla (10) sale en el acto.
                  set(
                    index,
                    { threshold: event.target.checked ? NEW_THRESHOLD : null },
                    signal.no_data ? ['above'] : [],
                  );
                }}
              />
              {text('scr04.parameters.signal_threshold')}
            </label>
            {threshold === null ? null : (
              <fieldset data-part="signal_threshold">
                <legend>{text('scr04.parameters.signal_threshold')}</legend>
                <label>
                  {text('scr04.parameters.process_at_4_ma')}
                  <input
                    type="number"
                    step="any"
                    value={threshold.at_4_ma}
                    {...described(key('at_4_ma'))}
                    onChange={(event) => {
                      setThreshold({ at_4_ma: event.target.value }, 'at_4_ma');
                    }}
                  />
                </label>
                {issueNode(key('at_4_ma'))}
                <label>
                  {text('scr04.parameters.process_at_20_ma')}
                  <input
                    type="number"
                    step="any"
                    value={threshold.at_20_ma}
                    {...described(key('at_20_ma'))}
                    onChange={(event) => {
                      setThreshold({ at_20_ma: event.target.value }, 'at_20_ma');
                    }}
                  />
                </label>
                {issueNode(key('at_20_ma'))}
                <label>
                  {text('scr04.parameters.process_unit')}
                  <select
                    value={threshold.unit}
                    onChange={(event) => {
                      set(index, {
                        threshold: { ...threshold, unit: event.target.value as ProcessUnit },
                      });
                    }}
                  >
                    {PROCESS_UNITS.map((unit) => (
                      <option key={unit} value={unit}>
                        {screenLabel('process_unit', unit)}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  {text('scr04.parameters.signal_asserted_above')}
                  <input
                    type="number"
                    step="any"
                    value={threshold.above}
                    {...described(key('above'))}
                    onChange={(event) => {
                      setThreshold({ above: event.target.value }, 'above');
                    }}
                  />
                </label>
                {issueNode(key('above'))}
              </fieldset>
            )}
            <label>
              {text('scr04.parameters.signal_hold_seconds')}
              <input
                type="number"
                step="0.1"
                min={0}
                max={MAX_HOLD_SECONDS}
                value={signal.hold_seconds}
                {...described(key('hold_seconds'))}
                onChange={(event) => {
                  set(index, { hold_seconds: event.target.value }, ['hold_seconds']);
                }}
              />
            </label>
            {issueNode(key('hold_seconds'))}
            <button
              type="button"
              onClick={() => {
                onChange(signals.filter((_, position) => position !== index));
                setTouched(new Set());
              }}
            >
              {text('scr04.parameters.remove_signal')}
            </button>
          </fieldset>
        );
      })}
      <button
        type="button"
        onClick={() => {
          onChange([
            ...signals,
            {
              signal_id: '',
              code: '',
              description_es: '',
              role: 'auxiliary',
              asserted_level: 'high',
              source: { reader: '', channel: 0 },
              no_data: false,
              threshold: null,
              hold_seconds: '',
            },
          ]);
        }}
      >
        {text('scr04.parameters.add_signal')}
      </button>
    </>
  );
}
