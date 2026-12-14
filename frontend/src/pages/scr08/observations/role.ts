import type { Finding } from '@/ports/scr08Findings';
import { text } from '@/texts';
import { hasLabel, label } from '@/texts/labels';

/**
 * Quién responde de la acción, por su cargo. El nombre está en la observación, cuya lectura se audita:
 * estas listas no dejan rastro y no nombran a nadie (BR-LAZ-09).
 */
export function roleOf(action: NonNullable<Finding['action']>): string {
  const role = action.assignee_role;
  return role !== null && hasLabel('role', role)
    ? label('role', role)
    : text('scr08_lists.no_role');
}
