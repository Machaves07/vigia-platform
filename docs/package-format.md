# Formato del paquete que lee el verificador (`vigia-package`, versión 1)

Contrato entre la plataforma núcleo (U-02, TASK-116, LC-NUC-18) y la exportación de U-04: qué
escribe U-04 en cada exportación y en cada paquete mensual para que el cliente lo verifique con
`vigia_verify.py`, **sin red, sin acceso a la plataforma y sin ningún secreto del proveedor**
(BR-NUC-57, NFR-NUC-53).

- Verificador: `backend/tools/vigia_verify.py`, generado por `backend/tools/build_verifier.py` a
  partir de `vigia_platform.ledger.chain` (`pure_rfc8785`, `pure_ed25519`, `chain_walk`,
  `package_verifier`). Un solo archivo, Python 3.10 o superior, solo biblioteca estándar. U-04
  copia ese archivo **tal cual** en el paquete y publica su SHA-256 (el que imprime
  `build_verifier.py`) dentro del paquete y en `/.well-known/vigia-verifier` (TASK-137).
- Algoritmo: `business-logic-model.md` §5 y la docstring de `chain_walk.py`. El paso 2 del motor
  de la plataforma (TASK-118) usa el mismo `chain_walk`.

## 1. Contenedor

Un **directorio** o un archivo **`.zip`** con:

```text
manifest.json              manifiesto (§2)
chains/<nombre>.jsonl      una cadena por archivo, JSON Lines (§3); nombres libres
vigia_verify.py            (U-04) copia del verificador; el verificador no la lee
...                        cualquier otro archivo de U-04; se avisa como "no declarado"
```

Rutas de los archivos de cadena: relativas, con `/`, a lo sumo cuatro niveles, cada segmento
`[A-Za-z0-9][A-Za-z0-9_.-]{0,99}` (sin `..`, sin raíz, sin barra inversa). En un directorio, un
enlace simbólico que sale del paquete no se sigue. Todo en UTF-8.

## 2. `manifest.json`

```json
{
  "format": "vigia-package",
  "format_version": 1,
  "organization_id": "5d0f1c9e-7b1a-4f7e-9d7c-2b6f0a9e1c01",
  "chains": [
    {
      "kind": "ledger",
      "plant_id": "0b8e7c6d-5a4f-4e3d-8c2b-1a0f9e8d7c6b",
      "file": "chains/ledger-plant-0b8e7c6d.jsonl",
      "first_sequence": 1,
      "last_sequence": 1204,
      "last_hash": "<record_hash del último registro, 64 hex>"
    },
    {"kind": "ledger", "plant_id": null, "file": "chains/ledger-organization.jsonl", "...": "..."},
    {"kind": "audit", "plant_id": null, "file": "chains/audit.jsonl", "...": "..."}
  ],
  "checkpoint_keys": [
    {"key_id": "checkpoint-2026-09", "public_key": "<Ed25519, 32 bytes en base64 estándar>"}
  ]
}
```

| Campo | Regla |
|---|---|
| `format`, `format_version` | Exactamente `"vigia-package"` y `1`. Otra versión: el verificador se niega y pide usar el que viene en el paquete |
| `organization_id` | UUID en minúsculas |
| `chains` | Lista no vacía. Cada cadena, **exactamente** estas seis claves. `kind`: `ledger` (expediente) o `audit` (auditoría; `plant_id` nulo). `plant_id` nulo en la cadena de organización. Sin cadenas ni archivos repetidos |
| `first_sequence` | `1` si el paquete trae la cadena desde la génesis. Mayor que 1 si solo trae una parte: el enlace con el prefijo ausente se toma del propio paquete (el resumen lo dice); para comprobarlo hace falta un punto de control anterior |
| `last_sequence`, `last_hash` | La cabeza de la cadena al exportar (`ledger.chain_head`). El verificador exige que coincida con la recalculada: un registro de menos o de más al final rompe la cadena |
| `checkpoint_keys` | Todas las claves públicas de propósito `checkpoint`, **vigentes y retiradas** (BR-NUC-54, 55: nunca se retiran). `key_id` sin repetir |
| Otras claves de primer nivel | Se ignoran: U-04 puede añadir metadatos (`exported_at`, `period`, `verifier_sha256`...) sin cambiar la versión |

## 3. Archivos de cadena (JSON Lines)

Una entrada por línea, en orden de `chain_sequence` contiguo desde `first_sequence`; las líneas en
blanco se ignoran; se admite `\n` o `\r\n`; cada línea, como mucho 4 MiB. Cada entrada lleva
**exactamente** las claves de abajo, con los **valores textuales exactos de la base**: UUID en
minúsculas con guiones (`str(uuid)`), marcas en UTC con milisegundos y `Z`
(`AAAA-MM-DDTHH:MM:SS.mmmZ`, como `vigia_canonical_envelope`), hashes en hexadecimal en minúsculas.

### 3.1 Registro del expediente (`kind = ledger`)

```json
{"record_id": "...", "organization_id": "...", "plant_id": "... o null",
 "chain_sequence": 7, "record_type": "finding_received", "schema_version": 1,
 "actor": {"kind": "user", "id": "...", "display_name_snapshot": "...",
           "role_in_use": "coordinator_sst o null", "concession_id": "... o null", "unit": "U-03"},
 "scope": {"plant_id": "... o null", "zone_id": "... o null", "node_id": "... o null"},
 "correlation_id": "...", "received_at": "2026-09-29T14:03:07.125Z",
 "content": {"...": "el documento JSON de la columna content"},
 "content_hash": "...", "previous_hash": "...", "record_hash": "..."}
```

Son las columnas de `ledger.ledger_record` del sobre de BR-NUC-46 (con `actor_*` y `scope_*`
agrupados como en el sobre canónico), más `content`, `previous_hash` y `record_hash`. **No** van
`occurred_at`, `source_key` ni `content_json`: no están cubiertos por el hash.

`content` es el documento JSON cuyos bytes RFC 8785 son la columna `content`. Lo más sencillo y
exacto es **copiar los bytes de la columna** como valor de `content` en la línea (ya son JSON
válido). Si U-04 lo reescribe con otra biblioteca, el valor debe ser el mismo documento: el
verificador lo lee como RFC 8785 (todo número es un doble; un entero de magnitud mayor que
`2**53 - 1`, como `12345678901234567000`, se lee como doble) y lo vuelve a canonicalizar.

### 3.2 Entrada de auditoría (`kind = audit`)

```json
{"entry_id": "...", "organization_id": "...", "chain_sequence": 3,
 "actor": {"...": "igual que en el expediente"},
 "operation": "ledger_read", "scope": {"plant_id": "... o null", "zone_id": "... o null"},
 "resource_ref": {"kind": "ledger_record", "id": "..."},
 "filters": {"...": "el documento de la columna filters"},
 "filters_hash": "... o null", "result_count": 3, "outcome": "success",
 "correlation_id": "...", "occurred_at": "2026-09-29T14:03:07.125Z",
 "previous_hash": "...", "entry_hash": "..."}
```

`resource_ref` es `null` si `resource_kind` y `resource_id` son nulos (como en el sobre de
BR-NUC-60). `filters` y `filters_hash` son nulos a la vez.

### 3.3 Puntos de control

- Expediente: registro con `record_type = "checkpoint"`; auditoría: entrada con
  `operation = "checkpoint"`, con el contenido en **`filters`** (la única columna JSON de la
  auditoría cubierta por el hash). Así los escribe `ledger.chain.checkpoints` (TASK-117), y el
  disparador de encadenado (`nuc_0005`) rechaza el que no cubre exactamente la cabeza.
- Contenido, exactamente: `{"covered_sequence", "covered_hash", "taken_at", "key_id",
  "signature"}` (domain-entities §3.4). `covered_sequence` es la secuencia anterior y
  `covered_hash` su hash (o el de génesis si el punto de control es el primer registro).
- `signature`: Ed25519 (64 bytes, base64 estándar) sobre el canónico RFC 8785 de
  `{"covered_hash", "covered_sequence", "kind", "organization_id", "plant_id", "taken_at"}`, con
  `kind` `ledger` o `audit` y `plant_id` el de la cadena (nulo en las de organización y auditoría).

## 4. Qué comprueba el verificador

Por cada cadena, desde la génesis (`SHA-256("vigia:genesis:" + organization_id + ":" +
(plant_id | "organization"))`) o desde el enlace de la primera entrada:

1. forma de la entrada (claves y tipos exactos);
2. secuencia contigua;
3. organización y planta de la cadena;
4. `previous_hash` igual al hash anterior;
5. `content_hash = SHA-256(RFC 8785(content))` (en auditoría, `filters_hash`);
6. `record_hash = SHA-256(RFC 8785(sobre) ‖ previous_hash)` (en auditoría, `entry_hash`);
7. si hay un punto de control anterior de esa cadena, el registro de su secuencia es el mismo;
8. en cada punto de control: cobertura exacta del anterior, clave conocida y firma válida;
9. al final, la cabeza del manifiesto.

El primer fallo fija la **secuencia rota** (la esperada) y se nombra el registro encontrado, con
su línea. Resultado: `intact` o `broken`, en español en la salida estándar y en JSON con `--out`.

## 5. Punto de control de un paquete anterior

`--previous-checkpoint RUTA` (repetible) acepta:

- un archivo `.json` con la línea de un punto de control de un paquete anterior (o una lista de
  ellas), tal cual aparece en su JSON Lines;
- el paquete anterior entero (directorio o zip): se toma el último punto de control de cada cadena.

Cada uno se valida por sí solo (hashes y firma con las claves del paquete actual) y el paquete
actual debe contener **en esa secuencia el mismo registro** (mismo `record_hash`): si difiere, se
reescribió el prefijo (BR-NUC-57). Falla cerrado: una ruta ilegible, sin puntos de control, de una
cadena que no está en el paquete o con una secuencia que el paquete no contiene da `broken`.

## 6. Salida

| Código | Significado |
|---|---|
| 0 | Íntegro: todas las cadenas y todos los puntos de control anteriores coinciden |
| 1 | Roto, o el paquete (o un punto de control anterior) no se puede leer |
| 2 | Orden incorrecta (argumento desconocido, ruta inexistente, `--out` no escribible) |

El JSON de `--out` lleva `status`, `package_error`, una entrada por cadena (`status`,
`from_genesis`, secuencias, `entries`, `checkpoints_verified`, `last_checkpoint_sequence`,
`entries_after_last_checkpoint`, `broken` con `sequence`, `entry_id`, `reason`, `message` y
`line`), `previous_checkpoints`, `first_broken` y `unlisted_files`. Los `reason` son
identificadores en inglés; los `message`, su explicación en español.

## 7. El verificador del paquete exportado de U-04 (TASK-346)

La exportación de U-04 (TASK-318) no es un `vigia-package`: son volúmenes `vol-01.zip` …
`vol-NN.zip` con `manifest.json` en `vol-01` (lista de artefactos con `path`, `kind`, `sha256`,
`size_bytes` y `volume`), hallazgos por zona, cobertura, auditoría del periodo, puntos de control
y claves públicas. Cada paquete lleva su verificador, `vigia_verify.py`, como artefacto de tipo
`verifier`, y el manifiesto declara su versión en `verifier_version`.

- **Construcción**: `tools/build_verifier.py` compone los cuatro módulos puros de este documento
  con `vigia_platform.accreditation.export_verifier` en `backend/resources/verifier/vigia_verify.py`
  (un solo archivo, Python 3.10, solo biblioteca estándar). `--check` cubre los dos archivos;
  `tools/vigia_verify.py` no cambia.
- **Ancla** (decisión del dueño A2 y B1, 2026-10-19): en `vol-01`, detrás del manifiesto, viaja
  `manifest.signature.json` = `{payload, key_id, signature}`. `payload` es
  `{kind: "vigia.export.manifest", export_id, organization_id, plant_id, manifest_sha256,
  generated_at}`, con el SHA-256 de los bytes de `manifest.json`, y `signature` es su firma
  Ed25519 (base64 del canónico RFC 8785) con la clave `checkpoint` de `SigningService`: la misma
  clave y el mismo conjunto de claves públicas que los puntos de control. El manifiesto declara la
  firma en `manifest_signature` = `{path: "manifest.signature.json", algorithm: "Ed25519",
  key_purpose: "checkpoint", payload_kind: "vigia.export.manifest"}`; la firma no es un artefacto
  del manifiesto (lo firma). Como el manifiesto lista el hash de cada artefacto, la firma ata al
  expediente todo lo que el paquete lleva. El mensaje usa `generated_at` y no la hora de la firma:
  Ed25519 es determinista y una retoma con la misma clave produce los mismos bytes (PR-LAZ-49).
- **Uso**: `python vigia_verify.py <directorio de los volúmenes | vol-01.zip>
  [--manifest-sha256 HEX] [--extract DIRECTORIO] [--out resultado.json]`. Códigos 0 (íntegro y
  anclado), 1 (roto o ilegible), 2 (orden incorrecta) y **3 (`unanchored`)**: coherente, pero sin
  firma válida del manifiesto ni `--manifest-sha256`. Sin ancla el resultado **nunca** es
  `intact` y no se extrae nada.
- **Orden de comprobación** (el primer fallo fija el motivo):
  1. volúmenes seguidos, ninguno enlace simbólico; registro final del ZIP sin ZIP64 ni varios
     discos y con un número de entradas acotado (`too_many_entries`), antes de leer el directorio
     central;
  2. cada entrada, sin leer sus datos: `path_traversal`, `absolute_path`, `path_not_allowed`
     (también un archivo que es a la vez directorio de otro), `symlink`, `special_file`,
     `compression_not_allowed`, `expansion_ratio` (más de 100 veces el tamaño comprimido),
     `entry_too_large` (más de 2 GB), `duplicate_entry` (también sin distinguir mayúsculas);
  3. el manifiesto (`manifest_missing`, `manifest_invalid`) y, con `--manifest-sha256` (el que
     registra `export_produced`), su hash (`manifest_hash_mismatch`);
  4. el ancla: las claves públicas incluidas (leídas y hasheadas antes que el resto) y la firma
     (`manifest_signature_invalid`, `manifest_signature_mismatch`, `unknown_key`,
     `key_not_valid_at_signing` en `generated_at`, `bad_signature`);
  5. **los hashes del manifiesto antes de extraer nada**: `artifact_missing`,
     `artifact_size_mismatch`, `unlisted_entry`, `artifact_unreadable`, `artifact_hash_mismatch`;
  6. el contenido: claves (`key_invalid`), puntos de control (`checkpoint_invalid`,
     `unknown_key`, `key_not_valid_at_signing` —vigencia semiabierta `[valid_from,
     valid_until)`—, `bad_signature`), auditoría recalculada con su sobre (`entry_hash_mismatch`),
     `content_hash` de cada registro con contenido (`content_not_canonical`,
     `content_hash_mismatch`), enlaces entre consecutivos (`previous_hash_mismatch`,
     `record_conflict`) y con lo que cubre cada punto de control (`checkpoint_mismatch`), y las
     declaraciones del manifiesto frente al contenido (`manifest_mismatch`: conteos por estado,
     clips, adjuntos, fotos, entradas ausentes, `verifier_version`);
  7. solo si todo está íntegro **y anclado**, `--extract` escribe en un directorio vacío,
     volviendo a comprobar cada hash; cualquier fallo de escritura es `extract_failed` y borra lo
     escrito.
- **Versiones del manifiesto** (`manifest_version`): la 2 añade a cada adjunto `available` y
  `unrecoverable`; la 3, la lista `photos`; la 4, qué respalda el uso de cada zona y qué casos
  abiertos tienen un control temporal. `export-verifier.4` lee las cuatro: un paquete es permanente,
  y los de antes se siguen verificando igual. Uno de la 1 o la 2 no puede llevar fotos.
- **Qué respalda el uso** (manifiesto 4): cada intervalo de `zones[].gate_intervals` lleva
  `usage_basis`, nulo salvo en los de uso aprobado:

  | `usage_basis` | Qué significa |
  |---|---|
  | `agreement` | Hay un acuerdo de uso firmado: `record_id` es uno de `agreements` |
  | `without_agreement` | Se aprobó sin acuerdo firmado: `record_id` es uno de `approvals_without_agreement`, con quién, cuándo y por qué |
  | `unrecorded` | El paquete no tiene ni acuerdo ni aprobación que lo respalde |

  Con alguno de los dos últimos, el manifiesto lo avisa en `without_agreement_notice_es`. El
  verificador comprueba cada valor con lo que viaja en el paquete: lo que no consta no puede
  presentarse como aprobado ni como acuerdo. Si no cuadra, `manifest_mismatch`.
- **Control temporal** (manifiesto 4): cada hallazgo lleva `interim_control`, cierto solo si su
  acción **vigente** sigue abierta y tiene un registro `interim_control_recorded`. Los recuentos
  `open_with_interim_control_count` y `overdue_with_interim_control_count` son una parte de los
  abiertos y de los vencidos: un control no cierra el caso ni lo quita de los vencidos, y
  `interim_control_notice_es` lo dice. En una zona unipersonal los registros viajan sin contenido:
  el verificador solo comprueba que el caso siga abierto.
- **Fotos** (manifiesto 3): las de los hallazgos, difuminadas por el nodo, viajan en las dos formas
  del paquete como artefactos de tipo `photo`, `photos/NNNNNN.jpg`, con su número en el paquete.
  Solo van con sus bytes las que tienen una versión de difuminado aprobada y no han vencido.
  `photos` tiene una entrada por foto, con **exactamente** `record_id` (el registro del tramo),
  `subject_id`, `zone_id`, `photo_index`, `photo_role`, `included`, `path`, `sha256`, `size_bytes`,
  `blur_params_version`, `absent_reason` y `absent_reason_es`. Las que no van lo dicen:

  | `absent_reason` | Qué significa |
  |---|---|
  | `not_available` | El tramo no tiene ninguna (`photo_index` nulo, y es su única entrada) |
  | `missing` | Falta una anterior a otra que sí consta: no se recibió, o venció y se borró |
  | `expired` | Había vencido al componer el paquete |
  | `not_captured` | El nodo la declaró sin imagen |
  | `blur_not_approved` | Su difuminado no está aprobado para salir de la plataforma |

  El verificador exige que cada tramo (`finding_received`, `detection_for_review_received`) tenga
  su entrada, que las suyas vayan **seguidas desde la 0**, que cada foto sin bytes diga su motivo y
  que no viaje ninguna sin declarar; si no, `manifest_mismatch` con el puntero `/photos`.
- **Lo que las fotos no prueban**: la plataforma las guarda fuera de la cadena del expediente, así
  que las ata al paquete la suma del manifiesto firmado, no la cadena. Las que falten **después** de
  la última recibida de un tramo no se pueden saber: lo dice `photos_notice_es`.
- **Límite conocido, en una zona unipersonal**: las horas se agregan, pero `record_id` es un UUIDv7
  y sus primeros 48 bits son la hora a la que el registro llegó a la plataforma. Está en
  `findings/zone-….json` desde la versión 1, y desde la 3 también en `photos`. El nombre de los
  archivos y el manifiesto no añaden ni la hora ni el identificador de la foto.
- **Nombre al descargarlo** (O-98): `Expediente_AAAA-MM-DD_a_AAAA-MM-DD_pedido-AAAA-MM-DD.pdf` y, cada volumen,
  `…_fotos_parte-N.zip` (`…_fotos_y_videos_parte-N.zip` en la forma con clips), con los días de la
  planta y el último incluido. El verificador
  (`export-verifier.3`) los junta con ese nombre o con `vol-NN.zip`. Un paquete de antes, en varios
  volúmenes, se descarga como `vol-NN.zip`: el verificador que lleva dentro solo lee ese.
- **Tope al pedirlo**: 20 GB y 80 000 líneas de manifiesto (fotos, huecos, tramos sin ninguna y
  clips), para que `manifest.json` quepa en los 64 MiB que `vol-01` le reserva. Un volumen admite
  65 000 artefactos, sin ZIP64.
- **Qué prueba cada cosa**: sin ancla, los pasos 5 y 6 solo prueban la coherencia interna. El
  paquete lleva cada registro sin su actor ni su alcance (su `record_hash` no se recalcula fuera)
  y solo una parte de la cadena, así que quien re-hashea el manifiesto puede cambiar el
  **contenido**, las marcas o el **estado** de un hallazgo de forma coherente: por eso sin ancla
  el resultado es `unanchored`. Con la firma (o el SHA registrado), cualquier cambio de ese tipo
  rompe el paquete. La firma se comprueba con las claves que viajan en el paquete, y quien
  **añada su propia clave** a ese conjunto (conservando las de la plataforma y los puntos de
  control auténticos) puede firmar un manifiesto rehecho y obtener `intact`. Por eso el resumen y
  `--out` dicen qué clave ancló el paquete (`signing_key`: `key_id` y SHA-256 de la clave
  pública): el tercero la compara con `/.well-known/vigia-checkpoint-keys` o usa
  `--manifest-sha256`.
- **Salida**: el JSON de `--out` lleva `status` (`intact`, `broken` o `unanchored`), `volumes`,
  `manifest_sha256`, `declared_verifier_version`, los recuentos verificados, `anchored_by`
  (`manifest_signature` y/o `manifest_sha256`), `signing_key` (`key_id` y `public_key_sha256`
  de la clave que firmó el manifiesto) y `broken` con `reason`, `message`, `volume`,
  `artifact`, `offset` (byte de la cabecera local del artefacto en su volumen) y `pointer`
  (puntero JSON dentro del artefacto).
- **Corpus hostil**: `backend/tests/fixtures/synthetic/hostile_packages/` (generador
  `build_hostile_packages.py`, con `--check`).
