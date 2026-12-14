/**
 * Memoria de trabajo de la sesión: lo que una pantalla quiere conservar aunque se desmonte (una
 * respuesta a medio escribir, un envío en vuelo). Vive en memoria, nunca en el almacenamiento del
 * navegador (BR-APP-19), y se vacía al cerrar sesión o al cambiar la persona, la organización o la
 * concesión. Una sesión bloqueada conserva a su persona, así que al reautenticar sigue todo.
 *
 * Moverse por la aplicación no pierde nada, pero recargar o cerrar la pestaña sí. Quien guarda algo que
 * costó escribir dice cuándo lo hay (`unsaved`) y, mientras lo haya, el navegador avisa en cualquier
 * pantalla (BR-APP-20).
 */
import { useSyncExternalStore } from 'react';

import type { UiSession } from './reducer';
import { useSession } from './SessionProvider';
import type { SessionStore } from './store';

interface Memory {
  owner: string | null;
  values: Map<string, unknown>;
  /** Por valor, si tiene algo que se perdería al recargar. */
  readonly unsaved: Map<string, (value: unknown) => boolean>;
  readonly beforeUnload: (event: BeforeUnloadEvent) => void;
  readonly listeners: Set<() => void>;
  readonly subscribe: (listener: () => void) => () => void;
}

/** Escucha solo mientras hay algo que perder: un oyente fijo estorba a la caché de páginas. */
function warn(memory: Memory): void {
  const some = [...memory.unsaved].some(
    ([name, has]) => memory.values.has(name) && has(memory.values.get(name)),
  );
  if (some) window.addEventListener('beforeunload', memory.beforeUnload);
  else window.removeEventListener('beforeunload', memory.beforeUnload);
}

const memories = new WeakMap<SessionStore, Memory>();

function ownerOf({ principal }: UiSession): string | null {
  return principal === null
    ? null
    : JSON.stringify([
        principal.user_id,
        principal.organization.organization_id,
        principal.concession_id,
      ]);
}

function memoryOf(store: SessionStore): Memory {
  const known = memories.get(store);
  if (known !== undefined) return known;
  const listeners = new Set<() => void>();
  const memory: Memory = {
    owner: ownerOf(store.getSnapshot()),
    values: new Map(),
    unsaved: new Map(),
    beforeUnload: (event) => {
      event.preventDefault();
    },
    listeners,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
  memories.set(store, memory);
  // Mientras viva el almacén, haya o no una pantalla mirando.
  store.subscribe(() => {
    const owner = ownerOf(store.getSnapshot());
    if (owner === memory.owner) return;
    memory.owner = owner;
    memory.values = new Map();
    warn(memory);
    for (const listener of listeners) listener();
  });
  return memory;
}

export interface SessionMemory<T> {
  readonly value: T;
  /** Cambia el valor; si entretanto cambió la persona, no hace nada: ya no es suyo. */
  readonly update: (change: (last: T) => T) => void;
}

/**
 * El valor `name` de la memoria de la sesión. `initial` es siempre la misma referencia; `unsaved` dice
 * si un valor tiene algo que se perdería al recargar.
 */
export function useSessionMemory<T>(
  name: string,
  initial: T,
  unsaved?: (value: T) => boolean,
): SessionMemory<T> {
  const store = useSession();
  const memory = memoryOf(store);
  const { owner } = memory;
  const read = () => (memory.values.has(name) ? (memory.values.get(name) as T) : initial);
  return {
    value: useSyncExternalStore(memory.subscribe, read, read),
    update: (change) => {
      if (memory.owner !== owner) return;
      memory.values.set(name, change(read()));
      if (unsaved !== undefined) memory.unsaved.set(name, unsaved as (value: unknown) => boolean);
      warn(memory);
      for (const listener of memory.listeners) listener();
    },
  };
}
