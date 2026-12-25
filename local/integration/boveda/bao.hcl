# Bóveda de llaves de la reversión (difuminado reversible; contrato v1.8.0). OpenBao, MPL-2.0.
#
# Almacén integrado (raft) en el volumen `boveda`, montado en /openbao/file (del usuario openbao en
# la imagen). Arranca SIEMPRE sellada (sin apertura automática): la abre el administrador con la
# llave maestra (`abrir.sh`). Solo escucha dentro del contenedor, en la red `interna` de la
# composición (sin `ports`): el anfitrión no llega por la red. Sin TLS porque aquí la red interna no
# sale de la máquina, como PostgreSQL y LocalStack. EN PRODUCTIVO va con TLS (listener con
# certificado) y solo la alcanza la herramienta que abre trozos, nunca vigia-api ni vigia-worker.
#
# La auditoría va DECLARADA AQUÍ (OpenBao 2.7 no deja activarla por la API) y en un archivo FUERA
# del almacén raft: /openbao/logs/auditoria.log, en su propio volumen `boveda-auditoria`. Así una
# copia del almacén no arrastra la auditoría, y la auditoría se puede conservar más que el almacén
# (las copias del almacén viven menos de 30 días: ver el README). Registra cada petición, también
# cada apertura de un trozo, con los valores sensibles en HMAC. `inicializar.sh` comprueba que está
# activa.

storage "raft" {
  path    = "/openbao/file"
  node_id = "boveda-integracion"
}

api_addr     = "http://boveda:8200"
cluster_addr = "http://boveda:8201"

listener "tcp" {
  address     = "0.0.0.0:8200"
  tls_disable = true
}

# Escuchador de administración: un socket unix DENTRO del contenedor, solo para generar un token
# raíz de un solo uso con la llave maestra (`comun.sh`, `raiz_temporal`). OpenBao 2.7 lo rechaza
# sin autenticar en cualquier escuchador (CVE-2026-5807); aquí se permite porque solo lo alcanza
# quien ya puede `docker exec` en el contenedor. El escuchador de red de arriba lo sigue rechazando.
listener "unix" {
  address                                  = "/tmp/bao-admin.sock"
  disable_unauthed_generate_root_endpoints = false
}

audit "file" "auditoria" {
  options {
    file_path = "/openbao/logs/auditoria.log"
  }
}

# mlock desactivado porque la composición no admite `cap_add: IPC_LOCK` y OpenBao lo recomienda con
# el almacén integrado. CONSECUENCIA: en una máquina con swap (WSL en el PC la tiene; server-casa,
# según su configuración) la memoria de la bóveda abierta, con las llaves descifradas, puede ir a
# swap. Aceptado para integración; en productivo, sin swap o con la swap cifrada.
disable_mlock = true
ui            = false
