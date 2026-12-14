/**
 * El plazo, dicho como lo lee una persona (A-141). `due_at` es el **fin exclusivo** que da el
 * servidor: la medianoche siguiente al último día hábil. La consola enseña ese último día («vence el
 * 22»), nunca «23, 00:00», que se lee como un día más.
 *
 * Vale para los plazos que calcula el servidor en días hábiles: el de una acción y el de la cola de
 * revisión. La revisión de lo que no se puede cerrar es otra cosa: su fecha la elige la persona y se
 * guarda como el inicio de ese día.
 */
import { TimestampWithOffset } from '@/components/TimestampWithOffset/TimestampWithOffset';

/** El último instante dentro del plazo; un instante ilegible se devuelve igual, para que se diga. */
export function lastMoment(dueAt: string): string {
  const due = Date.parse(dueAt);
  return Number.isFinite(due) ? new Date(due - 1).toISOString() : dueAt;
}

/** El último día del plazo, en la zona horaria de la planta. */
export function DueDay({
  dueAt,
  timeZone,
  zone = 'header',
}: {
  readonly dueAt: string;
  readonly timeZone: string;
  /** Con la zona horaria al lado; por omisión, sin ella: es un día, no una hora. */
  readonly zone?: 'inline' | 'header';
}) {
  return (
    <TimestampWithOffset instant={lastMoment(dueAt)} timeZone={timeZone} zone={zone} dateOnly />
  );
}
