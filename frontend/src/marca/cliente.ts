/**
 * Firma del cliente que acompaña a AngeLIA en las pantallas de acceso. El repositorio no lleva la
 * marca de ningún cliente: aquí no hay firma. Un despliegue pone la suya en `marca-local/`
 * (`config/marca.ts`), que git ignora.
 */
export interface ClientSignature {
  readonly src: string;
  readonly name: string;
}

export const clientSignature: ClientSignature | null = null;
