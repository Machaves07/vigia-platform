#!/usr/bin/env bash
# Abre (desella) la bóveda de llaves de la reversión tras un reinicio (difuminado reversible).
#
# La bóveda arranca SIEMPRE sellada: la ingesta y la consola siguen funcionando (el nodo cierra con
# las públicas que ya tiene y la plataforma guarda), y solo esperan las aperturas de trozos hasta
# que el administrador la abre. Por omisión PIDE la llave maestra por teclado, sin eco; solo la lee
# de "$VIGIA_BOVEDA_CLAVES/inicio.json" con `--desde-archivo`. Entra por la entrada estándar de
# `bao`, nunca por la línea de órdenes, y no se imprime. Al abrir, renueva el token periódico de la
# plataforma (30 días); si ya no vale, avisa de correr `inicializar.sh`.
#
#   local/integration/boveda/abrir.sh [--desde-archivo]
set -euo pipefail

# shellcheck source=../lib.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/lib.sh"
for opcion in "$@"; do
    case "$opcion" in
        --desde-archivo) DESDE_ARCHIVO=1 ;;
        *) fail uso "opción desconocida: $opcion" ;;
    esac
done
# shellcheck source=comun.sh
source "$LIB_DIR/boveda/comun.sh"

read -r inicializada sellada <<<"$(estado)"
case "${inicializada:-}:${sellada:-}" in
    True:False) echo "la bóveda ya está abierta" ;;
    True:True)
        abrir_con_llave
        echo "bóveda abierta"
        ;;
    *) fail boveda_no_responde "el servicio boveda no responde o no está inicializada" ;;
esac

if token_vale; then
    bao_con "$(cat "$TOKEN_FILE")" write -f auth/token/renew-self >/dev/null
    echo "token de la plataforma renovado (30 días más)"
else
    echo "aviso: el token de la plataforma no vale o no está; corre inicializar.sh para rehacerlo" >&2
fi
