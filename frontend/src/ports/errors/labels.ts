/** Etiquetas de las unidades dueñas, importadas en construcción; nunca una copia local. */
import platform from '../../../../backend/resources/labels.platform.es.json';
import loop from '../../../../backend/resources/labels.loop.es.json';
import { inOwnWords } from '@/texts';

const detailLabels: Readonly<Record<string, string>> = Object.freeze({
  ...platform.catalog_detail_code,
  ...platform.fleet_detail_code,
  ...loop.loop_detail_code,
  ...loop.accreditation_detail_code,
  ...loop.notifications_detail_code,
});

export function detailLabel(code: string): string | undefined {
  if (!Object.hasOwn(detailLabels, code)) return undefined;
  return inOwnWords(`label.loop_detail_code.${code}`) ?? detailLabels[code];
}

export function exportStateLabel(state: string): string | undefined {
  const labels: Readonly<Record<string, string>> = loop.export_state;
  return Object.hasOwn(labels, state) ? labels[state] : undefined;
}
