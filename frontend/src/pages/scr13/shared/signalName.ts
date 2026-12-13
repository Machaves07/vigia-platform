/** La descripción del catálogo sin su aclaración técnica entre paréntesis, o el código. */
export function signalName(description: string | null, code: string): string {
  const short = description?.replace(/\s*\([^)]*\)\s*$/, '').trim();
  return short === undefined || short === '' ? code : short;
}
