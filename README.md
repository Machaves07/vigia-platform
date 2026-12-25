# vigia-platform

Plataforma núcleo de Vigía (U-02 a U-05): backend FastAPI + PostgreSQL, aplicación de página única y despliegue en AWS con CDK. U-02 (plataforma núcleo) está construida: expediente, identidad, auditoría, bandeja de salida, worker, orden administrativa, seis pilas de CDK y canalización. U-03 (gobernanza y flota) y U-04 (lazo de cierre, acreditación y notificaciones) también lo están, y U-05 añade la aplicación de página única en `frontend/`, servida desde la misma imagen que la API. Lo que entra en cada versión está en [CHANGELOG.md](CHANGELOG.md); los procedimientos de operación, en [docs/runbooks/](docs/runbooks/README.md).

**Sin AWS por ahora (adenda A-47)**: U-02 se cierra sin cuenta de AWS. El primer despliegue (TASK-154, VIG-98) está diferido, y los trabajos de la canalización que tocan AWS solo corren con la variable de repositorio `VIGIA_AWS_ENABLED=true`.

## Estructura

```text
vigia-platform/
  backend/                 paquete `vigia_platform` (Python 3.12, uv, hatchling)
    src/vigia_platform/
      identity/            domain, application, adapters, auth, authz
      ledger/              domain, application, adapters, chain
      catalog/             catálogo, compuertas, walk-test, admisiones (U-03)
      fleet/               flota, alta y credenciales del nodo, lista de revocación (U-03)
      node_api/            rutas del contrato del nodo bajo /api/nodes (U-03)
      loop/                lazo de cierre: bandeja, ciclo del hallazgo, proyección y asistente (U-04)
      accreditation/       exportación, paquete mensual, métricas, adopción y exposición (U-04)
      notifications/       avisos, preferencias, agrupación y correo (U-04)
      shared/              api, outbox, signing, crypto, observability, clock, runtime
    migrations/            Alembic, una sola cadena, solo hacia adelante (TASK-106 a 108)
    openapi/               especificación generada de la aplicación (U-05 genera su cliente)
    tools/                 chequeos de lint propios y guiones de verificación
    tests/                 unit, properties, examples, abuse, isolation, integration, resilience, benchmarks
  frontend/                aplicación de página única (U-05): React 19, TypeScript estricto y Vite (frontend/README.md)
  infra/                   pilas de AWS CDK en Python (TASK-144 a 150)
  docs/                    formatos del paquete y del archivo de auditoría
  docs/runbooks/           procedimientos de operación 6.1 a 6.6 (U-02), los u03-* (U-03), los u04-* (U-04), los u05-* (U-05) y contingencias
  .github/workflows/       flujos de la canalización (TASK-143 y 151)
  .github/scripts/         pasos de AWS de los flujos (tareas puntuales, salidas, barrido)
  local/                   configuración de los servicios locales (colector de OpenTelemetry)
  docker-compose.yml       entorno local: PostgreSQL 16, LocalStack y colector (TASK-103)
  Makefile                 up, down, ps, test, run, worker, migrate, admin (TASK-103)
```

Cada módulo sigue puertos y adaptadores: `domain/` nunca importa FastAPI, SQLAlchemy ni boto3. Los módulos críticos `identity.auth`, `identity.authz`, `ledger.chain`, `shared.signing` y `shared.crypto` se importan sin FastAPI ni SQLAlchemy (NFR-NUC-25); `tools/check_isolated_imports.py` lo comprueba.

## Arranque local

Requisitos: [uv](https://docs.astral.sh/uv/) y acceso de lectura a `Machaves07/vigia-contracts` (credenciales SSH de GitHub en el PC; clave de despliegue de solo lectura en la canalización).

```text
cd backend && uv sync --frozen
cd backend && uv run ruff check . && uv run ruff format --check .
cd backend && uv run python tools/lint_rules.py
cd backend && uv run mypy --strict src
cd backend && uv run pytest -q --hypothesis-profile=ci          # nocturno: --hypothesis-profile=nightly
```

`uv sync --frozen` instala Python 3.12 si hace falta (`.python-version`) y resuelve `vigia-contracts` al commit fijado en `uv.lock`. Las pruebas de integración (`-m integration`) necesitan Docker en ejecución: ver la sección siguiente.

## Entorno local con Docker

`docker-compose.yml` (TASK-103, PAT-NUC-MAN-07) levanta los mismos servicios que usan las pruebas de integración. Requisito: Docker Desktop, o Docker Engine con Compose v2, en ejecución.

| Servicio | Imagen, fijada por digest | Puertos en `127.0.0.1` |
|---|---|---|
| `postgres` | `postgres:16` (PostgreSQL 16.15), base `vigia`, usuario `vigia` | 5432 |
| `localstack` | `localstack/localstack:4.14.0`, edición comunitaria: S3 con sumas de verificación, KMS y Secrets Manager | 4566 |
| `otel-collector` | binario de `otel/opentelemetry-collector-contrib:0.161.0` (`local/otel-collector/`) | 4317 (OTLP gRPC), 4318 (OTLP HTTP) |
| `frontend` (solo con `--profile frontend`) | `node:22-bookworm-slim` con `git` y `ssh` (`local/frontend/`): `npm ci` y `vite --host`; reenvía a `VITE_API_PROXY` (por omisión `http://host.docker.internal:8000`) todo lo que no sea navegación | 5173 (`VIGIA_LOCAL_FRONTEND_PORT`) |

Sin MinIO (AGPL). Solo datos generados (NFR-CTR-43). Usuarios y contraseñas son valores fijos del entorno local, no secretos. Si un puerto está ocupado, cámbialo con `VIGIA_LOCAL_POSTGRES_PORT`, `VIGIA_LOCAL_LOCALSTACK_PORT`, `VIGIA_LOCAL_OTLP_GRPC_PORT` o `VIGIA_LOCAL_OTLP_HTTP_PORT`. El colector escribe un resumen de lo que recibe en `docker compose logs otel-collector`.

| `make` (Linux, macOS, WSL, Git Bash) | Windows sin `make`, desde la raíz del repositorio |
|---|---|
| `make up` | `docker compose up -d --wait` (o `docker compose up -d` y luego `docker compose ps` hasta ver los tres `healthy`) |
| `make ps` | `docker compose ps` |
| `make down` | `docker compose down -v` (borra también la base) |
| `make test` | `cd backend; uv run pytest -q --hypothesis-profile=ci` |
| `make run` | `cd backend; uv run uvicorn vigia_platform.shared.api.app:create_app --factory --host 127.0.0.1 --port 8000` |
| `make worker` | `cd backend; uv run python -m vigia_platform.shared.worker.main` |
| `make migrate` | `cd backend; uv run alembic upgrade head` |
| `make admin ARGS="--help"` | `cd backend; uv run vigia-admin --help` |
| `make frontend-dev` | `docker compose --profile frontend up frontend` |
| `make frontend-test` | `cd frontend; npm test` |
| `make frontend-check` | `cd frontend; npm run check` |
| `make frontend-e2e` | `cd frontend; npm run e2e` (lo completa VIG-299) |

El servicio `frontend` instala `@vigia/contracts` por `git+ssh` con el agente SSH del anfitrión (`SSH_AUTH_SOCK`, con la clave de despliegue de solo lectura cargada), que se monta en el contenedor; la clave nunca entra en la imagen. `make run` escucha en `127.0.0.1`: si el contenedor no alcanza la API por `host.docker.internal`, arráncala con `--host 0.0.0.0` o cambia `VITE_API_PROXY`. La imagen de `vigia-platform` construye la aplicación en su etapa `frontend-build` y `vigia-api` la sirve desde `/app/static`; `--build-arg APP_VERSION=<etiqueta o sha>` fija la versión de `version.json` (sin él, `dev`).

`migrate` funciona contra el entorno local. Los módulos de `run`, `worker` y `admin` ya existen (TASK-133, TASK-130 y TASK-132) y los tres piden sus dependencias a un constructor, la **raíz de composición**, que nombran `VIGIA_API_RUNTIME`, `VIGIA_WORKER_RUNTIME` y `VIGIA_ADMIN_RUNTIME` (`vigia_platform.<módulo>:<función>`, asíncrono). U-03 la implementa (A-52): `vigia_platform.shared.runtime.{api,worker,admin}:build_{api,worker,admin}_runtime`, con un registro por unidad (`shared/runtime/units.py`) que suma rutas, tipos, eventos, consumidores y tareas sin tocar la raíz. En local basta exportar las tres variables con esos valores. Sin la variable, el proceso termina sin arrancar con un mensaje que lo dice. `make admin ARGS="--help"` sí funciona: la ayuda no necesita dependencias. El detalle de U-03 está en [Gobernanza y flota (U-03)](#gobernanza-y-flota-u-03).

### Variables del entorno local

`make run`, `worker`, `migrate` y `admin` apuntan al entorno de compose con los nombres estándar que ya leen las bibliotecas: libpq y asyncpg (`PG*`), boto3 (`AWS_*`) y el SDK de OpenTelemetry (`OTEL_*`). En PowerShell, antes de los comandos de la tabla:

```powershell
$env:PGHOST = "127.0.0.1"; $env:PGPORT = "5432"; $env:PGUSER = "vigia"; $env:PGPASSWORD = "vigia_local"; $env:PGDATABASE = "vigia"
$env:AWS_ENDPOINT_URL = "http://127.0.0.1:4566"; $env:AWS_DEFAULT_REGION = "us-east-1"
$env:AWS_ACCESS_KEY_ID = "test"; $env:AWS_SECRET_ACCESS_KEY = "test"
$env:OTEL_EXPORTER_OTLP_ENDPOINT = "http://127.0.0.1:4317"
$env:OTEL_SERVICE_NAME = "vigia-api"      # vigia-worker, vigia-migrate o vigia-admin según el proceso
```

`make migrate` añade las contraseñas locales de los roles que crea la primera migración. En PowerShell, antes de `uv run alembic upgrade head`: `$env:VIGIA_DB_APP_PASSWORD = "vigia_app_local_only"; $env:VIGIA_DB_MIGRATE_PASSWORD = "vigia_migrate_local_only"`.

`make test` no exporta estas variables. Corre `pytest` en otra consola, sin ellas: `AWS_ENDPOINT_URL` redirigiría a LocalStack las pruebas unitarias con moto.

### Migraciones

Una sola cadena de Alembic para U-02, U-03 y U-04, solo hacia adelante (`backend/alembic.ini`, `backend/migrations/`):

- Revisión `<unidad>_<NNNN>`: `nuc_` (U-02), `gob_` (U-03), `laz_` (U-04). `NNNN` es la posición en la cadena, y es lo que devuelve `shared.vigia_schema_version()`. Cada unidad añade eslabones al final: `cd backend && uv run alembic revision --rev-id nuc_0002 -m "identity tables"`.
- `downgrade` lanza `NotImplementedError`. Prohibidos `DROP TABLE`, `TRUNCATE` y `DELETE` sobre tablas de solo anexar, registradas en `backend/migrations/append_only.py`. Nombres de tabla siempre con esquema.
- `cd backend && uv run python tools/lint_migrations.py` lo comprueba (reglas `MIG001` a `MIG005`). También lo corre pytest (`tests/unit/test_lint_migrations.py`).
- En AWS, la tarea `vigia-migrate` solo recibe nombres o ARN de secretos (`VIGIA_DB_MIGRATE_SECRET` y, en el primer despliegue, `VIGIA_DB_MASTER_SECRET_ARN` y `VIGIA_DB_APP_SECRET`). `vigia_platform.shared.migration_credentials` lee los valores de Secrets Manager. El modo TLS lo fijan `PGSSLMODE` y `PGSSLROOTCERT`.
- Cada imagen declara la versión mínima del esquema que necesita (`vigia_platform.shared.schema_version.MINIMUM_SCHEMA_VERSION`) y no arranca sobre uno más viejo.

### Pruebas de integración

`backend/tests/conftest.py` declara dos fixtures de sesión, `postgres_endpoint` y `localstack_endpoint` (con los generadores de `backend/tests/integration/conftest.py`), que cualquier prueba con contenedores reutiliza:

- **Por defecto**, cada corrida de pytest levanta sus propios contenedores con testcontainers, con las mismas imágenes y digests que `docker-compose.yml`, y los borra al terminar.
- **Con `VIGIA_TEST_USE_COMPOSE=1`**, las pruebas usan el entorno ya levantado con `make up` o `docker compose up -d`. Es más rápido al iterar.

```text
cd backend && uv run pytest -q --hypothesis-profile=ci -m integration tests/integration/test_localstack_checksum.py
cd backend && VIGIA_TEST_USE_COMPOSE=1 uv run pytest -q -m integration tests/integration     # bash
cd backend; $env:VIGIA_TEST_USE_COMPOSE = "1"; uv run pytest -q -m integration tests/integration   # PowerShell
```

Sin Docker, estas pruebas fallan con un mensaje; nunca se omiten en silencio.

### Resiliencia (FS-NUC-01 a 10 y dos procesos)

`backend/tests/resilience/` es el arnés de inyección de fallos (LC-NUC-34, PAT-NUC-RES-06):

- **FS-NUC-01 a 10** (`test_fs_nuc_*.py`, marcadas `integration` y `nightly`): cada escenario levanta sus propios contenedores de PostgreSQL 16 y LocalStack (las imágenes de `docker-compose.yml`, con puerto fijo) y los pausa, reinicia o detiene; bloquea puntos concretos con un intermediario TCP, o mata procesos de prueba de `vigia-api` y `vigia-worker`. Los contenedores de la sesión no se tocan. FS-NUC-10 es el ensayo de restauración sobre datos generados: copia física y WAL archivado restaurados en contenedores nuevos, verificación completa de todas las cadenas y tiempo frente al RTO de 4 h.
- **Dos procesos** (`test_two_processes.py`, solo `integration`, también en `ci`): dos `vigia-api` y dos `vigia-worker` reales tras un balanceador local (NFR-NUC-06).
- Cada escenario imprime su semilla (la de `--hypothesis-seed`; se repite con ella) y deja un informe JSON en `VIGIA_RESILIENCE_REPORT_DIR` (por defecto `backend/reports/resilience/`, fuera del repositorio), que `nightly.yml` conserva 90 días.

```text
cd backend && uv run pytest -q --hypothesis-profile=nightly tests/resilience/
cd backend && uv run pytest -q --hypothesis-profile=ci -m integration tests/resilience/test_two_processes.py
```

En WSL con Docker Desktop, si testcontainers falla con «Exec format error», exporta antes `DOCKER_CONFIG` hacia una configuración de Docker sin `credsStore`.

## Dependencia del contrato

`vigia-contracts` se consume por `git+ssh` con `#subdirectory=generated/python` (ADR-004) y **por etiqueta** (TASK-153, VIG-96), con el hash del commit de la etiqueta fijado en `uv.lock` (NFR-NUC-24):

```toml
"vigia-contracts @ git+ssh://git@github.com/Machaves07/vigia-contracts.git@v1.0.0#subdirectory=generated/python"
```

`tests/unit/test_contract_pin.py` falla si la dependencia deja de ser una etiqueta `vX.Y.Z`, si `uv.lock` no resuelve esa etiqueta al commit esperado o si el paquete instalado es otro commit. Para adoptar una etiqueta nueva se cambian a la vez `pyproject.toml`, `uv lock` y la etiqueta y el commit de esa prueba.

## Reglas de lint bloqueantes

| Regla | Qué prohíbe | Dónde |
|---|---|---|
| `S301`, `S302`, `S307`, `S506`, `TID251` | `pickle`, `marshal`, `yaml.load` inseguro y `eval` (NFR-NUC-27) | ruff, `backend/pyproject.toml` |
| `DTZ*` | `datetime` sin zona horaria (BR-NUC-47) | ruff |
| `TID251` | hora del sistema fuera de `vigia_platform.shared.clock` (PAT-NUC-RES-07) | ruff, con excepción solo para `shared/clock/` |
| `G001` a `G004` | mensaje de registro construido con `format`, `%`, `+` o f-string (NFR-NUC-17) | ruff |
| `TID251` en `src/` | registro con la biblioteca estándar (`logging.getLogger`, `logging.info`…, `logging.root`): en `src/` solo `get_logger` (NFR-NUC-17) | ruff, `backend/src/ruff.toml` |
| `VIG001` | `text()` con f-string, `%`, `.format()` o concatenación (NFR-NUC-19) | `tools/lint_rules.py` |
| `VIG002` | httpx sin `timeout=` (PAT-NUC-RES-03) | `tools/lint_rules.py` |
| `VIG003` | boto3 sin `config=` o `botocore.config.Config` sin tiempos de espera (PAT-NUC-RES-03) | `tools/lint_rules.py` |
| `VIG004` | mensaje de `get_logger` o nombre de tramo o evento que no es un literal ni una constante `Final` (NFR-NUC-17, PR-NUC-54) | `tools/lint_rules.py` |

## Observabilidad

`vigia_platform.shared.observability` (TASK-104) da el registro JSON con redacción (`get_logger`, `log_context`, `configure_logging`), las métricas con nombre fijo (`get_metrics()`, catálogo en `metrics.CATALOG` y condiciones de alarma de NFR-NUC-38 en `metrics.ALARM_CONDITIONS`) y OpenTelemetry con exportación OTLP de cola acotada hacia `localhost:4317` (`tracing.configure_telemetry`, `tracing.enable_auto_instrumentation`). El mensaje de un registro y el nombre de un tramo o de un evento son siempre constantes (VIG004): un mensaje construido en ejecución sale como `[redactado]` y un nombre de tramo sin registrar (`tracing.span_name`, `tracing.event_name`) sale como `other`. Los datos van como campos o atributos con nombre y solo salen identificadores y enumeraciones. Con el colector caído, la aplicación no espera: lo descartado se cuenta en `otel_dropped_total`.

`tools/lint_rules.py` corre también dentro de la suite (`tests/unit/test_lint_rules.py`), así que `pytest` falla si el árbol tiene una violación.

## Gobernanza y flota (U-03)

U-03 añade tres módulos al backend y las rutas del contrato del nodo, con la misma raíz de composición de U-02 (A-52). Todo lo que entra está en [CHANGELOG.md](CHANGELOG.md); los procedimientos de operación, en [docs/runbooks/](docs/runbooks/README.md).

### Arranque de los módulos

| Módulo | Qué aporta | Dónde |
|---|---|---|
| `catalog` | Catálogo de zonas y versiones, compuertas, walk-test, admisiones y actas | `backend/src/vigia_platform/catalog/` |
| `fleet` | Flota: declaración y reemplazo, alta y credenciales del nodo, lista de revocación, alarmas de flota, clips | `backend/src/vigia_platform/fleet/` |
| `node_api` | Las rutas del contrato de U-01 bajo `/api/nodes`, montadas por `node_router(PUBLISHED_NODE_ROUTES)` | `backend/src/vigia_platform/node_api/` |

Los tres procesos registran las **siete tareas periódicas** y los tipos y eventos de U-03; solo `vigia-worker` las ejecuta. El **alta** del nodo entra por `app.<dominio>` (`POST /api/nodes/enrollment`, sin certificado y con límite propio); todo lo demás va por `nodes.<dominio>` con **autenticación mutua**. Arranque local, con la raíz de composición de U-03:

```text
cd backend && VIGIA_API_RUNTIME=vigia_platform.shared.runtime.api:build_api_runtime \
  uv run uvicorn vigia_platform.shared.api.app:create_app --factory --host 127.0.0.1 --port 8000
cd backend && VIGIA_WORKER_RUNTIME=vigia_platform.shared.runtime.worker:build_worker_runtime \
  uv run python -m vigia_platform.shared.worker.main
cd backend && VIGIA_ADMIN_RUNTIME=vigia_platform.shared.runtime.admin:build_admin_runtime \
  uv run vigia-admin --help
```

La comprobación de arranque (NFR-GOB-20, BR-NUC-52) exige los **26 tipos de registro**, los **15 eventos** y las **siete tareas** de U-03: si falta uno, o una tarea cambió de cadencia, unidad o iteración, el proceso no arranca y la salida nombra lo que falta (`RegistrationIncomplete`).

### Autoridad de nodos

La autoridad es `vigia-node-ca`, una clave **ECDSA P-256** en KMS (`SIGN_VERIFY`); **la clave privada nunca existe fuera de KMS**. En **local y en las pruebas** la autoridad es **efímera** (una clave P-256 en memoria o en el KMS de LocalStack, con su raíz efímera por corrida); en un **despliegue** es la clave `vigia-node-ca` de KMS, cuyo ARN llega en `VIGIA_NODE_CA_KEY_ARN`. La plataforma publica la raíz en `vigia-edge/ca/root.pem` y la lista de revocación en `vigia-edge/ca/crl.pem` (una sola, global; D-7).

### Variables nuevas

Las de la raíz de composición (`shared/runtime/config.py`), con su valor por defecto; todas no secretas:

| Variable | Procesos | Contenido |
|---|---|---|
| `VIGIA_BULKHEAD_NODE`, `VIGIA_BULKHEAD_PERSON` | api | Tamaño de los semáforos por clase de ruta (35 y 15). `VIGIA_BULKHEAD_PERSON` por debajo del 30 % de la suma impide arrancar (NFR-GOB-19) |
| `VIGIA_DB_POOL_NODE`, `VIGIA_DB_POOL_PERSON`, `VIGIA_DB_MAX_OVERFLOW`, `VIGIA_DB_POOL_TIMEOUT_SECONDS` | api | Pool `node` (10) y `person` (5), sin desbordamiento y espera de 5 s |
| `VIGIA_DB_STATEMENT_TIMEOUT_MS` | api, worker | Tope por sentencia (10 000 en la API, 30 000 en el worker) |
| `VIGIA_THREADPOOL_SIZE` | api | Hilos del pool de CPU (Argon2id, TOTP, firmas): 4 |
| `VIGIA_NODE_CA_KEY_ARN` | api, worker (admin con `first_deploy`/`ca_rotation`) | Clave de la autoridad de nodos en KMS |
| `VIGIA_EDGE_BUCKET` | api, worker, admin | Depósito `vigia-edge` (raíz y lista) |
| `VIGIA_CRL_KEY` | worker | Clave de la lista en `vigia-edge` (`ca/crl.pem`) |
| `VIGIA_NODE_TRUST_STORE_ARN` | worker, admin | Almacén de confianza `vigia-node-trust` |
| `VIGIA_NODES_BASE_URL`, `VIGIA_ENROLLMENT_SOURCE_KEY_SECRET` | api | URL de ingesta que recibe el nodo y secreto de la clave estable del hash de origen del alta (sin ellas, el alta responde transitorio) |
| `VIGIA_DOCUMENTS_PREFIX`, `VIGIA_DOCUMENTS_MAX_BYTES` | api | Prefijo y tope de los documentos firmados |

### Tareas periódicas

Las siete de U-03 (LC-GOB-18, NFR-GOB-12), registradas por `fleet/registration.py` y ejecutadas por el worker:

| Tarea | Cadencia | Iteración |
|---|---|---|
| `detect_mute_nodes` | 60 s | por organización |
| `evaluate_fleet_alarms` | 60 s | por organización |
| `expire_enrollment_codes` | 60 s | por organización |
| `regenerate_revocation_list` | 60 s | **global** (la única, D-7) |
| `mark_orphan_clips` | 1 h | por organización |
| `alert_expiring_certificates` | diaria (03:00 UTC) | por organización |
| `expire_walk_test_sessions` | diaria (05:00 UTC) | por organización |

Cada una tiene su alarma `periodic-task-stale-<tarea>` (180 s para las de 60 s, 3 h para `mark_orphan_clips`, 72 h para las diarias).

### Perfiles de carga y conformidad

`backend/tests/load/` tiene los tres perfiles de LC-GOB-22 (NFR-GOB-06):

- **`ci`** (10 nodos, `speed_factor` 60, 5 min) corre en `ci.yml`, en el trabajo **«backend (carga ci)»**.
- **`nightly`** (100 nodos y 300 zonas, `speed_factor` 60, 30 min más la reconexión masiva) y **`soak`** (8 h a ritmo real, contra `staging-<n>`) todavía **no** tienen trabajo en `nightly.yml`/`release.yml`: los añade [VIG-171](https://linear.app/manuch/issue/VIG-171) (TASK-234) al completar la canalización de U-03. Este README no inventa su configuración; hasta entonces, el perfil `nightly` se ensaya con `VIGIA_LOAD_SCALE=smoke`.

La **conformidad** del kit de U-01 contra la plataforma corre en `nightly.yml`, en el trabajo **«conformidad de U-01 contra la plataforma»** (TASK-230, VIG-164): la suite completa del kit con `--profile nightly` contra las diez rutas de `node_api` con mTLS, comparando las métricas de la plataforma con el informe del kit (`tests/conformance/`).

### Huella SHA-256 de la raíz vigente (pendiente nº 30)

El instalador del nodo (U-06) verifica los servidores con el almacén de confianza público de la imagen base y fija `vigia-edge/ca/root.pem` en el equipo como **ancla de la cadena de la credencial de cliente** y como **confirmación de que el alta se hace contra la plataforma correcta**. Para esa confirmación hace falta la **huella SHA-256 de la raíz vigente**:

- la respuesta de emisión del código de alta ya la entrega (`node_ca_root_sha256`, una huella o dos durante una sustitución de raíz);
- el instalador también puede calcularla del paquete publicado: `openssl x509 -in ca/root.pem -noout -fingerprint -sha256`.

**Pendiente nº 30 (aditivo)**: la consola de comisionamiento debe mostrar esa huella **junto al código de alta**. Mientras no exista, la huella vigente se publica en el `README` del repositorio de configuración de sitio del cliente, no aquí. **Sin AWS por ahora (A-47)** no hay raíz publicada todavía: la huella se fija en el primer despliegue ([VIG-174](https://linear.app/manuch/issue/VIG-174), TASK-238).

## Lazo, acreditación y notificaciones (U-04)

U-04 añade tres módulos con la misma raíz de composición (A-52): cada uno trae su `registration.py` y ninguno edita `shared/runtime/units.py`. No añade servicios: todo corre en `vigia-api` y `vigia-worker`. Sus recursos de AWS están en una pila propia, `vigia-loop`, que se despliega **la última**. Lo que entra está en [CHANGELOG.md](CHANGELOG.md); los procedimientos de operación, en los [runbooks u04-7.1 a 7.6](docs/runbooks/README.md).

### Módulos

| Módulo | Qué aporta | Dónde |
|---|---|---|
| `loop` | Bandeja por zona servida desde la proyección, ciclo del hallazgo (clasificación, acción, cierre firmado, reapertura), cola de revisión, plazos, causa raíz con asistente opcional, adjuntos de cierre y validadores de texto | `backend/src/vigia_platform/loop/` |
| `accreditation` | Exportación del paquete de acreditación con verificador, paquete mensual con auditoría muestral, métricas de definición cerrada, adopción y exposición | `backend/src/vigia_platform/accreditation/` |
| `notifications` | Catálogo de avisos con urgencia y audiencia, preferencias, agrupación y resumen semanal, envío por correo y avisos de entrega | `backend/src/vigia_platform/notifications/` |

La comprobación de arranque exige los **17 tipos de registro**, los **28 eventos**, las **doce tareas periódicas**, los **seis consumidores** con su mamparo y los **dos validadores** de texto de U-04; si falta uno, el proceso no arranca y nombra la pieza (`RegistrationIncomplete`). El detalle está en el [registro de U-04](docs/runbooks/u04-registration.md); los nombres de las métricas, en [métricas de U-04](docs/runbooks/u04-metrics.md).

Los seis consumidores, con su mamparo (concurrencia por proceso, que cambia `VIGIA_LOOP_BULKHEADS`): `loop_projection` (4), `review_queue` (2), `notification_engine` (4), `assistant_worker` (2), `export_worker` (1) y `email_delivery_events` (2).

Las doce tareas periódicas, todas por organización salvo la última:

| Tarea | Cadencia (UTC) |
|---|---|
| `evaluate_deadlines`, `review_reminders`, `email_grouping` | cada hora |
| `verify_loop_projection`, `digest_weekly` (el día semanal configurado) | diaria 02:00 |
| `metrics_materialize` | diaria 03:00 |
| `monthly_package` | diaria 04:00 |
| `adoption_check` | diaria 05:00 |
| `unclosable_review_due` | diaria 06:00 |
| `interim_control_review_due` | diaria 06:00 |
| `episode_time_in_zone` (el tiempo en zona de cada episodio, A-154) | cada 15 min |
| `email_delivery_events_poll` (**global**) | cada 15 s |

Cada una tiene su alarma `periodic-task-stale-<tarea>` (26 h; 35 días `monthly_package` y `metrics_materialize`; 9 días `digest_weekly`). `rebuild_loop_projection` no es periódica: es la orden `vigia-admin rebuild-loop-projection`.

### Correo

- **Envío** por el servicio de correo de AWS con la identidad `mail.<dominio>` (DKIM gestionado, SPF, remitente de rebotes `bounce.mail.<dominio>` y DMARC `p=none` durante el piloto) y el conjunto de configuración `vigia-email-<entorno>`. El remitente es `no-responder@mail.<dominio>`. En `staging-<n>` la identidad es `mail-<entorno>.<dominio>`, sin verificar.
- **Degradación**: sin adaptador de correo o con su cortacircuito abierto, el aviso queda en la aplicación con `degraded_app_only`; la alerta de integridad comprometida se encola siempre. Tope propio de 200 correos de resumen por hora y organización.
- **Salir del arenero** es un paso bloqueante del primer despliegue: [runbook 7.5, parte A](docs/runbooks/u04-7.5-email-sandbox-and-reputation.md).

### Cola de avisos de entrega

Los avisos de entrega, rebote, queja y rechazo llegan por el tema y la cola `vigia-email-events-<entorno>` (14 días de retención), con la cola muerta `vigia-email-events-dlq-<entorno>` tras 5 recepciones, cifrados con la clave `vigia-queue`. `vigia-worker` los consume por el punto privado `vigia-vpce-sqs-<entorno>`; el consumidor `email_delivery_events` es idempotente por el identificador de mensaje del proveedor y **nunca crea avisos**. Nunca hay una ruta pública para ellos.

### Secreto del asistente, por nombre

La clave del proveedor del asistente es una sola para la plataforma y vive en el secreto **`vigia/<entorno>/assistant/api-key`**. La pila lo crea **vacío**; el dueño escribe el valor con el [runbook 7.4](docs/runbooks/u04-7.4-assistant-key-rotation.md). Solo `vigia-worker` la recibe, en `ANTHROPIC_API_KEY`; `vigia-api` nunca la ve. **Ningún valor de la clave entra al repositorio, a la canalización ni a la configuración de pruebas**: sin clave, el asistente responde `unavailable` con `no_api_key` y el resto del lazo sigue igual. No existe en `staging-<n>`.

### Variables nuevas

Todas no secretas; las lee `shared/runtime/config.py`:

| Variable | Contenido |
|---|---|
| `VIGIA_ASSISTANT_API_HOST`, `VIGIA_EMAIL_API_HOST` | Los dos únicos destinos de salida del worker (`api.anthropic.com` y `email.<región>.amazonaws.com`) |
| `VIGIA_LOOP_BULKHEADS` | `consumidor=concurrencia,…` para los seis consumidores |
| `VIGIA_ASSISTANT_MODEL` | Modelo del asistente (`claude-opus-5` por omisión o `claude-sonnet-5`) |
| `VIGIA_EMAIL_EVENTS_QUEUE_URL` | URL de `vigia-email-events-<entorno>`; sin ella, el consumidor no sondea |
| `VIGIA_EMAIL_SENDER_DOMAIN` | Dominio del remitente; sin él, en `pilot` no se registra el adaptador de correo |

`infra/stacks/compute.py` fija en `vigia-worker` `VIGIA_ASSISTANT_API_HOST`, `VIGIA_EMAIL_API_HOST` y `VIGIA_LOOP_BULKHEADS`; `VIGIA_ASSISTANT_MODEL` toma su valor por omisión. `VIGIA_EMAIL_EVENTS_QUEUE_URL`, `VIGIA_EMAIL_SENDER_DOMAIN` y la clave del asistente todavía no están en la definición de tareas: son precondiciones del primer despliegue de U-04 ([VIG-252](https://linear.app/manuch/issue/VIG-252), TASK-337).

### Convención de nombres

`<entorno>` es el valor de `VIGIA_ENVIRONMENT` (`pilot` o `staging-<n>`), el mismo con el que la pila y el código componen los nombres: ningún nombre de U-04 se inyecta aparte.

| Recurso | Nombre |
|---|---|
| Conjunto de configuración del correo | `vigia-email-<entorno>` |
| Tema y cola de avisos de entrega | `vigia-email-events-<entorno>` |
| Cola muerta del correo | `vigia-email-events-dlq-<entorno>` |
| Punto privado y su grupo | `vigia-vpce-sqs-<entorno>` y `sg-queue-endpoint` |
| Clave de las colas | `alias/vigia-queue` |
| Secreto del asistente | `vigia/<entorno>/assistant/api-key` |
| Política gestionada del worker | `vigia-loop-worker` |
| Alarmas | `vigia-<clave>`: la clave es la de `infra/stacks/loop.py` (`loop-dead-letter`, `export-stuck`, `email-bounce-rate`…), y los runbooks la citan así |
| Claves del depósito `vigia-evidence` | `org/<organización>/plant/<planta>/zone/<zona>/closure/…` (adjuntos), `org/<organización>/plant/<planta>/export/<exportación>/…` (exportaciones) y `org/<organización>/plant/<planta>/zone/<zona>/monthly/<periodo>/package.zip` (paquete mensual) |

Fuera de `pilot`, los nombres de alcance de cuenta (alarmas, alias, política) llevan además el sufijo del despliegue.

## Aplicación de página única (U-05)

U-05 añade `frontend/`: la aplicación de página única de las personas (16 pantallas, SCR-01 a SCR-16), en React 19, TypeScript 5 estricto y Vite. No añade servicios ni pilas: la etapa `frontend-build` de `backend/Dockerfile` construye la aplicación y la imagen la copia en `/app/static`, y `vigia-api` la sirve desde el mismo origen que la API (`shared/api/static.py`). La aplicación se despliega y se revierte **con la imagen**. Instalación, órdenes, pruebas, política de navegadores, presupuesto de dependencias y cómo añadir una pantalla: [`frontend/README.md`](frontend/README.md). Lo que entra está en [CHANGELOG.md](CHANGELOG.md).

### Arranque local

| Orden (desde la raíz) | Qué hace |
|---|---|
| `make frontend-dev` | Servidor de desarrollo de Vite en `:5173` en compose (perfil `frontend`), con proxy hacia `vigia-api` de `make run`; `VITE_API_MODE=mock make frontend-dev` usa MSW sin backend |
| `make frontend-test` | vitest con el perfil `ci` de fast-check |
| `make frontend-check` | Comprobaciones de `frontend/scripts/checks/` (textos, etiquetas, permisos, aviso de privacidad, MSW) |
| `make frontend-e2e` | Construcción y recorridos de Playwright contra la plataforma real local ([`frontend/tests/e2e/README.md`](frontend/tests/e2e/README.md)) |

### Lo que sirve `vigia-api`

| Ruta | Contenido | Caché |
|---|---|---|
| `/` y las rutas de pantalla | `index.html`, **solo a peticiones de navegación** (D-3); cualquier otra petición va a la API | `no-store` |
| `/assets/*` | Recursos con hash de contenido, `.br` y `.gz` según `Accept-Encoding` | `public, max-age=31536000, immutable` |
| `/version.json` | `{app_version, contract_tag, built_at}` de la construcción | `no-store` |

Una imagen sin la etapa `frontend-build` arranca sin aplicación (`/version.json` en `404`); una construcción no servible detiene el arranque. La variable `VIGIA_STATIC_DIR` cambia el directorio (por omisión `/app/static`), y `VIGIA_CSP_STORE_ORIGINS` añade el depósito de evidencias a `media-src` y `connect-src` de la política de contenido.

### Despliegue y observación

- **Comprobaciones de despliegue** (`backend/tools/deploy_checks.py`, VIG-319): la nº 8 en `staging-<n>` (recorrido de Playwright con la organización sintética y cero violaciones de la política de contenido) y la nº 9 en `pilot` (`GET /` con `vigia-app`, `/version.json` con el `app_version` de la release, paquete inicial `immutable` y la comprobación `vigia-app-index` en `OK`). Las dos se ensayan sin AWS contra el mundo local (VIG-352).
- **Alarma `vigia-app-index-unhealthy`**: la comprobación de Route 53 `app-index` busca `app_version` en `/version.json` (adenda A-49). Panel «Aplicacion (n 12)» del tablero `vigia-pilot`, con `health_ready` por `app_version`.
- **La interfaz no instrumenta ni alerta** (NFR-APP-29 y 40): todo se observa en el servidor. Cada error que ve una persona lleva su `correlation_id` copiable (NFR-APP-41), que soporte busca en los registros con el [manual de soporte](docs/runbooks/u05-soporte-correlation-id.md).
- **Canalización**: el trabajo `frontend` de `ci.yml` (VIG-294) y el `frontend-nightly` de `nightly.yml` (VIG-337) los fusiona el dueño; hasta entonces, la imagen `arm64` de `ci.yml` ya construye la etapa `frontend-build`.

Procedimientos: [runbooks u05-6.1 a 6.4](docs/runbooks/README.md#índice).

## Variables de configuración

Cada proceso lee su configuración del entorno **una vez**, al arrancar, con un modelo estricto de Pydantic (`extra="forbid"`). Si falta una variable obligatoria o no es válida, el proceso no arranca. Ningún secreto, clave ni `.env` entra al repositorio. En AWS, las tareas solo reciben **nombres o ARN** de secretos y claves (`infra/stacks/compute.py`), nunca sus valores. Las del entorno local están en «Variables del entorno local».

| Variable | Procesos | Obligatoria | Contenido |
|---|---|---|---|
| `VIGIA_ENVIRONMENT` | api, worker, admin, migrate | Sí | `local`, `test`, `staging-<n>` o `pilot` |
| `VIGIA_SECRETS_KEY_ARN` | api, worker | Sí | Clave KMS `vigia-secrets` del cifrado de sobre |
| `VIGIA_API_RUNTIME`, `VIGIA_WORKER_RUNTIME`, `VIGIA_ADMIN_RUNTIME` | api, worker, admin | Sí | Constructor de dependencias `vigia_platform.<módulo>:<función>` (raíz de composición) |
| `VIGIA_HEALTH_SENTINEL_KEY` | api, worker | No (`health/ready-sentinel`) | Objeto centinela del depósito de evidencias que consulta `/health/ready` |
| `VIGIA_PUBLIC_ORIGIN` | api, admin | No | `https://app.<dominio>`: origen exigido por la barrera anti-falsificación y base del enlace de invitación. Sin él, toda petición que cambia estado con `Origin` se rechaza |
| `VIGIA_CSP_STORE_ORIGINS` | api | No | Orígenes del almacén para `media-src` y `connect-src`, separados por espacios |
| `VIGIA_STATIC_DIR`, `VIGIA_VERIFIER_PATH` | api | No | Construcción de la aplicación de página única y `tools/vigia_verify.py`, cuyo SHA-256 publica `/.well-known/vigia-verifier` |
| `VIGIA_API_PORT`, `VIGIA_FORWARDED_ALLOW_IPS` | api | No (8000; ninguna) | Puerto y redes del balanceador de las que se aceptan cabeceras `X-Forwarded-*` |
| `VIGIA_WORKER_HEALTH_PORT` | worker | No (8001) | Puerto de la sonda de salud del worker |
| `VIGIA_PROVIDER_ORGANIZATION_ID` | admin | Todas las órdenes salvo `bootstrap` | La organización proveedora que imprimió `bootstrap` |
| `VIGIA_ENROLLMENT_SOURCE_KEY_SECRET` | api y admin | En AWS | Nombre del secreto con la clave del hash de origen del alta. Lo crea `bootstrap`; sin él, el alta de nodos falla cerrada |
| `VIGIA_BOOTSTRAP_INVITATION_SECRET` | admin | No (`vigia/<entorno>/bootstrap/invitation`) | Secreto de un solo uso donde queda el enlace de invitación |
| `VIGIA_NODE_CA_KEY_ARN`, `VIGIA_EDGE_BUCKET`, `VIGIA_ROOT_CERTIFICATE_KEY` | admin | Con `first_deploy=true` o `ca_rotation=true` | Clave de `vigia-node-ca`, depósito de borde y `ca/root.pem` |
| `VIGIA_ARCHIVE_BUCKET` | admin | Para `restore-audit-partition` | Depósito `vigia-archive` |
| `VIGIA_DB_MIGRATE_SECRET`; `VIGIA_DB_MASTER_SECRET_ARN` y `VIGIA_DB_APP_SECRET` | migrate | En AWS; los dos últimos solo en el primer despliegue | Secretos de los roles de la base. En local, `PG*` y las contraseñas `VIGIA_DB_APP_PASSWORD` y `VIGIA_DB_MIGRATE_PASSWORD` |
| `VIGIA_LOG_LEVEL` | todos | No | Nivel del registro JSON |
| `PGSSLMODE`, `PGSSLROOTCERT` | migrate y conexiones a la base | En AWS | Modo TLS de la conexión con RDS |

La definición de tareas de `infra/stacks/compute.py` fija además variables que la **raíz de composición** de U-03 lee al arrancar: `VIGIA_DB_APP_SECRET` de api y worker, `VIGIA_EVIDENCE_BUCKET`, `VIGIA_SIGNING_SECRET_PREFIX`, `VIGIA_METRICS_NAMESPACE`, `VIGIA_SERVICE`, los ajustes de la API y del worker (`VIGIA_UVICORN_WORKERS`, `VIGIA_BULKHEAD_*`, `VIGIA_DB_POOL_*`, `VIGIA_THREADPOOL_SIZE`) y los de la flota (`VIGIA_NODE_CA_KEY_ARN`, `VIGIA_EDGE_BUCKET`, `VIGIA_CRL_KEY`, `VIGIA_NODE_TRUST_STORE_ARN`). El detalle está en [Gobernanza y flota (U-03)](#gobernanza-y-flota-u-03).

## Orden administrativa `vigia-admin`

`vigia-admin` (LC-NUC-07, TASK-132) hace las operaciones sin interfaz del operador del proveedor. Llama a los mismos servicios de aplicación que la API. La salida es **una línea JSON** con identificadores, nunca enlaces ni contraseñas. `--dry-run` valida y muestra lo que haría sin escribir nada. `uv run vigia-admin <orden> --help` da la ayuda de cada orden.

| Orden | Para qué | Runbook |
|---|---|---|
| `bootstrap [--resume] [--publish-root]` | Organización proveedora, primer `platform_operator` por invitación, claves Ed25519 por propósito, clave del hash de origen del alta y raíz de `vigia-node-ca` | Primer despliegue (TASK-154) |
| `create-organization --operator …` | Organización cliente, su primera planta y su primer administrador | Primer despliegue |
| `rotate-key <propósito> --operator …` | Rotación de la clave de firma de `catalog`, `gate`, `live_view_token`, `key_set` o `checkpoint` | [6.4](docs/runbooks/6.4-key-rotation.md) |
| `rotate-node-ca --new-key-id … --operator …` | Paquete de dos raíces de `vigia-node-ca`, solo con `ca_rotation=true` | [6.4](docs/runbooks/6.4-key-rotation.md) |
| `replay-dead-letter <evento> <consumidor> --operator …` | Reentrega de una entrega de la cola muerta | [6.3](docs/runbooks/6.3-dead-letter-replay.md); consumidores de U-04, [7.2](docs/runbooks/u04-7.2-dead-letter-replay.md) |
| `rebuild-loop-projection --organization … --plant … --operator …` | Reconstrucción de la proyección del lazo de una planta desde el expediente (U-04) | [7.1](docs/runbooks/u04-7.1-loop-projection-rebuild.md) |
| `declare-unrecoverable-attachment --organization … --plant … --attachment … --sha256 … --detected-at … --operator …` | Declara no recuperable un adjunto de cierre perdido sin versión anterior (U-04) | [7.3](docs/runbooks/u04-7.3-lost-closure-object.md) |
| `create-partitions --until AAAA-MM --operator …` | Particiones mensuales por adelantado | [Contingencia de subparticionado](docs/runbooks/subpartitioning-contingency.md) |
| `restore-audit-partition <objeto> --sha256 … --output …` | Descarga, verifica y extrae un archivo de auditoría (solo lectura) | [6.5](docs/runbooks/6.5-audit-archive-and-restore.md) |
| `record-restore-drill --result ok\|failed --operator …` | Registra el ensayo de restauración y reinicia su alarma | [6.1](docs/runbooks/6.1-quarterly-restore-drill.md) |

Códigos de salida: `0` hecho, `1` configuración o error inesperado, `2` uso incorrecto, `3` sin confirmación, `4` rechazo de la operación, `5` dependencia no disponible (reintentable). En local: `make admin ARGS="…"`. En un despliegue, como tarea puntual de ECS: `python .github/scripts/staging.py run-task --environment pilot --task admin -- vigia-admin …` (detalle en [runbooks](docs/runbooks/README.md#cómo-lanzar-vigia-admin-y-vigia-migrate-en-un-despliegue)).

## Flujo de release

Los flujos están en `.github/workflows/` (TASK-143 y TASK-151). Los trabajos que tocan AWS (federación con `vigia-deploy`, ECR, `cdk deploy`) solo corren con la variable de repositorio `VIGIA_AWS_ENABLED=true` (adenda A-47). Sin ella, `release.yml` ensaya hasta donde no hace falta AWS y lo dice en el resumen.

1. **`ci.yml`**, en cada PR listo (no en borradores), con once checks:
   - escaneo de secretos;
   - backend (lint, tipos y pruebas sin integración): ruff, `lint_rules`, `mypy --strict` y pytest;
   - backend (pruebas de integración) y backend (pruebas de integración, segunda mitad): la integración partida por directorio en dos trabajos paralelos (`tests/properties` en la segunda, el resto en la primera; `tests/unit/test_ci_split.py` exige que no falte ni se repita ninguno);
   - backend (carga ci): el perfil `ci` de `tests/load`;
   - cobertura (≥ 90 % en `identity` y `ledger`, ≥ 80 % global);
   - dependencias (licencias y `pip-audit`);
   - imagen `arm64` (construcción, auditoría, arranque y escaneo, sin publicarla);
   - flujos (`actionlint`);
   - infra (pruebas y `cdk synth`);
   - arranque de la imagen N-1 contra el esquema N.

   La definición manda: `.github/workflows/ci.yml`.
2. **`nightly.yml`**, cada noche sobre `main`: propiedades con el perfil `nightly`, bancos, volumetría, resiliencia FS-NUC-01 a 10 con el ensayo de restauración y conformidad.
3. **`release.yml`**, a mano (`workflow_dispatch`) sobre un commit con el nocturno verde. Entradas: `version` (`X.Y.Z`), `dry-run` (verdadero por omisión) y `soak`.
   1. Construye y publica la imagen por digest y calcula el `cdk diff`.
   2. Levanta `staging-<n>` efímero: despliega, migra, ejecuta `vigia-admin bootstrap` y las comprobaciones de despliegue (`backend/tools/deploy_checks.py`).
   3. Destruye `staging-<n>` siempre.
   4. Pide la **aprobación del dueño** en el entorno de GitHub `pilot`, despliega, migra, verifica salud, humo y 15 minutos de alarmas, y crea la etiqueta `vX.Y.Z`.
   5. Cada etiqueta lleva su sección en [CHANGELOG.md](CHANGELOG.md).
4. **`rollback.yml`**, a mano: devuelve `vigia-api` y `vigia-worker` al digest anterior (entradas `digest` y `verifier-sha256`) y repite la verificación posterior. El esquema ya migrado se queda: las migraciones son solo hacia adelante.
5. **`trust-store.yml`**, a mano: respaldo para añadir una versión de `ca/crl.pem` al almacén de confianza `vigia-node-trust` (entrada `crl-version`).
6. **`staging-sweeper.yml`**, cada noche: destruye los `staging-<n>` huérfanos de más de 6 horas.

## Operación

Los procedimientos de conmutación y recuperación (RESILIENCY-13, NFR-NUC-12) están en [docs/runbooks/](docs/runbooks/README.md):

- [6.1 restauración de prueba trimestral](docs/runbooks/6.1-quarterly-restore-drill.md);
- [6.2 conmutación y vuelta](docs/runbooks/6.2-failover-and-failback.md);
- [6.3 cola muerta](docs/runbooks/6.3-dead-letter-replay.md);
- [6.4 rotación de claves](docs/runbooks/6.4-key-rotation.md);
- [6.5 archivado y restauración de auditoría](docs/runbooks/6.5-audit-archive-and-restore.md);
- [6.6 contraseña de la base](docs/runbooks/6.6-database-password-rotation.md);
- los de U-03, [u03-6.1 a 6.4](docs/runbooks/README.md#índice);
- los de U-04: [7.1 reconstrucción de la proyección](docs/runbooks/u04-7.1-loop-projection-rebuild.md), [7.2 colas muertas del lazo](docs/runbooks/u04-7.2-dead-letter-replay.md), [7.3 objeto perdido de `closure/`](docs/runbooks/u04-7.3-lost-closure-object.md), [7.4 clave del asistente](docs/runbooks/u04-7.4-assistant-key-rotation.md), [7.5 arenero y reputación del correo](docs/runbooks/u04-7.5-email-sandbox-and-reputation.md) y [7.6 exportación atascada](docs/runbooks/u04-7.6-export-stuck-or-failed.md), con los ensayos DR-LAZ-01 a 04 dentro de 6.1;
- los de U-05: [6.1 la aplicación no carga](docs/runbooks/u05-6.1-la-aplicacion-no-carga.md), [6.2 la versión nueva no aparece](docs/runbooks/u05-6.2-version-nueva-no-aparece.md), [6.3 el cortafuegos bloquea a una planta](docs/runbooks/u05-6.3-cortafuegos-bloquea-una-planta.md), [6.4 la política de contenido bloquea](docs/runbooks/u05-6.4-politica-de-contenido-bloquea.md) y el [manual de soporte del código de correlación](docs/runbooks/u05-soporte-correlation-id.md);
- y las contingencias.

Los enlaces relativos de este archivo y de `docs/` se comprueban con:

```text
uv run --project backend python backend/tools/check_links.py README.md docs/
```

## Documentación de referencia

- Diseño aprobado (fuente del *qué*): `aidlc-docs/construction/plataforma-nucleo/` (U-02), `plataforma-gobernanza-flota/` (U-03), `plataforma-lazo-acreditacion/` (U-04) y `plataforma-aplicacion/` (U-05) del espacio de trabajo de Vigía, fuera de este repositorio.
- Aplicación de página única: [`frontend/README.md`](frontend/README.md).
- Decisiones posteriores del dueño: `docs/decisions/adenda-al-diseno.md` del plan; mandan sobre el diseño donde difieran.
- Formatos de este repositorio: [paquete `vigia-package`](docs/package-format.md) y [archivo de auditoría](docs/audit-archive-format.md).
- Registro de cambios: [CHANGELOG.md](CHANGELOG.md).
- Reglas para agentes: [AGENTS.md](AGENTS.md).
