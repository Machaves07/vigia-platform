#!/usr/bin/env bash
# Inicializa la bóveda de llaves de la reversión del entorno de integración (difuminado reversible;
# contrato v1.8.0). Se corre en la máquina del despliegue con el servicio `boveda` en marcha
# (`docker compose -f compose.integration.yml up -d --wait`). Repetirla no rehace nada: crea solo
# las llaves que falten, rehace el token de la plataforma si caducó y vuelve a comprobar todo.
#
#   local/integration/boveda/inicializar.sh                  # pide la llave maestra si la necesita
#   local/integration/boveda/inicializar.sh --desde-archivo  # la lee de inicio.json
#   local/integration/boveda/inicializar.sh --comprobar      # solo la prueba negativa del token
#
# Qué hace, sin imprimir ningún secreto:
#   1. La primera vez, `operator init` con una sola llave maestra (key-shares=1, threshold=1).
#      "$VIGIA_BOVEDA_CLAVES/inicio.json" (0600, FUERA DE GIT; por omisión
#      ~/.local/state/vigia-integration/boveda/) guarda SOLO la llave maestra. El administrador se
#      lleva una copia y el dueño otra; después se puede borrar del disco.
#   2. Abre la bóveda (la llave entra por la entrada estándar, nunca por la línea de órdenes).
#   3. Trabaja con un token raíz que REVOCA al terminar: el de `init` la primera vez y, después,
#      uno de un solo uso generado con la llave maestra (`operator generate-root`, ver comun.sh).
#      No queda ningún token raíz guardado.
#   4. Comprueba que la auditoría declarada en bao.hcl está activa (`sys/audit`); si no, falla.
#   5. Transit y las llaves RSA-4096 `reversion-AAAA-MM` de este mes y los 23 siguientes (no
#      exportables, sin `deletion_allowed`: borrar la de un mes es `destruir_mes.sh`). Sus públicas
#      (no son secreto) quedan en "$VIGIA_BOVEDA_CLAVES/publicas/".
#   6. La política `plataforma-reversion` y el rol de tokens `plataforma`: tokens huérfanos, sin la
#      política por omisión y periódicos de 30 días, su propio tope: caducan si nadie los renueva en
#      30 días (`abrir.sh` lo renueva). No amplía el tope global de los tokens (32 días). El token queda en
#      "$VIGIA_BOVEDA_CLAVES/plataforma.token" (0600). Si el que había ya no vale (caducó o se
#      revocó), lo dice y lo rehace.
#   7. Prueba negativa del token: abrir, leer la pública y renovarse, sí; todo lo demás tiene que
#      fallar con `permission denied` (403), no con cualquier error.
set -euo pipefail

# shellcheck source=../lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lib.sh"
SOLO_COMPROBAR=0
for opcion in "$@"; do
    case "$opcion" in
        --desde-archivo) DESDE_ARCHIVO=1 ;;
        --comprobar) SOLO_COMPROBAR=1 ;;
        *) fail uso "opción desconocida: $opcion" ;;
    esac
done
# shellcheck source=comun.sh
source "$LIB_DIR/boveda/comun.sh"

MESES=24
umask 077
mkdir -p "$CLAVES/publicas"
chmod 700 "$CLAVES"

# Un intento que tiene que fallar por permiso: código distinto de cero y «permission denied».
denegado() {
    local token="$1" salida codigo=0
    shift
    salida="$(bao_con "$token" "$@" 2>&1)" || codigo=$?
    if [ "$codigo" -eq 0 ]; then
        fail boveda_permiso "el token puede: $*"
    fi
    if ! grep -q "Code: 403" <<<"$salida" || ! grep -qi "permission denied" <<<"$salida"; then
        fail boveda_permiso "falló por otra cosa que el permiso (se esperaba 403): $*"
    fi
    echo "denegado (403) $*"
}

comprobar() {
    local token llave="reversion-$(date -u +%Y-%m)" salida codigo
    [ -s "$TOKEN_FILE" ] || fail boveda_sin_token "no está $TOKEN_FILE"
    token="$(cat "$TOKEN_FILE")"
    bao_con "$token" read -format=json "transit/keys/$llave" >/dev/null \
        || fail boveda_permiso "el token no lee la pública de $llave"
    echo "permitido leer transit/keys/$llave"
    # Pedir que abra: un cifrado inventado lo rechaza el contenido (400), nunca el permiso.
    codigo=0
    salida="$(bao_con "$token" write "transit/decrypt/$llave" ciphertext="vault:v1:AAAA" 2>&1)" || codigo=$?
    if grep -qi "permission denied" <<<"$salida"; then
        fail boveda_permiso "el token no puede pedir abrir con $llave"
    fi
    echo "permitido pedir transit/decrypt/$llave"
    bao_con "$token" write -f auth/token/renew-self >/dev/null \
        || fail boveda_permiso "el token no se puede renovar"
    echo "permitido renovarse (auth/token/renew-self)"
    denegado "$token" write "transit/encrypt/$llave" plaintext=AAAA
    denegado "$token" write "transit/rewrap/$llave" ciphertext=vault:v1:AAAA
    denegado "$token" write -f "transit/keys/$llave/rotate"
    denegado "$token" read "transit/backup/$llave"
    denegado "$token" read "transit/export/encryption-key/$llave"
    denegado "$token" write "transit/keys/$llave/config" deletion_allowed=true
    denegado "$token" delete "transit/keys/$llave"
    denegado "$token" write -f transit/keys/reversion-2099-01 type=rsa-4096
    denegado "$token" write -f auth/token/create
    denegado "$token" read sys/audit
    denegado "$token" read "sys/policies/acl/$POLITICA"
    denegado "$token" write -f sys/seal
    denegado "$token" secrets list
    unset token
}

if [ "$SOLO_COMPROBAR" = "1" ]; then
    comprobar
    exit 0
fi

read -r inicializada sellada <<<"$(estado)"
[ -n "${inicializada:-}" ] || fail boveda_no_responde "el servicio boveda no responde (¿está en marcha?)"

RAIZ=""
trap 'revocar_raiz "$RAIZ"' EXIT
if [ "$inicializada" = "False" ]; then
    [ ! -e "$INICIO" ] || fail boveda_estado_ajeno "ya hay un $INICIO de otra bóveda: apártalo antes"
    respuesta="$(bao operator init -key-shares=1 -key-threshold=1 -format=json)"
    # inicio.json: solo la llave maestra. El token raíz vive en la variable y se revoca al final.
    # La respuesta lleva el token raíz y la llave maestra: va por la entrada estándar, nunca
    # como argumento (se vería en `ps` y en /proc/<pid>/cmdline).
    python3 -c 'import json,sys; json.dump({"unseal_keys_b64": json.load(sys.stdin)["unseal_keys_b64"]}, open(sys.argv[1], "w"))' \
        "$INICIO" <<<"$respuesta"
    chmod 600 "$INICIO"
    RAIZ="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["root_token"])' <<<"$respuesta")"
    unset respuesta
    echo "bóveda inicializada; la llave maestra (sola) en $INICIO (0600, fuera de git)"
    DESDE_ARCHIVO=1 abrir_con_llave
    echo "bóveda abierta"
else
    if [ "$sellada" = "True" ]; then
        abrir_con_llave
        echo "bóveda abierta"
    fi
    RAIZ="$(raiz_temporal)"
    echo "token raíz de un solo uso generado con la llave maestra"
fi

bao_con "$RAIZ" audit list -format=json | python3 -c \
    'import json,sys; d=json.load(sys.stdin); sys.exit(0 if any(v.get("type")=="file" for v in d.values()) else 1)' \
    || fail boveda_sin_auditoria "la auditoría declarada en bao.hcl no está activa"
echo "auditoría activa (sys/audit)"

if ! bao_con "$RAIZ" secrets list -format=json | python3 -c 'import json,sys; sys.exit(0 if "transit/" in json.load(sys.stdin) else 1)'; then
    bao_con "$RAIZ" secrets enable transit >/dev/null
    echo "motor transit activo"
fi

creadas=0
for i in $(seq 0 $((MESES - 1))); do
    mes="$(python3 -c 'import datetime,sys; t=datetime.datetime.now(datetime.timezone.utc); n=t.year*12+t.month-1+int(sys.argv[1]); print(f"{n//12:04d}-{n%12+1:02d}")' "$i")"
    llave="reversion-$mes"
    if ! bao_con "$RAIZ" read "transit/keys/$llave" >/dev/null 2>&1; then
        bao_con "$RAIZ" write -f "transit/keys/$llave" type=rsa-4096 exportable=false >/dev/null
        creadas=$((creadas + 1))
    fi
    bao_con "$RAIZ" read -format=json "transit/keys/$llave" | python3 -c \
        'import json,sys; d=json.load(sys.stdin)["data"]; assert d["type"]=="rsa-4096" and not d["exportable"] and not d["deletion_allowed"], d["name"]; open(sys.argv[1],"w").write(d["keys"]["1"]["public_key"])' \
        "$CLAVES/publicas/$llave.pem"
done
echo "llaves del mes: $creadas nuevas, $MESES en total (públicas en $CLAVES/publicas)"

bao_con "$RAIZ" policy write "$POLITICA" /openbao/config/plataforma-reversion.hcl >/dev/null
bao_con "$RAIZ" write "auth/token/roles/$ROL" allowed_policies="$POLITICA" orphan=true \
    token_no_default_policy=true token_period=720h renewable=true >/dev/null
echo "política $POLITICA y rol de tokens $ROL escritos"

if [ -s "$TOKEN_FILE" ] && ! token_vale; then
    echo "el token de la plataforma que había ya no vale (caducó porque nadie lo renovó en 30 días,"
    echo "o se revocó): se rehace; la herramienta que lo use tiene que leer el nuevo"
    rm -f "$TOKEN_FILE"
fi
if [ ! -s "$TOKEN_FILE" ]; then
    bao_con "$RAIZ" write -f -format=json "auth/token/create/$ROL" display_name=plataforma \
        | python3 -c 'import json,sys; open(sys.argv[1],"w").write(json.load(sys.stdin)["auth"]["client_token"])' \
            "$TOKEN_FILE"
    chmod 600 "$TOKEN_FILE"
    echo "token de la plataforma en $TOKEN_FILE (0600; periódico de 30 días)"
fi

revocar_raiz "$RAIZ"
RAIZ=""
echo "token raíz revocado (se genera otro de un solo uso con la llave maestra cuando hace falta)"

comprobar
echo "listo: guarda $INICIO fuera de esta máquina (administrador y dueño)"
