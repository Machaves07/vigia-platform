/**
 * El título de una pantalla del coordinador. Al llegar desde otra de la consola el foco pasa a él:
 * quien navega con teclado o lector empieza por arriba. En la primera carga se queda donde está.
 */
import { useEffect, useRef, type ReactNode } from 'react';
import { useLocation } from 'react-router';

export function Title({ children }: { readonly children: ReactNode }): ReactNode {
  const heading = useRef<HTMLHeadingElement>(null);
  // Solo la de entrada tiene esta clave; elegir otra cosa en la misma pantalla no mueve el foco.
  const arrived = useRef(useLocation().key !== 'default');
  useEffect(() => {
    if (arrived.current) heading.current?.focus({ preventScroll: true });
  }, []);
  return (
    <h1 ref={heading} tabIndex={-1}>
      {children}
    </h1>
  );
}
