/** El alcance de la sesión, que separa en la caché lo que cada una puede leer. */
import type { useUiSession } from '@/state/session';

type Principal = ReturnType<typeof useUiSession>['principal'];

export function scopeOf(principal: Principal): string {
  return `${principal?.organization.organization_id ?? 'none'}:${
    principal?.assignments
      .map((a) => `${a.scope_level}:${a.scope_id}`)
      .sort()
      .join(',') ?? ''
  }`;
}
