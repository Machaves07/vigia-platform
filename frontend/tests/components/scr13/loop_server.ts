/**
 * El lazo sintético de una observación (A-141): acciones, evidencias, cierres y declaraciones que el
 * servidor recuerda, con las transiciones de U-04 que los pasos necesitan. Un envío puede registrarse
 * y perder su respuesta (`lost`), esperar en la red (`held`) o rechazarse (`refuse`).
 */
import { HttpResponse, http } from 'msw';

import type { ActionItem, LoopConfiguration } from '@/ports/scr09Classify';
import type { LedgerRecord } from '@/ports/scr09Closure';
import { apiError, exampleFor } from '../../msw/handlers';
import { API, PLANT, ZONE } from './support';

export const ASSIGNEES = [
  {
    user_id: '0190a1b2-0000-7000-8000-0000000000b1',
    display_name: 'Elena Sintética',
    roles: ['line_manager'],
  },
  {
    user_id: '0190a1b2-0000-7000-8000-0000000000b2',
    display_name: 'Marcos Sintético',
    roles: ['plant_manager'],
  },
] as const;

export type LostHow = 'network' | 'timeout' | 500 | 502 | 504;

export interface Trouble {
  readonly lost: { how: LostHow | null; recorded: boolean };
  readonly refuse: { code: string | null; status: number };
  readonly held: { posts: Promise<void> | null; records: Promise<void> | null };
  readonly down: { records: boolean };
}

/** Lo que le llega a la consola cuando la respuesta del servidor se pierde. */
export async function noAnswer(how: LostHow) {
  if (how === 'timeout') await new Promise(() => undefined);
  return typeof how === 'number'
    ? new HttpResponse('<html>Bad Gateway</html>', {
        status: how,
        headers: { 'content-type': 'text/html' },
      })
    : HttpResponse.error();
}

const AT = '2026-03-11T15:00:00.000Z';
const DUE = '2026-03-25T05:00:00.000Z';

export function loopServer(
  trouble: Trouble,
  options: {
    readonly organizationId: string;
    readonly user: { readonly id: string; readonly name: string };
    /** El estado del lazo que sale de la respuesta, si nada lo ha movido. */
    readonly lifecycleOf: (id: string) => string;
  },
) {
  const states = new Map<string, string>();
  const actions = new Map<string, ActionItem[]>();
  const records: LedgerRecord[] = [];
  const posted: {
    readonly kind: string;
    readonly id: string;
    readonly body: Record<string, unknown>;
  }[] = [];
  const asked = { records: 0, lastAction: 0 };
  let serial = 0;
  let untyped = false;
  /** Un solo rechazo, del próximo envío de ese paso. */
  const once = new Map<string, string>();
  const uid = () => `0190a1b2-aaaa-7000-8000-${String((serial += 1)).padStart(12, '0')}`;
  const stateOf = (id: string) => states.get(id) ?? options.lifecycleOf(id);
  const actionsOf = (id: string) => actions.get(id) ?? [];
  const who = (by: string) => ({
    user_id: by,
    display_name: by === options.user.id ? options.user.name : 'Otra persona sintética',
    role_in_use: 'coordinator_sst',
  });

  const write = (type: string, id: string, content: Record<string, unknown>) => {
    const { items } = exampleFor('list_records_ledger_records_get') as { items: LedgerRecord[] };
    const [base] = items;
    if (base === undefined) throw new Error('Falta el ejemplo del expediente.');
    records.push({
      ...base,
      record_id: uid(),
      organization_id: options.organizationId,
      plant_id: PLANT,
      scope: { plant_id: PLANT, zone_id: ZONE, node_id: null },
      record_type: type,
      chain_sequence: records.length + 1,
      received_at: AT,
      content: { subject_id: id, ...content },
    });
  };

  /** Alguien compromete una acción. */
  const assign = (id: string, body: Record<string, unknown>, by = options.user.id): ActionItem => {
    const person = ASSIGNEES.find((each) => each.user_id === body.assignee_user_id);
    const action: ActionItem = {
      action_id: uid(),
      record_id: uid(),
      action_type: String(body.action_type),
      action_description: String(body.action_description),
      expected_outcome: null,
      state: 'assigned',
      assigned_at: AT,
      due_at: DUE,
      counts_as_overdue: false,
      root_cause_analysis_id: null,
      assignee_display_name: person?.display_name ?? 'Sin nombre',
    };
    actions.set(id, [...actionsOf(id), action]);
    states.set(id, 'action_assigned');
    write('action_assigned', id, {
      ...body,
      action_id: action.action_id,
      assignee_display_name: action.assignee_display_name,
      assigned_by: who(by),
    });
    return action;
  };
  /** Alguien registra una evidencia de la acción vigente. */
  const prove = (id: string, body: Record<string, unknown>, by = options.user.id) => {
    const entry = uid();
    write('action_evidence_added', id, {
      ...body,
      action_id: actionsOf(id).at(-1)?.action_id,
      evidence_entry_id: entry,
      added_by: who(by),
      added_at: AT,
    });
    return entry;
  };
  /** Alguien firma el cierre. */
  const close = (id: string, body: Record<string, unknown>, by = options.user.id) => {
    const closure = uid();
    write('closure', id, {
      ...body,
      closure_id: closure,
      signed_at: AT,
      signer: { ...who(by), professional_license: body.professional_license },
    });
    states.set(id, 'closed');
    return closure;
  };
  const declare = (id: string, body: Record<string, unknown>, by = options.user.id) => {
    const declaration = uid();
    write('unclosable_state_declared', id, {
      ...body,
      declaration_id: declaration,
      signer: { ...who(by), professional_license: body.professional_license },
    });
    states.set(id, 'unclosable');
    return declaration;
  };

  /** Alguien registra un control temporal de la acción vigente: ni el estado ni la fecha cambian. */
  const protect = (id: string, body: Record<string, unknown>, by = options.user.id) => {
    const control = uid();
    const { photo, ...rest } = body as { readonly photo?: Record<string, unknown> | null };
    // El servidor escribe los dos a la vez: la foto queda con su control o no queda.
    const entry =
      photo == null
        ? null
        : prove(id, { description: photo.description, attachments: [photo.attachment] }, by);
    write('interim_control_recorded', id, {
      ...rest,
      ...(entry === null ? {} : { evidence_entry_id: entry }),
      action_id: actionsOf(id).at(-1)?.action_id,
      control_id: control,
      verified_by: who(by),
      verified_at: body.verified_at ?? AT,
      review_due_at: body.review_due_at ?? '2026-03-26T15:00:00.000Z',
    });
    return control;
  };

  const ACTION_ACTIVE = new Set(['action_assigned', 'overdue']);
  const steps: Readonly<
    Record<
      string,
      {
        readonly from: ReadonlySet<string>;
        readonly run: (id: string, body: Record<string, unknown>) => Record<string, unknown>;
      }
    >
  > = {
    action: {
      from: new Set(['open']),
      run: (id, body) => {
        const action = assign(id, body);
        return {
          finding_state_id: id,
          action_id: action.action_id,
          record_id: action.record_id,
          action_type: action.action_type,
          assignee_user_id: body.assignee_user_id,
          deadline_days: body.deadline_days ?? 15,
          due_at: action.due_at,
          supersedes_action_id: null,
          lifecycle_state: 'action_assigned',
          assigned_at: AT,
          time_aggregated: false,
        };
      },
    },
    evidence: {
      from: ACTION_ACTIVE,
      run: (id, body) => ({
        finding_state_id: id,
        action_id: actionsOf(id).at(-1)?.action_id,
        evidence_entry_id: prove(id, body),
        record_id: uid(),
        attachment_ids: [],
        lifecycle_state: stateOf(id),
        added_at: AT,
        performed_at: body.performed_at,
        time_aggregated: false,
      }),
    },
    closure: {
      from: ACTION_ACTIVE,
      run: (id, body) => ({
        ...(exampleFor('close_loop_findings__finding_state_id__closure_post') as object),
        finding_state_id: id,
        closure_id: close(id, body),
        signed_at: AT,
        lifecycle_state: 'closed',
      }),
    },
    reopening: {
      from: new Set(['closed', 'unclosable']),
      run: (id, body) => {
        const action = assign(id, body);
        return {
          finding_state_id: id,
          reopening_id: uid(),
          record_id: uid(),
          from_state: 'closed',
          previous_closure_id: null,
          previous_declaration_id: null,
          supersedes_action_id: null,
          reopened_at: AT,
          time_aggregated: false,
          action_id: action.action_id,
          due_at: action.due_at,
          lifecycle_state: 'action_assigned',
        };
      },
    },
    control: {
      from: ACTION_ACTIVE,
      run: (id, body) => ({
        finding_state_id: id,
        action_id: actionsOf(id).at(-1)?.action_id,
        control_id: protect(id, body),
        previous_control_id: body.previous_control_id ?? null,
        record_id: uid(),
        lifecycle_state: stateOf(id),
        due_at: DUE,
        review_due_at: '2026-03-26T15:00:00.000Z',
        verified_at: AT,
        time_aggregated: false,
      }),
    },
  };

  const post = async (kind: string, id: string, request: Request) => {
    const body = (await request.json()) as Record<string, unknown>;
    posted.push({ kind, id, body });
    const { lost, refuse, held } = trouble;
    if (held.posts !== null) await held.posts;
    if (untyped) return apiError('invalid_request', 400);
    const refused = once.get(kind);
    if (refused !== undefined) {
      once.delete(kind);
      return apiError('invalid_request', 400, { detailCode: refused });
    }
    if (refuse.code !== null)
      return apiError('invalid_request', refuse.status, { detailCode: refuse.code });
    if (lost.how !== null && !lost.recorded) return noAnswer(lost.how);
    const step = steps[kind];
    if (step === undefined) throw new Error(kind);
    if (!step.from.has(stateOf(id)))
      return apiError('conflict', 409, { detailCode: 'loop_transition_not_allowed' });
    const done = step.run(id, body);
    if (lost.how !== null) return noAnswer(lost.how);
    return HttpResponse.json(done, { status: 201 });
  };
  const ownerOf = (actionId: string) =>
    [...actions].find(([, list]) => list.some((each) => each.action_id === actionId))?.[0] ?? '';

  const handlers = [
    ...(['reopening', 'closure'] as const).map((kind) =>
      http.post(`${API}/loop/findings/:id/${kind}`, ({ params, request }) =>
        post(kind, String(params.id), request),
      ),
    ),
    http.post(`${API}/loop/findings/:id/actions`, ({ params, request }) =>
      post('action', String(params.id), request),
    ),
    http.post(`${API}/loop/actions/:action/evidence`, ({ params, request }) =>
      post('evidence', ownerOf(String(params.action)), request),
    ),
    http.post(`${API}/loop/actions/:action/interim-controls`, ({ params, request }) =>
      post('control', ownerOf(String(params.action)), request),
    ),
    http.get(`${API}/loop/findings/:id/assignees`, () =>
      HttpResponse.json({ items: ASSIGNEES, next_cursor: null }),
    ),
    http.get(`${API}/loop/plants/:plant/configuration`, () =>
      HttpResponse.json({
        ...(exampleFor(
          'configuration_loop_plants__plant_id__configuration_get',
        ) as LoopConfiguration),
        plant_id: PLANT,
        timezone: 'America/Bogota',
        action_deadline_default_days: 15,
        action_deadline_min_days: 5,
        action_deadline_max_days: 45,
        interim_control_review_default_days: 15,
        interim_control_review_max_days: 30,
        // Lunes a viernes, con un festivo el lunes 23 de marzo.
        business_calendar: { working_weekdays: [1, 2, 3, 4, 5], non_working_dates: ['2026-03-23'] },
      }),
    ),
    http.get(`${API}/ledger/records`, async ({ request }) => {
      const types = new URL(request.url).searchParams.getAll('record_type');
      if (types.length === 1 && types[0] === 'action_assigned') asked.lastAction += 1;
      else asked.records += 1;
      if (trouble.down.records) return apiError('internal_error', 500);
      const items = records.filter((record) => types.includes(record.record_type));
      if (trouble.held.records !== null) await trouble.held.records;
      return HttpResponse.json({
        items,
        next_cursor: null,
      });
    }),
  ];
  return {
    handlers,
    states,
    stateOf,
    actionsOf,
    records,
    posted,
    asked,
    assign,
    prove,
    close,
    declare,
    protect,
    /** Un 400 sin más detalle, como el de un adjunto que ya está en otra evidencia. */
    refuseUntyped: () => {
      untyped = true;
    },
    refuseOnce: (kind: string, code: string) => {
      once.set(kind, code);
    },
    /** Solo lo que se envió de este paso. */
    sentOf: (kind: string) => posted.filter((each) => each.kind === kind),
  };
}

/** Un depósito de fotos que concede cuando `wait` termina. */
export const store = (wait: Promise<void>) => {
  const cors = {
    'access-control-allow-origin': '*',
    'access-control-allow-methods': 'PUT',
    'access-control-allow-headers': 'content-type, x-amz-checksum-sha256',
  };
  return [
    http.post(`${API}/loop/actions/:action/attachments/upload-grant`, async () => {
      await wait;
      return HttpResponse.json(
        {
          attachment_id: '0190a1b2-8888-7000-8000-000000000001',
          storage_key: 'sintetico',
          upload: {
            method: 'PUT',
            url: `${API}/synthetic-store`,
            required_headers: {
              'content-type': 'image/png',
              'x-amz-checksum-sha256': 'ungWv48Bz+pBQUDeXa4iI7ADYaOWF3qctBD/YfIAFa0=',
            },
            expires_at: '2026-03-11T16:00:00.000Z',
          },
        },
        { status: 201 },
      );
    }),
    http.options(`${API}/synthetic-store`, () => new HttpResponse(null, { headers: cors })),
    http.put(`${API}/synthetic-store`, () => new HttpResponse(null, { headers: cors })),
  ];
};

/** Una acción completa, como la compromete otra persona. */
export const ACTION_BODY = {
  action_type: 'engineering',
  action_description: 'Instalar una barrera física en el acceso lateral.',
  expected_outcome: null,
  assignee_user_id: ASSIGNEES[0].user_id,
  deadline_days: 30,
};
export const EVIDENCE_BODY = {
  description: 'Se instaló la barrera y se probó con la máquina detenida.',
  performed_at: '2026-03-11T14:00:00.000Z',
  performed_by_role: 'Mantenimiento',
  verification_note: null,
  attachments: [],
};
