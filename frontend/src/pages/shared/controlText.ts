/**
 * Cómo se dice un control temporal (A-143): qué protege y qué falta. Lo usan las listas, la hoja de vida
 * y el paso de la observación; va aparte para que las listas no carguen las pantallas del lazo.
 */
import { label } from '@/texts/labels';

/** «Otro» se lee por lo que se escribió. */
const said = (enumeration: string, value: string, detail: string) =>
  value === 'other' && detail !== '' ? detail : label(enumeration, value);

export const protectionText = (control: {
  readonly protection: string;
  readonly protectionDetail: string;
}) => said('interim_protection', control.protection, control.protectionDetail);

export const missingText = (control: {
  readonly missing: string;
  readonly missingDetail: string;
}) => said('definitive_solution_missing', control.missing, control.missingDetail);
