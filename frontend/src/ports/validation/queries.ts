/**
 * Los espejos compilados de las consultas. Ningún puerto los usa al leer: aquí, aparte, no se
 * descargan con los de los cuerpos.
 */
import { queries, type QueryOperationId } from '@/client/validators.js';

import { run, type ValidationResult } from '.';

export type { QueryOperationId } from '@/client/validators.js';

/** Valida los parámetros de consulta que un puerto va a enviar a `operationId`. */
export function validateQuery(operationId: QueryOperationId, query: unknown): ValidationResult {
  return run(queries[operationId], query);
}
