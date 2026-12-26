# Plataforma de integración persistente

**Es el entorno al que envía la sombra del nodo y donde se da de alta el nodo real por SCR-07** (TASK-545, VIG-393; adenda A-76 D3). No es el piloto (A-47: sin AWS) ni el entorno de pruebas (`docker-compose.yml`, efímero y solo en `127.0.0.1`). Se levanta con `compose.integration.yml` en la raíz del repositorio; desplegarlo en `server-casa` es otra tarea (VIG-407).

| Servicio | Qué es | ¿Escucha en la máquina? |
|---|---|---|
| `vigia-mtls-edge` | `app.` (8443, personas) y `nodes.` (8444, nodos, con certificado de cliente) | **Sí, y solo en la IP de la tailnet** (`VIGIA_EDGE_BIND`) |
| `vigia-api-1`, `vigia-api-2` | la API de siempre, detrás del balanceador | No |
| `vigia-worker` | tareas periódicas y entrega de eventos | No |
| `postgres` | PostgreSQL 16, volumen `datos` | No |
| `localstack` | S3, KMS y Secrets Manager (4.14.0 comunitaria) | No |
| `boveda` | OpenBao 2.7.4 (MPL-2.0): llaves de la reversión del difuminado, arranca sellada | No |
| `init`, `vigia-migrate`, `vigia-admin` | arranque, migraciones y órdenes puntuales (perfil `tools`) | No |

## Por qué solo escucha el balanceador

`AlbCertificateHeaders` confía en las cabeceras `X-Amzn-Mtls-*` **sin verificar la cadena**: la verificación la hace quien termina TLS, en producción el ALB y aquí `vigia-mtls-edge`. Una petición directa a `vigia-api` con las cabeceras públicas de un nodo se aceptó con 200 en la revisión de VIG-381. Por eso:

- `vigia-api`, PostgreSQL y LocalStack están en la red `interna` (`internal: true` sin salida, más `inhibit_ipv4`: el anfitrión no tiene IP en el puente ni ruta a los contenedores. Con `internal: true` solo, un proceso local del servidor llegaba a la API —un latido forjado con las cabeceras públicas del nodo dio 200—, a LocalStack —un `PUT` en `ca/` dio 200— y a PostgreSQL sin pertenecer al grupo `docker`) y **ningún servicio salvo el balanceador lleva `ports`**. Lo fija `backend/tests/unit/test_compose_integration_file.py` sobre el YAML, y `test_compose_integration.py` lo comprueba contra `docker compose ps`.
- `VIGIA_EDGE_BIND` es obligatoria (sin ella `docker compose` no interpreta el archivo) y el contenedor se niega a arrancar si no es el bucle local ni una IP de la tailnet (lista de aceptación de `edge_guard.py`: `127.0.0.0/8`, `100.64.0.0/10` y `fd7a:115c:a1e0::/48`; `0.0.0.0`, `::ffff:0.0.0.0`, la LAN y las IP públicas se rechazan, y una IPv4 mapeada en IPv6 se compara como la IPv4 que es). Dentro del contenedor el balanceador escucha en todas sus interfaces (su propio espacio de red); lo que Docker publica en el anfitrión es solo `${VIGIA_EDGE_BIND}:8443` y `:8444`.
- No añadas `ports`, `network_mode: host` ni otra red al resto de servicios: la prueba del YAML lo impide (también `extends`, `include`, el socket de Docker, `pid`, `ipc`, `cap_add`, `privileged`, redes y volúmenes externos, y exige que el balanceador arranque por `edge_guard.py`), y con ello se reabre el 200 anterior. `test_nothing_but_the_edge_is_reachable_from_the_host` comprueba el aislamiento con la composición entera, desde el anfitrión y desde un contenedor `--network host`.

### Quién decide en qué autoridad confía `nodes.`

`vigia-mtls-edge` lee la raíz de los nodos de `http://localstack:4566/vigia-edge/ca/root.pem`: **sin autenticar**, y LocalStack no pide ninguna credencial a quien escribe (acepta cualquiera). **Quien pueda escribir ese objeto decide qué nodos se aceptan.** El acceso queda así restringido, y esto es todo lo que lo protege:

1. LocalStack solo está en la red `interna`: lo alcanzan los contenedores de esta composición y nada más.
2. Dentro de esa red, quien escribe es `vigia-admin` (`bootstrap`, `rotate-node-ca`) y `init`/`state.py` al restaurar. `vigia-api` y `vigia-worker` no escriben en `ca/`.
3. Desde el anfitrión, con `inhibit_ipv4` ningún proceso local llega a esos contenedores por la red. Quien pueda hablar con el socket de Docker (el grupo `docker` de `server-casa`: el usuario `agente` y los administradores) sí puede ejecutar un contenedor en esa red, reescribirlo o leer los volúmenes. **Trata la pertenencia al grupo `docker` de `server-casa` como el permiso de elegir la autoridad de los nodos**, y no la amplíes sin decidirlo. Verificado en el Docker del PC de la torre; en `server-casa` (puente propio de la máquina) hay que correr allí la misma prueba (VIG-407).
4. El balanceador recarga la raíz cada 60 s y conserva la que tenía si la lectura falla: una raíz borrada no abre nada.
5. Si `ca/root.pem` se publica o se restaura con el certificado de **otra** autoridad (una copia ajena o de otra fecha), el balanceador lo carga a los 60 s, el nodo legítimo deja de conectar y la receta de reinicio termina con error (no sobrescribe una raíz distinta). Salida: borrar el objeto (`docker compose … exec -T localstack awslocal s3 rm s3://vigia-edge/ca/root.pem`) y repetir `bootstrap.sh` sin `--first-install`; el nodo vuelve a latir.

## Requisitos

- Docker con **Compose ≥ 2.20** (probado con 2.27). En `server-casa`, Tailscale ya unido: `tailscale ip -4` da `VIGIA_EDGE_BIND`.
- Las URL que se entregan a personas y nodos llevan el **puerto de publicación**: `https://app.<zona>:8443` (el origen de las personas se compara exacto, también en el puerto: sin él, 403 al iniciar sesión) y `https://nodes.<zona>:8444/api/nodes` (la URL en la que la alta manda latir al nodo). `app.` y `nodes.` comparten IP y no pueden compartir el 443. Si cambias `VIGIA_EDGE_APP_PORT` o `VIGIA_EDGE_NODES_PORT`, cambian las dos.
- Los nombres `app.<zona>` y `nodes.<zona>` (`VIGIA_DOMAIN`, por omisión `vigia.test`) resuelven a esa IP en **cada cliente**: MagicDNS de Tailscale o una línea en `/etc/hosts` (`100.64.0.1 app.vigia.test nodes.vigia.test`). El nodo de planta también los necesita (Q9: `time_sources` y resolución por la tailnet).
- La imagen de `backend/Dockerfile` construida en esa máquina. Necesita la clave de despliegue de solo lectura de `vigia-contracts` en el agente SSH de quien construye (`server-casa` no guarda ninguna: constrúyela en el PC y súbela, o usa un registro local):

  ```bash
  docker buildx build --ssh default --load -t vigia-platform:integration -f backend/Dockerfile .
  ```

- Opcional pero recomendable: el respaldo local de contraseñas filtradas (ver «Lo que este entorno no hace»).

## Primera instalación

```bash
cp local/integration/.env.example local/integration/.env     # edita VIGIA_EDGE_BIND y la zona de nombres
docker compose -f compose.integration.yml --env-file local/integration/.env up -d --wait
local/integration/bootstrap.sh --first-install
```

`bootstrap.sh` (todos los guiones de esta carpeta leen `local/integration/.env`; con `VIGIA_INTEGRATION_ENV` otro archivo):

1. levanta la infraestructura y aplica las migraciones (`vigia-migrate`);
2. corre `vigia-admin bootstrap`: organización proveedora, cinco claves de firma y la raíz de `vigia-node-ca` en `ca/root.pem`. Con **`--first-install`** crea la clave de la autoridad (volumen `autoridad`, `0600`);
3. `seed.py site`: la organización cliente `INT-CLI`, la planta `INT-PLANTA` con dos zonas (catálogo v1 publicado, compuertas de montaje aprobadas y la de uso en la primera), los umbrales de flota y **un usuario por rol** con contraseña y segundo factor (TOTP) de prueba;
4. copia las credenciales de esas personas a `~/.local/state/vigia-integration/credentials.json` (`0600`, fuera del árbol; `VIGIA_INTEGRATION_CREDENTIALS` cambia la ruta). Sin secretos en el repositorio, en la salida ni en el archivo de composición;
5. fuerza una copia del estado de LocalStack y levanta el perfil `app` (`vigia-api` ×2, `vigia-worker` y el balanceador).

Es **idempotente**: repetirlo da la misma salida (una prueba lo exige) y no crea ninguna autoridad, organización, planta ni persona nueva. Sí reemite la invitación pendiente de la operadora de la proveedora (una fila más en `identity.invitation` y un secreto distinto en cada ejecución). La salida es solo el resumen (`proveedora`, `raiz_de_nodos`, `lista_contrasenas`, …, `BOOTSTRAP_OK`); **`lista_contrasenas: sintetica`** avisa de que la lista de contraseñas filtradas es la de tres entradas y no protege a personas reales.

### La marca `--first-install` (A-89)

Solo la primera instalación la lleva. **La receta tras un reinicio, un fallo o una restauración es `bootstrap.sh` sin la marca**, que hace `vigia-admin bootstrap --resume --publish-root`: reutiliza la clave de la autoridad o **falla**, y nunca publica otra autoridad. Si falta la clave (un volumen `autoridad` mal montado o perdido), la orden termina con error y no escribe nada, ni siquiera con el depósito vacío:

```text
la clave de la autoridad no existe. En una primera instalación usa bootstrap --first-install; si ya había nodos, comprueba el volumen de la clave
```

Volver a crearla es una decisión deliberada: los nodos ya dados de alta quedarían huérfanos y habría que registrarlos de nuevo. Con la proveedora ya en la base, `bootstrap.sh --first-install` **no** lo hace (ignora la marca y falla); la vía explícita es `local/integration/admin.sh bootstrap --resume --publish-root --first-install --yes`. `test_compose_integration.py` borra la clave y comprueba que la receta falla sin publicar nada.

## Día a día

```bash
alias vigia-int='docker compose -f compose.integration.yml --env-file local/integration/.env --profile app'
vigia-int up -d --wait          # arranque (tras reiniciar el servidor: Docker los levanta con restart: unless-stopped)
vigia-int ps
vigia-int stop                  # parada
vigia-int down                  # parada y borrado de contenedores; los volúmenes se conservan
vigia-int down --volumes        # SOLO para empezar de cero: borra la base, la clave de la autoridad y los secretos
local/integration/admin.sh rotate-key catalog --operator <id>    # vigia-admin; fuerza la copia de LocalStack
```

Dar de alta un nodo: `docker compose ... run --rm -T vigia-admin python /integration/seed.py issue-code` declara el nodo en una zona libre (crea la siguiente zona si no queda ninguna) y escribe una línea JSON con el `enrollment_code` de un solo uso; el nodo se da de alta con él por `https://app.<zona>/api/nodes/enrollment` y late por `https://nodes.<zona>/api/nodes/heartbeats`. (La guía de alta por SCR-07 es VIG-408.)

## Reiniciar sin perder las credenciales de nodo

LocalStack comunitario guarda todo en memoria: al reiniciar pierde los depósitos de S3, los secretos de Secrets Manager y la clave KMS `vigia-secrets`. La persistencia nativa (`PERSISTENCE=1`) es de pago y esta edición la ignora (comprobado con la 4.14.0). Perder eso rompería más que las credenciales de nodo: sin la clave KMS nadie descifra el segundo factor de las personas, y sin los secretos de firma `vigia-api` no arranca.

Se resuelve sin pago y sin AWS real, dentro de LocalStack (`local/integration/localstack/state.py`):

| Qué | Dónde vive | Cómo vuelve tras un reinicio |
|---|---|---|
| Clave de la autoridad de nodos | volumen `autoridad`, `0600` (firmante por archivo, VIG-382) | no pasa por LocalStack |
| Clave KMS `vigia-secrets` (`alias/vigia-secrets`) | identificador (UUID) y material de 32 bytes, generados al azar en el volumen `estado` | se recrea con **el mismo identificador y el mismo material** (`_custom_id_` y `_custom_key_material_`) y su alias: el texto cifrado anterior se sigue descifrando |
| Secretos (base, clave del hash de origen, claves de firma, invitación) | copia `estado/localstack-snapshot.json` (`0600`) cada 10 s | se recrean con **el mismo ARN y la misma versión** (la base guarda el ARN de cada clave de firma) |
| `ca/root.pem` | la misma copia | se vuelve a escribir |
| Depósitos y centinela de salud | se recrean | — |
| Objetos de `vigia-evidence` (clips, adjuntos del cierre y documentos de planta) | espejo en el volumen `almacen` (TASK-608, abajo) | se vuelven a subir con los mismos bytes, suma, tipo y metadatos antes de dar sano |

Si falta `kms-secrets.material` y el volumen `estado` ya tiene otros archivos, `init` se detiene con `kms_material_missing` y no crea otro material (la clave volvería con el mismo identificador y otro material, y el segundo factor de las personas quedaría ilegible sin ningún error de arranque): restaura el volumen, o vacía `estado` entero si es una primera instalación deliberada.

El contenedor no queda sano hasta terminar `restore`, y no guarda nada hasta entonces (un arranque que falló no sustituye una copia buena por otra vacía).

**Qué se pierde:** los objetos de `vigia-archive` (los paquetes exportados se regeneran), las versiones anteriores de un objeto o de un secreto, y lo escrito en los 10 s anteriores a una caída o un reinicio (`bootstrap.sh` y `admin.sh` fuerzan una copia al terminar, y los secretos solo cambian con esas órdenes). No hay gancho de parada: LocalStack ya no atiende la API cuando lo ejecuta (probado, 503). La copia no sustituye al respaldo de los volúmenes:

```bash
# Respalda la clave de la autoridad de nodos y los secretos (no van en pg_dump). Guárdalo fuera del servidor.
docker run --rm --user 0 --entrypoint sh -v vigia-integration_autoridad:/ca:ro -v vigia-integration_estado:/state:ro -v "$HOME":/out vigia-platform:integration \
  -c 'umask 077 && tar czf /out/vigia-integracion-secretos.tgz /ca /state'   # en tu HOME, fuera del repositorio; usa la imagen local, sin descargar nada
```

### Espejo de `vigia-evidence` en el volumen `almacen` (TASK-608, A-130)

Solo lo monta `localstack` (`/almacen`); va aparte de `estado` para poder vaciarlo sin tocar los secretos ni la autoridad.

- **Qué guarda:** la versión vigente de cada objeto de `vigia-evidence` (clips de los hallazgos y adjuntos del cierre), nunca `vigia-edge`, `vigia-archive` ni el centinela de salud. Cada blob es `objetos/<sha256>` (`0600`), escrito solo tras comprobar que su SHA-256 es la que declara el almacén; `indice.json` (`0600`, atómico) dice por clave la suma, el tamaño, el tipo, los metadatos de usuario y el `ETag`. Un objeto sin suma SHA-256 de objeto entero no se copia (la plataforma tampoco lo leería).
- **Cuándo:** el mismo bucle de 10 s, y solo lo nuevo o cambiado (por `ETag` y tamaño). Una clave que la plataforma borró sale del índice, y su blob si nadie más lo usa, pero solo cuando la restauración de este arranque ya terminó: el espejo no resucita lo purgado y tampoco toma por borrado lo que aún no se restauró.
- **Al arrancar:** `state.py restore` sube cada clave del índice que falte, con `ChecksumSHA256`, el tipo y los metadatos, **antes** de dar sano. Un blob cuya suma no es la del índice no se sube y deja `objeto_corrupto: objetos=<n>` en el registro; la plataforma lo verá como evidencia ilegible. Con el tope lleno la restauración tarda unos 25 s (256 MiB en 2,8 s, medido): cabe en la ventana del healthcheck.
- **Tope:** `VIGIA_ALMACEN_MAX_BYTES` (2 GiB). Al llegar no copia nada nuevo, no borra nada guardado y deja una vez `almacen_lleno: omitidos=… guardados=… bytes=… tope=…` en el registro del contenedor (`docker compose … logs localstack`). Las líneas del espejo solo llevan recuentos: nunca una clave, un nombre de archivo ni un contenido.
- **Privacidad:** guarda lo mismo que el almacén (clips difuminados por construcción y adjuntos declarados sin personas identificables), y las bajas de la plataforma se reflejan.
- **Vaciarlo a propósito** (las evidencias desaparecen también de LocalStack, que no guarda nada en disco):

  ```bash
  docker compose -f compose.integration.yml --env-file local/integration/.env rm --stop --force localstack
  docker volume rm vigia-integration_almacen
  docker compose -f compose.integration.yml --env-file local/integration/.env --profile app up -d --wait
  ```

## Copia y restauración de la base

```bash
local/integration/backup.sh                       # escribe ~/vigia-integration-backups/vigia-<fecha UTC>-<pid>.dump (0600)
local/integration/restore.sh --yes <copia.dump>   # SUSTITUYE la base; para y vuelve a levantar el perfil app
```

Cada copia lleva al lado el espejo de `vigia-evidence`: `vigia-<fecha UTC>-<pid>.almacen.tar` (`0600`, tomado con el cerrojo de `state.py` y leído entero con `tar -tf`), con la misma retención. `restore.sh` lo comprueba antes de tocar nada, guarda el vivo en `previa-<fecha>-<pid>.almacen.tar` y, tras la base, sustituye el volumen con `localstack` parado; al levantarlo, `state.py restore` sube los objetos. Una copia sin `.almacen.tar` (anterior a TASK-608) restaura solo la base.

Copia diaria por `cron` en el host (retiene 14 días; `VIGIA_BACKUP_DIR` y `VIGIA_BACKUP_KEEP_DAYS` lo cambian):

```cron
# antes, una vez: mkdir -p ~/vigia-integration-backups   (si no existe, el shell falla antes de ejecutar el guion)
0 3 * * * cd /ruta/a/vigia-platform && local/integration/backup.sh >> ~/vigia-integration-backups/backup.log 2>&1
```

`backup.sh` escribe cada copia en un temporal propio y la publica solo tras leerla **entera** con `pg_restore --file=/dev/null` (`--list` solo lee el índice y da 0 con una copia truncada por el final); dos copias a la vez no se pisan. `restore.sh` no borra nada hasta haber comprobado la copia nueva y guardado la viva: la lee entera, la restaura de prueba en una base temporal (`vigia_restore_check`), guarda la base viva en `previa-<fecha>-<pid>.dump` (en el mismo directorio, sin borrado automático) y solo entonces para la aplicación, corta las conexiones y usa `pg_restore --create --clean --if-exists` (borra y recrea la base con los permisos de base que dejó `nuc_0001`; con las tablas particionadas, `--clean` sobre la base viva falla). Si esa restauración falla, restaura la copia previa y termina con `error[restore_failed]`. Los roles son del servidor, no de la base: en un servidor nuevo, `up -d --wait` y `docker compose ... run --rm vigia-migrate` los crean antes del primer `restore.sh`. La copia **no** lleva la clave de la autoridad ni los secretos: respáldalos aparte (arriba).

### Fotos del episodio en la base y en las copias (A-112, A-128)

`fleet.episode_photo` guarda dos clases de foto difuminada, por `zone_mode`:

- **`commissioning`** (la sombra, SCR-06): sin cambios respecto de A-112. Vencen a los `VIGIA_EPISODE_PHOTO_RETENTION_DAYS` (30) y la purga diaria (`purge_episode_photos`, 04:00 UTC) borra **todas** las de una zona al aprobarse su compuerta de uso. Para que no queden en disco tras ese paso a `productive` sigue valiendo la receta de A-112 («Precisiones del 13-11»): la purga, `VACUUM` de `fleet.episode_photo` y `CHECKPOINT`; las copias anteriores las conservan hasta su propia retención.
- **`productive`** (la foto del hallazgo, TASK-588): **no** se purgan al aprobar la compuerta de uso ni al volver a aprobarla. Se conservan según su caso (R-3): confirmado o sin respuesta, 5 años; si no quedó como riesgo confirmado, 1 año; nunca menos de 30 días desde el último cambio, y un confirmado abierto, hasta que se cierre. No se configura. El borrado diario va en lotes pequeños y deja su constancia en la auditoría (`finding_photos_deleted`); si no puede saber en qué va el caso, conserva la foto y lo anota (`finding_photos_kept`). `VIGIA_FINDING_PHOTO_RETENTION_DAYS` ya no se lee: si hubiera que volver a una imagen anterior, se quita del `.env` antes de arrancarla (sin ella no borra ninguna). Las copias diarias las incluyen; la retención de las copias solo borra copias viejas, no estas fotos de la base.

### Trozos originales cifrados de la foto (contrato v1.8.0, difuminado reversible)

Desde v1.8.0 la foto puede traer `reversal_patches`: el recorte original de cada zona difuminada, cifrado en el nodo con la llave **pública** del mes. Se guardan como dato opaco en la tabla hija de la foto (`gob_0058`), **nunca se sirven** (consola, expediente, exportación) y el borrado diario (`purge_episode_photos`) quita su fila con la foto o a los **12 meses de `frame_at`** (el mes de su llave). Si la suma de un trozo no cuadra o su llave no es del mes de la recepción ni del anterior, la foto se acepta **sin** trozos y queda `reversal_patches_dropped` en la auditoría con el motivo.

**Lo que el borrado de la fila no hace:** las copias de la base (`backup.sh`) conservan el cifrado hasta su propia retención. Esas copias solo quedan ilegibles cuando se **destruye en la bóveda la llave de ese mes** (procedimiento mensual, abajo) y no queda ninguna copia del almacén de la bóveda que todavía la tenga.

## Bóveda de llaves de la reversión (`boveda`, OpenBao)

La llave **privada** de cada mes (`reversion-AAAA-MM`, RSA-4096, motor Transit) vive solo en la bóveda: quien tenga el token de la plataforma le pide que abra y recibe la clave de un trozo, nunca la llave. Hoy no hay ninguna pantalla ni orden que lo pida (vendrán el lote de entrenamiento y la apertura del administrador, como **herramienta aparte**: el token nunca se monta en `vigia-api` ni en `vigia-worker`). El puerto es `vigia_platform.shared.reversal_vault`.

- **Sin puertos**, solo en la red `interna`; almacén integrado en el volumen `boveda`. La auditoría va declarada en `boveda/bao.hcl`, en un archivo **fuera del almacén** (`/openbao/logs/auditoria.log`, volumen `boveda-auditoria`); `inicializar.sh` comprueba que está activa. En productivo, con TLS y alcanzable solo por la herramienta que abre.
- **Arranca siempre sellada** y está sana sellada: nada del día a día depende de ella (el nodo cierra con las públicas que ya tiene y la plataforma guarda).
- **El primer `bootstrap.sh` con la bóveda la descarga**: `up -d --wait` levanta también `boveda` (sin perfil), así que la imagen de OpenBao (por digest) tiene que poder bajarse o estar ya en la máquina (`docker pull` antes, si la red no es segura). No necesita estar inicializada ni abierta para que el arranque termine: su chequeo de salud solo falla si no responde.
- **Primera vez** (con la infraestructura en marcha): `local/integration/boveda/inicializar.sh`. Inicializa con una sola llave maestra, abre, comprueba la auditoría, activa Transit, crea las llaves de este mes y los 23 siguientes, escribe la política `plataforma-reversion` (abrir con `transit/decrypt/reversion-*`, leer `transit/keys/reversion-*` y renovarse) y el rol `plataforma`, crea el token y hace la prueba negativa: todo lo demás (cifrar, recifrar, rotar, respaldar, exportar, borrar o crear llaves, crear tokens, leer `sys/`, sellar) tiene que fallar con **403 `permission denied`**. Repetirla no rehace nada; pide la llave maestra (`--desde-archivo` la lee de `inicio.json`). `--comprobar` repite solo la prueba negativa.
- **Sin token raíz guardado**: `inicializar.sh` revoca el de `init` al terminar. Cuando hace falta uno (repetir `inicializar.sh`, `destruir_mes.sh`), los guiones lo generan de un solo uso con la llave maestra y lo revocan al acabar (`boveda/comun.sh`, `raiz_temporal`). OpenBao 2.7 ya no permite ese flujo sin autenticarse por la red (`disable_unauthed_generate_root_endpoints`, CVE-2026-5807), así que `bao.hcl` abre un **socket unix de administración dentro del contenedor** (`/tmp/bao-admin.sock`, sin publicar fuera del contenedor) y solo ahí se permite: lo alcanza solo quien ya puede `docker exec` en el contenedor. A mano: `docker compose … exec boveda sh`, `export BAO_ADDR=unix:///tmp/bao-admin.sock` y `bao write -f sys/generate-root/attempt` (da `nonce` y `otp`), `bao write sys/generate-root/update nonce=<n> key=-` con la llave por la entrada estándar (da `encoded_token`), y se decodifica con el OTP (base64 y XOR, como hace `raiz_temporal`). Revócalo al terminar (`bao token revoke -self`).
- **El token de la plataforma** es periódico de 30 días (rol `plataforma`), que es su propio tope: si nadie lo renueva en 30 días, caduca. No se toca el tope global de los tokens. `abrir.sh` lo renueva cada vez que abre; si caduca, `inicializar.sh` lo detecta, lo explica y lo rehace.
- **Dónde quedan los secretos** (nunca en git ni en la composición): `~/.local/state/vigia-integration/boveda/` (`VIGIA_BOVEDA_CLAVES` cambia la ruta), carpeta `0700`: `inicio.json` (**solo la llave maestra**, `0600`), `plataforma.token` (`0600`) y `publicas/*.pem` (las públicas, no son secreto). **Lleva `inicio.json` fuera de la máquina**: una copia el administrador y otra el dueño; después puede borrarse del disco.
- **Tras cada reinicio**: `local/integration/boveda/abrir.sh`. Pide la llave maestra sin eco; solo la lee de `inicio.json` con `--desde-archivo`.

### Copias de la bóveda

- **Sí**: la llave maestra (fuera de la máquina, administrador y dueño) y las públicas (`publicas/`).
- **No** se respalda el volumen `boveda` (el almacén raft) con retención larga: una copia vieja del almacén conserva las llaves de los meses ya destruidos y anularía su destrucción. Si se copia el volumen (por ejemplo, para mover la bóveda de máquina), esa copia **vive menos de 30 días** y se borra.
- Perder el almacén sin copia deja ilegibles los trozos guardados: es el precio de que la destrucción mensual sea real. El entrenamiento usa los trozos de los últimos meses, no un archivo histórico.
- La auditoría (`boveda-auditoria`) sí se puede conservar más: no lleva llaves.

### Procedimiento mensual: destruir la llave del mes que cumple 12 meses

El primer día hábil de cada mes, el administrador, con la bóveda abierta:

```bash
local/integration/boveda/destruir_mes.sh AAAA-MM      # el mes de hace 12 meses (p. ej. en 2027-12, 2026-12)
```

Pide teclear `reversion-AAAA-MM` como confirmación (o `--confirmar reversion-AAAA-MM`) y la llave maestra (o `--desde-archivo`). Se niega con un mes de menos de 12 meses (`--antes-de-plazo` lo salta solo en un ensayo, con `VIGIA_BOVEDA_ENSAYO=1`). Cierra un texto de prueba con esa llave, comprueba que abre, la destruye (`deletion_allowed` y borrado), comprueba que lo cerrado ya no abre y que la llave no existe, y borra su pública. Es irreversible. Después, borra cualquier copia del volumen `boveda` de más de 30 días.

## Evidencias, adjuntos del cierre y documentos de planta por el relevo firmado (TASK-607, A-130)

El navegador no alcanza `http://localstack:4566`, y LocalStack **no se publica** (A-108: el mismo servicio sirve `ca/root.pem` de `vigia-edge` sin autenticar y LocalStack no protege nada con credenciales). Por eso, **solo aquí** (`VIGIA_STORE_RELAY=1`, que fuera de `local` e `integration` impide arrancar), las URL firmadas del depósito `vigia-evidence` apuntan al **mismo origen** de la aplicación: `https://app.<zona>:8443/store-relay/object?token=…`. La API comprueba el token y habla con LocalStack por la red `interna`.

- **El token** es la capacidad, como una URL de S3: depósito, clave, versión, método, vencimiento (≤ 5 min la lectura de evidencias, ≤ 15 min la de adjuntos y la subida), tipo, suma y disposición, firmados con HMAC-SHA256. La clave son 32 bytes que `init` genera en `estado/store-relay.key` (`0600`) y `localstack/state.py` publica como el secreto `vigia/integration/store-relay/key` (`VIGIA_STORE_RELAY_SECRET`); las dos réplicas de la API leen la misma.
- **Lectura** (`GET`/`HEAD`, con un rango `bytes=a-b`): la versión fijada al conceder la lectura, nunca otra. **Subida** (`PUT`): **solo** adjuntos de cierre (hasta 10 MiB) y los documentos de `POST /documents` —política de la planta, captura del montaje, acta de alcance y acuerdo escaneado— (hasta 20 MiB), con el tipo, la suma y los metadatos firmados. La URL solo admite los bytes concedidos; la concesión se consume una vez, en el registro que cita el documento. La consola no descarga estos documentos: ninguna ruta los sirve, tampoco con S3. Los clips del nodo siguen sin subida (A-108): con el relevo, `POST clip-uploads` los rechaza de forma **permanente** (`schema_invalid` 422 en `clip_id`), ver abajo.
- **Nunca** sirve `vigia-edge`, `vigia-archive` ni una clave `ca/`, aunque el token sea auténtico. Un token alterado, vencido, de otro método o de otro depósito da 403 sin decir por qué; la causa va a la métrica `store_relay_requests_total{method, outcome}`.
- Ni el balanceador ni la API registran la consulta: el token y la clave del objeto no aparecen en ninguna línea. La política de contenido no cambia (`'self'` en `media-src` y `connect-src`; `VIGIA_CSP_STORE_ORIGINS` sigue vacío).

Comprobación tras desplegar: abre en SCR-08 el hallazgo de prueba (el clip se reproduce y se puede buscar) y sube un adjunto en el cierre y, en SCR-05, el documento de la política (los dos salen sin «El almacén no recibió el archivo»). En el registro del balanceador, las líneas del relevo dicen `"path": "/store-relay/object"` sin consulta. Desde TASK-608, los objetos de `vigia-evidence` sobreviven a un reinicio de LocalStack (espejo en `almacen`, arriba).

## Confiar en la raíz del balanceador desde un navegador de planta

El certificado de servidor de `app.` y `nodes.` lo crea una vez `vigia-mtls-edge` (`init-cert`, con los nombres de `VIGIA_DOMAIN` y la IP de `VIGIA_EDGE_BIND`) y persiste en el volumen `borde`. La raíz que firma ese certificado no es la de los nodos: es `edge-ca.pem`, y hay que repartirla a los navegadores y a los nodos:

```bash
docker compose -f compose.integration.yml --env-file local/integration/.env --profile app cp vigia-mtls-edge:/edge/edge-ca.pem ./edge-ca.pem
```

Impórtala como autoridad de confianza en el navegador de la persona (Firefox: «Autoridades» en Certificados; Chrome/Edge: almacén de raíces del sistema) y entrega el mismo archivo al nodo para que verifique `nodes.`. Su clave no se guarda: para renovar el certificado de servidor (cambió la IP o la zona de nombres) borra el volumen `borde` (`down`, `docker volume rm vigia-integration_borde`), vuelve a levantar y reparte la raíz nueva.

## Lo que este entorno no hace

- **Clips por almacén desde el nodo: no funcionan, y es una decisión del dueño.** LocalStack no publica ningún puerto y `ClipUploadGrant.upload_url` debe ser `https` y alcanzable por el nodo. Hasta el 09-12, `POST clip-uploads` respondía `503 storage_unavailable` (reintentable) en cada intento: el nodo reintentaba sin saber que nunca funcionaría, cada 503 sumaba a su cortacircuitos y su cola FIFO se trababa detrás de los registros con clip. Desde entonces, con `VIGIA_STORE_RELAY=1` (`RuntimeConfig.stores_node_clips` es falso) la concesión responde `422 schema_invalid` con `field = clip_id` y `retryable = false`: el nodo (vigia-nodo c562934, cliente de `vigia-contracts` v1.7.0) no reintenta, no cuenta un fallo para el circuito y pasa el registro **entero** (episodio o evento de observabilidad) a su cola muerta con el código `schema_invalid`. No llega a la plataforma sin clip, pero no se pierde: `export-dead-letters --out <archivo-nuevo.json> --requeue --cause schema_invalid` lo exporta y lo devuelve a la cola cuando haya almacén. Alta y latido sí funcionan. TASK-562 (SCR-06, clip de verificación) lo necesita y TASK-546 (VIG-407) no lo incluye: ampliarla con un `https` de almacén en la tailnet (otro puerto publicado y su ACL) o acotar TASK-562 queda por decidir; **este PR no abre ese puerto**.
- **La prueba de Docker no corre en el CI.** Se salta (9 omitidas, con el motivo «falta la imagen») porque construir la imagen exige la clave de despliegue de `vigia-contracts` y el CI no la tiene en esa ruta; tampoco se tocó `.github/workflows`. Si debe correr, hace falta un trabajo (nocturno, en el runner propio, con la imagen construida y `VIGIA_PLATFORM_IMAGE`) que decide el dueño. En el CI sí corren las pruebas del YAML, de los guiones con un `docker` falso y de la siembra.
- **Aplicación de página única.** La imagen la lleva (`/app/static`, la construye `backend/Dockerfile`). La verificación de VIG-393 se hizo con la de pruebas (`backend/tests/fixtures/static`): `npm ci` de `@vigia/contracts` por git+ssh falló dentro del `docker build` en el PC de la torre.
- **Contraseñas filtradas.** `vigia-api` no arranca sin el respaldo local (`VIGIA_BREACH_LIST_PATH`) y la imagen no lo trae: el `Dockerfile` no ejecuta `tools/build_pwned_top100k.py`. `init` escribe una lista **sintética de tres entradas** (la de las pruebas), válida para datos sintéticos y que **no protege a personas reales**. Para una lista real, genérala en una máquina con red (`uv run python tools/build_pwned_top100k.py --source <lista> --format plaintext --output local/integration/pwned-top100k.txt`) y repite `up`: `init` la valida y la usa.
- **Lista de revocación.** `vigia-node-trust` (almacén de confianza de ELBv2) no existe en LocalStack comunitario; `VIGIA_NODE_TRUST_STORE_ARN` no se define y el worker no publica `ca/crl.pem`. La revocación la decide la aplicación por credencial.
- **Colector de OpenTelemetry.** No va en esta composición (es opcional en la ficha); la telemetría se queda en el registro de los contenedores.
- **Producción.** `VIGIA_NODE_CA_BACKEND=file` solo se admite en `local` e `integration` (`node_ca_backend_forbidden` en cualquier otro). Aquí no hay nada que se parezca a un despliegue de producción.
