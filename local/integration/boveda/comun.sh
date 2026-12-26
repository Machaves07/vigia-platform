# Utilidades de los guiones de la bóveda (difuminado reversible; contrato v1.8.0). Se cargan con
# `source` después de `../lib.sh`. Ningún secreto pasa por la línea de órdenes del anfitrión: la
# llave maestra entra por la entrada estándar de `bao` y los tokens por la variable `BAO_TOKEN`.
#
# Variables: VIGIA_BOVEDA_CLAVES (carpeta de las claves, fuera de git; por omisión
# ~/.local/state/vigia-integration/boveda) y DESDE_ARCHIVO=1 (leer la llave maestra de inicio.json
# en vez de pedirla; solo con la opción explícita `--desde-archivo` de cada guion).

CLAVES="${VIGIA_BOVEDA_CLAVES:-$HOME/.local/state/vigia-integration/boveda}"
INICIO="$CLAVES/inicio.json"
TOKEN_FILE="$CLAVES/plataforma.token"
POLITICA=plataforma-reversion
ROL=plataforma
DESDE_ARCHIVO="${DESDE_ARCHIVO:-0}"

bao() { "${COMPOSE[@]}" exec -T boveda bao "$@"; }

# `bao` con un token, que pasa por la variable y nunca por los argumentos.
bao_con() {
    local token="$1"
    shift
    BAO_TOKEN="$token" "${COMPOSE[@]}" exec -T -e BAO_TOKEN boveda bao "$@"
}

# «True False»: inicializada y sellada, o nada si no responde.
estado() {
    bao status -format=json 2>/dev/null | python3 -c \
        'import json,sys; d=json.load(sys.stdin); print(d["initialized"], d["sealed"])' || true
}

# La llave maestra por la salida estándar: pedida sin eco, o de inicio.json con --desde-archivo.
llave_maestra() {
    if [ "$DESDE_ARCHIVO" = "1" ]; then
        [ -s "$INICIO" ] || fail boveda_sin_inicio "no está $INICIO"
        python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["unseal_keys_b64"][0])' "$INICIO"
    else
        local llave
        read -rsp "Llave maestra de la bóveda: " llave </dev/tty \
            || fail boveda_sin_llave "no se pudo pedir la llave (sin terminal): usa --desde-archivo"
        echo >&2
        printf '%s\n' "$llave"
    fi
}

abrir_con_llave() {
    local llave
    llave="$(llave_maestra)" || exit 1
    printf '%s\n' "$llave" | bao write sys/unseal key=- >/dev/null
    unset llave
}

# Un token raíz de un solo uso, con la llave maestra: el token raíz del inicio se revoca al terminar
# `inicializar.sh` y nunca se guarda. Imprime el token; quien lo pide lo revoca al acabar
# (`revocar_raiz`).
#
# OpenBao 2.7 ya no admite generar un token raíz sin autenticarse por la red
# (`disable_unauthed_generate_root_endpoints`, por defecto `true` desde 2.5.3, CVE-2026-5807). Por
# eso bao.hcl abre un SEGUNDO escuchador, un socket unix dentro del contenedor
# (/tmp/bao-admin.sock), el único donde ese flujo sigue permitido: solo lo alcanza quien ya
# puede `docker exec` en el contenedor (el mismo que puede leer sus volúmenes). El escuchador de red
# lo sigue rechazando.
ADMIN_ADDR="unix:///tmp/bao-admin.sock"

bao_admin() { "${COMPOSE[@]}" exec -T -e BAO_ADDR="$ADMIN_ADDR" boveda bao "$@"; }

raiz_temporal() {
    local intento nonce otp codificado raiz llave
    # Un intento a medias de antes (un guion cortado) se cancela: si no, no se puede empezar otro.
    bao_admin delete sys/generate-root/attempt >/dev/null 2>&1 || true
    intento="$(bao_admin write -f -format=json sys/generate-root/attempt)" \
        || fail boveda_raiz "no se pudo empezar a generar el token raíz por el socket de administración"
    nonce="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["nonce"])' <<<"$intento")"
    otp="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["data"]["otp"])' <<<"$intento")"
    llave="$(llave_maestra)" || exit 1
    codificado="$(printf '%s\n' "$llave" \
        | bao_admin write -format=json sys/generate-root/update nonce="$nonce" key=- \
        | python3 -c 'import json,sys; d=json.load(sys.stdin)["data"]; assert d["complete"]; print(d["encoded_token"])')" \
        || fail boveda_raiz "la llave maestra no completó el token raíz"
    unset llave
    # Decodificación del OTP (la del CLI): base64 sin relleno, XOR con los bytes del OTP. Por la
    # entrada estándar, nunca por los argumentos.
    raiz="$(printf '%s\n%s\n' "$codificado" "$otp" | python3 -c '
import base64, sys
encoded, otp = (line.strip() for line in sys.stdin.read().splitlines()[:2])
raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4))
print(bytes(a ^ b for a, b in zip(raw, otp.encode(), strict=True)).decode())')"
    unset codificado otp
    bao_con "$raiz" token lookup -format=json >/dev/null 2>&1 \
        || fail boveda_raiz "el token raíz generado no vale"
    printf '%s\n' "$raiz"
}

revocar_raiz() {
    [ -n "${1:-}" ] && bao_con "$1" token revoke -self >/dev/null 2>&1 || true
}

# ¿Vale el token de la plataforma? (lee la pública del mes en curso).
token_vale() {
    [ -s "$TOKEN_FILE" ] || return 1
    bao_con "$(cat "$TOKEN_FILE")" read "transit/keys/reversion-$(date -u +%Y-%m)" >/dev/null 2>&1
}
