/**
 * Registros del lazo que ofrece cada estado del hallazgo (VIG-363, BR-APP-43). No es una regla
 * propia de la interfaz: es la tabla de transiciones de U-04 (§4.1) leída por los registros del
 * lazo que escribe cada una, y `tests/components/scr09/loop_access.test.tsx` la contrasta por
 * igualdad con la sección `lifecycle` de `backend/openapi/u05-fixtures.json`:
 *
 * - `action`: comprometer la acción (T07, registro `action_assigned` sin reapertura ni revisión);
 * - `closure`: evidencia y cierre firmado (T09, `closure`);
 * - `unclosable`: declarar el hallazgo incerrable (T10, `unclosable_state_declared`);
 * - `unclosable_review`: revisar la declaración en su fecha (T11 y T12, `unclosable_review`);
 * - `reopening`: reabrir (T13 y T14, `reopening`).
 *
 * Las clasificaciones (T03, T04 y T15 a T20) no son registros del lazo: se ofrecen en el detalle y
 * en «Clasificación del hallazgo», con su aviso de reclasificación (VIG-359).
 *
 * `controlled_risk` (TASK-619) no admite ningún registro del lazo: es «Riesgo controlado» sin plan
 * de acción, y de él solo sale el anexo de un tramo tardío (T21), que escribe el nodo.
 */
export type LoopAccess = 'action' | 'closure' | 'unclosable' | 'unclosable_review' | 'reopening';

export const LOOP_ACCESS: Readonly<Record<string, readonly LoopAccess[]>> = {
  received: [],
  in_review: [],
  discarded: [],
  open: ['action', 'unclosable'],
  action_assigned: ['closure', 'unclosable'],
  overdue: ['closure', 'unclosable'],
  suspended_by_reclassification: [],
  closed: ['reopening'],
  unclosable: ['unclosable_review', 'reopening'],
  controlled_risk: [],
};

/**
 * Los registros que admite el estado; ninguno si el estado no está en la lista cerrada. Cuál es la
 * acción principal de cada estado lo decide el panel «Siguiente paso» (`nextStep`, VIG-365).
 */
export function loopAccess(state: string): readonly LoopAccess[] {
  return Object.hasOwn(LOOP_ACCESS, state) ? (LOOP_ACCESS[state] ?? []) : [];
}

/** El cierre firmado vigente: quién lo firmó, cuándo y con qué credencial (VIG-365). */
export interface ClosureSignature {
  readonly signedAt: string | null;
  readonly signer: string | null;
  readonly license: string | null;
}

/**
 * El último cierre firmado del expediente del hallazgo, en el orden de la cadena; `null` sin
 * cierre. Solo se eligen los campos que la franja muestra.
 */
export function closureSignature(records: readonly RecordLike[]): ClosureSignature | null {
  const closures = [...records]
    .filter((record) => record.record_type === 'closure')
    .sort((a, b) => a.chain_sequence - b.chain_sequence);
  const last = closures.at(-1);
  if (last === undefined) return null;
  const signer = field(last.content, 'signer');
  const name = field(signer, 'display_name');
  const license = field(signer, 'professional_license');
  const signedAt = field(last.content, 'signed_at');
  return {
    signedAt: typeof signedAt === 'string' ? signedAt : null,
    signer: typeof name === 'string' ? name : null,
    license: typeof license === 'string' ? license : null,
  };
}

/** La revisión comprometida de un incerrable: fecha vigente y medida compensatoria declarada. */
export interface UnclosableCommitment {
  readonly reviewDueAt: string;
  readonly compensatoryMeasure: string;
}

interface RecordLike {
  readonly record_type: string;
  readonly chain_sequence: number;
  readonly content: unknown;
}

function field(content: unknown, name: string): unknown {
  return content !== null && typeof content === 'object' && !Array.isArray(content)
    ? (content as Record<string, unknown>)[name]
    : undefined;
}

/**
 * Lo que el expediente del hallazgo dice de su última declaración de incerrable, en el orden de la
 * cadena: la fecha de revisión que declaró, o la de su última renovación, y su medida
 * compensatoria. `null` sin declaración.
 */
export function unclosableCommitment(records: readonly RecordLike[]): UnclosableCommitment | null {
  let declared: string | null = null;
  let reviewDueAt = '';
  let compensatoryMeasure = '';
  for (const record of [...records].sort((a, b) => a.chain_sequence - b.chain_sequence)) {
    const declaration = field(record.content, 'declaration_id');
    if (typeof declaration !== 'string') continue;
    if (record.record_type === 'unclosable_state_declared') {
      const due = field(record.content, 'review_due_at');
      const measure = field(record.content, 'compensatory_measure');
      const complete = typeof due === 'string' && typeof measure === 'string';
      declared = complete ? declaration : null;
      reviewDueAt = complete ? due : '';
      compensatoryMeasure = complete ? measure : '';
    } else if (
      record.record_type === 'unclosable_review' &&
      declared === declaration &&
      field(record.content, 'outcome') === 'renewed'
    ) {
      const due = field(record.content, 'new_review_due_at');
      if (typeof due === 'string') reviewDueAt = due;
    }
  }
  return declared === null ? null : { reviewDueAt, compensatoryMeasure };
}
