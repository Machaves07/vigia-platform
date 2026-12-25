# Política del token de la plataforma (difuminado reversible; contrato v1.8.0).
#
# Lo único que puede hacer quien tenga este token: pedir a la bóveda que abra la clave de un trozo
# con la llave privada del mes (`transit/decrypt/reversion-AAAA-MM`), leer las públicas de esas
# llaves (los candados que recibe el nodo) y renovarse (es periódico, de 30 días). Nada más: ni
# cifrar, recifrar, crear, rotar, exportar, respaldar o borrar llaves, ni crear tokens, ni tocar
# `sys/` (sellar, auditoría, políticas). `inicializar.sh` lo comprueba intentándolo (403).

path "transit/decrypt/reversion-*" {
  capabilities = ["update"]
}

path "transit/keys/reversion-*" {
  capabilities = ["read"]
}

path "auth/token/renew-self" {
  capabilities = ["update"]
}
