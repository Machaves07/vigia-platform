/**
 * Las ayudas de «¿Pasó de verdad?» (A-141): cada una es un toque que arma la frase del expediente,
 * que la persona ve y puede cambiar. Salen de lo que de verdad pasa en cada zona y van de más a menos
 * frecuente, así que las de una planta no están en el repositorio: las pone su despliegue
 * (`marca-local/ayudas.ts`, `config/marca.ts`). Aquí están su forma y cómo se eligen.
 *
 * La categoría es la del contrato y solo puede ser una de **su** respuesta: con otra, la construcción
 * falla. «Qué hacía» va en la frase; la categoría no cambia.
 */
import { helps } from '@marca/ayudas';

import type loop from '../../../../backend/resources/labels.loop.es.json';

type Loop = typeof loop;

/** La categoría del contrato que admite cada respuesta. */
interface Categories {
  readonly confirmed: keyof Loop['reason_category_confirmed'];
  readonly false_positive: keyof Loop['reason_category_false_positive'];
  readonly authorized_operation: keyof Loop['reason_category_authorized'];
}

type HelpOutcome = keyof Categories;

export interface Help<Outcome extends HelpOutcome = HelpOutcome> {
  /** Lo que se lee en el botón, en dos o tres palabras. */
  readonly name: string;
  /** La frase que queda en el expediente, de 20 letras o más. Nunca de una persona. */
  readonly sentence: string;
  readonly category: Categories[Outcome];
  /** Queda escrita tal cual, sin poder cambiarla: después hay que reconocerla (7E). */
  readonly fixed?: true;
}

export interface ZoneHelps {
  /** En qué fijarse, debajo de «¿Pasó de verdad?». */
  readonly hint: string;
  readonly confirmed: readonly Help<'confirmed'>[];
  readonly false_positive: readonly Help<'false_positive'>[];
  readonly authorized_operation: readonly Help<'authorized_operation'>[];
  /**
   * Los cargos de «¿Quién lo hizo?», de un toque, en el orden en que se ven; después va «Otro,
   * ¿cuál?». Opcional: sin ellos el campo es de texto, como siempre. Son cargos, nunca nombres.
   */
  readonly jobTitles?: readonly string[];
}

export interface Helps {
  /** Las de cualquier zona sin las suyas. */
  readonly common: ZoneHelps;
  /** Las propias de una zona, por su **código**. Lo que falte sale de `common`. */
  readonly byZone: Readonly<Record<string, Partial<ZoneHelps>>>;
}

/** Las ayudas de la zona de código `code`. */
export function helpsFor(code: string | null, from: Helps = helps): ZoneHelps {
  const own = code !== null && Object.hasOwn(from.byZone, code) ? from.byZone[code] : undefined;
  return { ...from.common, ...own };
}

/** Las ayudas de una respuesta; ninguna si no es de las tres. */
export function helpsOf(zone: ZoneHelps, outcome: string): readonly Help[] {
  return outcome === 'confirmed' ||
    outcome === 'false_positive' ||
    outcome === 'authorized_operation'
    ? zone[outcome]
    : [];
}

/** La ayuda elegida, si su frase no se puede cambiar; `null` si la frase es de la persona. */
export function fixedHelp(
  zone: ZoneHelps,
  { outcome, help }: { readonly outcome: string; readonly help: string | null },
): Help | null {
  return helpsOf(zone, outcome).find(({ name, fixed }) => name === help && fixed === true) ?? null;
}

/** La categoría del contrato de «Otro». */
export const OTHER_CATEGORY: Readonly<Record<string, string>> = {
  confirmed: 'other_confirmed',
  false_positive: 'other_false_positive',
  authorized_operation: 'other_authorized',
} satisfies { readonly [Outcome in HelpOutcome]: Categories[Outcome] };
