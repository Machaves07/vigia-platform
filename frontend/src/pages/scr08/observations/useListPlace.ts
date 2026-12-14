/** El sitio de la lista y cómo se abre una observación desde ella. */
import type { MouseEvent } from 'react';
import { useLocation, useNavigate, useSearchParams } from 'react-router';

import { readListPlace, writeListPlace, type ListPlace } from './location';

export function useListPlace<T extends string>(tabs: readonly T[]) {
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const place = readListPlace(params, tabs);
  const pathOf = (next: Partial<ListPlace<T>>) => {
    const search = writeListPlace({ ...place, ...next });
    return search === '' ? pathname : `${pathname}?${search}`;
  };
  return {
    place,
    /** Lo que hay que saber para volver a esta misma lista. */
    view: (tab: T, open = place.open) => writeListPlace({ ...place, tab, open, observation: null }),
    /** Cambiar de pestaña, de zona o de día no entra en el historial ni mueve la página. */
    go: (next: Partial<ListPlace<T>>) => {
      void navigate(pathOf({ observation: null, ...next }), {
        replace: true,
        preventScrollReset: true,
      });
    },
    /** La dirección se queda con la observación: «atrás» vuelve a esta misma fila. */
    open: (
      event: MouseEvent<HTMLAnchorElement>,
      observation: string,
      tab: T,
      to: string,
      state: unknown,
    ) => {
      // Abrir en otra pestaña sigue siendo del navegador.
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      void navigate(pathOf({ tab, observation }), { replace: true, preventScrollReset: true });
      void navigate(to, { state });
    },
  };
}
