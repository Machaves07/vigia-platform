/**
 * SCR-05, grupo `gates`: `/plants/{plant_id}/gates` (compuertas de cada zona y política de
 * firmantes) y `/zones/{zone_id}/gates` (compuertas, acta, acuerdo, firmas y revocación). El
 * coordinador SST ve la zona como pasos para el productivo real (A-141, R-13).
 */
import { useParams } from 'react-router';
import { isCoordinator } from '@/pages/shared/coordinator';
import { ScreenState } from '@/pages/shared/ScreenState';
import { useUiSession } from '@/state/session';
import { PlantGates } from './PlantGates';
import { RealUse } from './RealUse';
import { ZoneGates } from './ZoneGates';

export default function Page() {
  const { plant_id, zone_id } = useParams();
  const { principal } = useUiSession();
  // Quien además instala conserva la pantalla con el acta, el acuerdo y la revocación.
  const reads =
    isCoordinator(principal) &&
    principal?.effective_permissions.includes('commissioning.run') !== true;
  if (zone_id !== undefined)
    return reads ? (
      <RealUse key={zone_id} zoneId={zone_id} />
    ) : (
      <ZoneGates key={zone_id} zoneId={zone_id} />
    );
  if (plant_id !== undefined) return <PlantGates key={plant_id} plantId={plant_id} />;
  return <ScreenState state="not_available_in_scope" />;
}
