/**
 * ¿Es `zone` una zona horaria IANA que el navegador conoce? Una planta con una zona que no lo es no
 * tumba la pantalla: los días por defecto se calculan en UTC.
 */
export function validTimeZone(zone: string | undefined): zone is string {
  if (zone === undefined || zone === '') return false;
  try {
    new Intl.DateTimeFormat('es-CO', { timeZone: zone });
    return true;
  } catch {
    return false;
  }
}
