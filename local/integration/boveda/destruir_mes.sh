#!/usr/bin/env bash
# Destruye en la bóveda la llave de la reversión de un mes (difuminado reversible; contrato v1.8.0).
#
# Es el borrado que de verdad deja ilegibles los trozos de ese mes en cualquier copia de la base:
# la plataforma ya quitó sus filas a los 12 meses de `frame_at`, pero las copias de la base guardan
# el cifrado. Sin la llave privada del mes (y sin ninguna copia del almacén de la bóveda que la
# tenga: esas copias viven menos de 30 días, ver el README), no se abren nunca más. Es IRREVERSIBLE.
#
#   local/integration/boveda/destruir_mes.sh AAAA-MM [--desde-archivo] [--confirmar reversion-AAAA-MM]
#                                                   [--antes-de-plazo]
#
# - Solo un mes con 12 meses cumplidos (el de hace 12 meses o anterior); `--antes-de-plazo` lo
#   salta, y solo tiene sentido en un ensayo: exige además `VIGIA_BOVEDA_ENSAYO=1`.
# - Confirmación escrita: hay que teclear el nombre exacto de la llave (o darlo en `--confirmar`).
# - Trabaja con un token raíz de un solo uso (llave maestra; pedida, o de inicio.json con
#   `--desde-archivo`) que revoca al terminar.
# - Prueba: cierra un texto de prueba con la llave, comprueba que abre, la destruye
#   (`deletion_allowed` y `DELETE transit/keys/…`) y comprueba que lo cerrado ya no abre y que la
#   llave ya no existe. Borra su pública de "$VIGIA_BOVEDA_CLAVES/publicas/".
set -euo pipefail

# shellcheck source=../lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lib.sh"
MES=""
CONFIRMACION=""
ANTES=0
while [ $# -gt 0 ]; do
    case "$1" in
        --desde-archivo) DESDE_ARCHIVO=1 ;;
        --antes-de-plazo)
            [ "${VIGIA_BOVEDA_ENSAYO:-0}" = "1" ] ||
                fail antes_de_plazo_sin_ensayo "--antes-de-plazo solo en un ensayo: VIGIA_BOVEDA_ENSAYO=1"
            ANTES=1
            ;;
        --confirmar)
            shift
            CONFIRMACION="${1:-}"
            ;;
        [0-9][0-9][0-9][0-9]-[0-9][0-9]) MES="$1" ;;
        *) fail uso "uso: destruir_mes.sh AAAA-MM [--desde-archivo] [--confirmar reversion-AAAA-MM]" ;;
    esac
    shift
done
# shellcheck source=comun.sh
source "$LIB_DIR/boveda/comun.sh"

[[ "$MES" =~ ^[0-9]{4}-(0[1-9]|1[0-2])$ ]] || fail uso "falta el mes AAAA-MM"
LLAVE="reversion-$MES"
cumplido="$(python3 -c 'import datetime,sys; t=datetime.datetime.now(datetime.timezone.utc); y,m=map(int,sys.argv[1].split("-")); print(int((t.year*12+t.month-1)-(y*12+m-1) >= 12))' "$MES")"
if [ "$cumplido" != "1" ] && [ "$ANTES" != "1" ]; then
    fail boveda_antes_de_plazo "$LLAVE no tiene 12 meses cumplidos: sus trozos aún pueden estar en la plataforma"
fi
if [ -z "$CONFIRMACION" ]; then
    echo "Vas a destruir $LLAVE: los trozos de ese mes no se podrán abrir nunca más, en ninguna copia."
    read -rp "Escribe el nombre de la llave para confirmar: " CONFIRMACION </dev/tty
fi
[ "$CONFIRMACION" = "$LLAVE" ] || fail boveda_sin_confirmar "la confirmación no es $LLAVE: no se destruye nada"

read -r _ sellada <<<"$(estado)"
[ "${sellada:-}" = "False" ] || fail boveda_sellada "la bóveda está sellada o no responde: ábrela antes (abrir.sh)"

RAIZ=""
trap 'revocar_raiz "$RAIZ"' EXIT
RAIZ="$(raiz_temporal)"
bao_con "$RAIZ" read "transit/keys/$LLAVE" >/dev/null 2>&1 || fail boveda_sin_llave "no existe $LLAVE"

prueba="$(printf 'prueba-de-destruccion-%s' "$LLAVE" | base64)"
cerrado="$(bao_con "$RAIZ" write -field=ciphertext "transit/encrypt/$LLAVE" plaintext="$prueba")"
abierto="$(bao_con "$RAIZ" write -field=plaintext "transit/decrypt/$LLAVE" ciphertext="$cerrado")"
[ "$abierto" = "$prueba" ] || fail boveda_prueba "la llave no abría antes de destruirla: no se toca"
echo "antes: $LLAVE abre"

bao_con "$RAIZ" write "transit/keys/$LLAVE/config" deletion_allowed=true >/dev/null
bao_con "$RAIZ" delete "transit/keys/$LLAVE" >/dev/null
echo "$LLAVE destruida"

if bao_con "$RAIZ" write -field=plaintext "transit/decrypt/$LLAVE" ciphertext="$cerrado" >/dev/null 2>&1; then
    fail boveda_prueba "¡lo cerrado con $LLAVE todavía abre!"
fi
if bao_con "$RAIZ" read "transit/keys/$LLAVE" >/dev/null 2>&1; then
    fail boveda_prueba "¡$LLAVE todavía existe!"
fi
rm -f "$CLAVES/publicas/$LLAVE.pem"
echo "después: lo cerrado con $LLAVE ya no abre y la llave no existe"
revocar_raiz "$RAIZ"
RAIZ=""
echo "token raíz revocado"
