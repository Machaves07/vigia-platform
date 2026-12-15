/** Etiquetas de U-01 a U-04 incorporadas en la construcción, nunca códigos como fallback. */
import { labels } from '@/contracts';
import platform from '../../../backend/resources/labels.platform.es.json';
import loop from '../../../backend/resources/labels.loop.es.json';
import app from './app_labels.json';
import { inOwnWords, text } from './index';

const tables = new Map<string, Map<string, string>>();
const sources: readonly Readonly<Record<string, Readonly<Record<string, string>>>>[] = [
  labels,
  platform,
  loop,
];
for (const source of sources) {
  for (const [name, values] of Object.entries(source)) {
    const table = tables.get(name) ?? new Map<string, string>();
    for (const [value, caption] of Object.entries(values)) {
      if (typeof caption !== 'string') throw new Error(`Etiqueta inválida: ${name}.${value}`);
      table.set(value, caption);
    }
    tables.set(name, table);
  }
}
for (const [key, caption] of Object.entries(app)) {
  const [, name, value] = key.split('.');
  if (name === undefined || value === undefined) throw new Error(`Etiqueta inválida: ${key}`);
  const table = tables.get(name) ?? new Map<string, string>();
  table.set(value, caption);
  tables.set(name, table);
}

const ROLE_CODE = new RegExp(`\\b(${[...(tables.get('role')?.keys() ?? [])].join('|')})\\b`, 'g');

/**
 * El nombre de una persona como se muestra: un código de rol que traiga dentro («Persona de prueba
 * (plant_manager)», de un sembrado) se lee con su nombre en español («Persona de prueba (Gerente
 * de planta)»). Solo para el responsable en las listas y los pasos; lo sellado o de auditoría
 * (quien firmó, quien clasificó, los hitos de la ficha) lleva el nombre tal como quedó registrado.
 */
export function personName(name: string): string {
  return name.replace(ROLE_CODE, (code) => label('role', code));
}

/** Primera letra en mayúscula (VIG-366): «Coexistencia», no «coexistencia». */
export function capitalized(value: string): string {
  return value.charAt(0).toLocaleUpperCase('es-CO') + value.slice(1);
}

/**
 * `enumName` es el nombre canónico snake_case de la lista de la unidad dueña. El valor se muestra
 * con mayúscula inicial (VIG-366): las etiquetas de las unidades dueñas van en minúscula.
 */
export function label(enumName: string, value: string): string {
  return capitalized(labelInline(enumName, value));
}

/** La etiqueta tal como la da la unidad dueña, para el medio de una frase («de la sesión …»). */
export function labelInline(enumName: string, value: string): string {
  return (
    inOwnWords(`label.${enumName}.${value}`) ??
    tables.get(enumName)?.get(value) ??
    text('common.unknown')
  );
}

/** Una tabla de etiquetas leída directamente, con mayúscula inicial como `label()`. */
export function capitalizedTable(
  table: Readonly<Record<string, string>>,
): Readonly<Record<string, string>> {
  return Object.fromEntries(
    Object.entries(table).map(([value, caption]) => [value, capitalized(caption)]),
  );
}

/** Si la lista tiene etiqueta para el valor (para omitir «Desconocido» donde sobra). */
export function hasLabel(enumName: string, value: string): boolean {
  return tables.get(enumName)?.has(value) ?? false;
}
