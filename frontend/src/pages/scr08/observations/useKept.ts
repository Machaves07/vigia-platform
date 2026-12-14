/**
 * Una lectura que, al pedir más, enseña lo último que llegó hasta que llega lo nuevo: la lista no se
 * vacía ni la página salta (A-141, «nada salta»).
 */
import { useState } from 'react';

import type { useScreenQuery } from '@/state/query';

type Query<T> = ReturnType<typeof useScreenQuery<T>>;

export function useKept<T>(query: Query<T>): Query<T> {
  const { data } = query;
  const [last, setLast] = useState(data);
  if (data !== undefined && data !== last) setLast(data);
  return data !== undefined || last === undefined || query.error !== null
    ? query
    : { ...query, data: last, status: 'success' };
}
