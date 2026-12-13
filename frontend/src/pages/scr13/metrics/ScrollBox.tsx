/** Una caja con desplazamiento propio y nombre. Con el teclado hay que poder llegar a ella. */
import type { ReactNode, Ref } from 'react';

export function ScrollBox({
  label,
  className,
  boxRef,
  onScroll,
  children,
}: {
  readonly label: string;
  readonly className: string | undefined;
  readonly boxRef?: Ref<HTMLDivElement>;
  readonly onScroll?: () => void;
  readonly children: ReactNode;
}): ReactNode {
  return (
    <div
      className={className}
      ref={boxRef}
      role="region"
      aria-label={label}
      // Sin esto, quien no usa ratón no podría desplazarla (axe: scrollable-region-focusable).
      // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
      tabIndex={0}
      onScroll={onScroll}
    >
      {children}
    </div>
  );
}
