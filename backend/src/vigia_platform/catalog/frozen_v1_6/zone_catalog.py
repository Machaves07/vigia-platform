# Copia CONGELADA de vigia-contracts v1.6.0 (generated/python/src/vigia_contracts/models/zone_catalog.py,
# etiqueta v1.6.0, commit 363c8040): ver el __init__ del paquete. No se regenera ni se edita.
# Generado por scripts/generate.py desde schemas/zone_catalog.schema.json con datamodel-code-generator.
# No se edita a mano: `uv run python scripts/generate.py --check` exige diferencia vacía.
# ruff: noqa: E501

from __future__ import annotations

from typing import Annotated

from pydantic import ConfigDict, Field, StrictFloat, StrictInt, StrictStr
from typing_extensions import TypeAliasType

from vigia_contracts.models._base import ContractModel, StrictTrue
from vigia_contracts.models.common import UUID, Code, KeyId, Sha256Hex, Timestamp
from vigia_platform.catalog.frozen_v1_6.declared_standard import DeclaredStandard
from vigia_contracts.models.enumerations import (
    CameraRoleInZone,
    ProcessStatePair,
    ProcessUnit,
    ProcessVariableKind,
    SignalLevel,
    SignalRole,
)


class CatalogCamera(ContractModel):
    """
    Cámara declarada en el catálogo de la zona.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    camera_id: UUID
    """
    Identificador de la cámara.
    """
    code: Code
    """
    Código legible de la cámara.
    """
    role_in_zone: CameraRoleInZone
    """
    Rol de la cámara en la zona.
    """
    declared_min_fps: Annotated[StrictFloat, Field(ge=1.0, le=60.0)]
    """
    Tasa mínima de cuadros declarada, de 1 a 60 cuadros por segundo.
    """


class MinimumCoverage(ContractModel):
    """
    Cobertura mínima (RF-CTR-03, RF-BOR-07; entradas A-03 y A-06 de la adenda): la zona la conserva cuando **todas** las cámaras de `required_camera_ids` están observables **y** al menos `required_count` cámaras de la zona están observables en total; una cámara `degraded` o `not_observable` cuenta como no observable. Restricciones que verifica el modelo: `len(required_camera_ids) ≤ required_count ≤ len(cameras)` y toda cámara requerida está en `cameras` (pendiente nº 34).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    required_count: Annotated[StrictInt, Field(ge=1, le=8)]
    """
    Número mínimo de cámaras observables; entre `len(required_camera_ids)` y `len(cameras)` (verificado en el modelo).
    """
    required_camera_ids: Annotated[list[UUID], Field(max_length=8, min_length=0)]
    """
    Cámaras que deben estar observables, de 0 a 8 y sin repetir; todas deben figurar en `cameras` (verificado en el modelo).
    """


class SignalSource(ContractModel):
    """
    Lector y canal de los que el nodo toma la señal.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    reader: Annotated[
        StrictStr,
        Field(max_length=32, min_length=1, pattern="^[a-z][a-z0-9_.-]{0,31}$"),
    ]
    """
    Identificador técnico del lector, hasta 32 caracteres (patrón estricto de identificador técnico).
    """
    channel: Annotated[StrictInt, Field(ge=0, le=255)]
    """
    Canal del lector, de 0 a 255.
    """


class Thresholds(ContractModel):
    """
    Umbrales de confianza: `0 < review < publication ≤ 1`. El esquema acota cada umbral; la comparación `review < publication` la verifica el modelo.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    review: Annotated[StrictFloat, Field(ge=0.0, gt=0.0, le=1.0, lt=1.0)]
    """
    Umbral de revisión: mayor que 0 y menor que 1; menor que `publication` (verificado en el modelo).
    """
    publication: Annotated[StrictFloat, Field(ge=0.0, gt=0.0, le=1.0)]
    """
    Umbral de publicación: mayor que 0 y como máximo 1.
    """


class ClipWindow(ContractModel):
    """
    Segundos de video antes y después del tramo que cubren los clips (BR-CTR-39); 10 y 10 por defecto.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    pre_seconds: Annotated[StrictInt, Field(ge=5, le=30)]
    """
    Segundos antes del inicio del tramo, de 5 a 30.
    """
    post_seconds: Annotated[StrictInt, Field(ge=5, le=30)]
    """
    Segundos después del fin del tramo, de 5 a 30.
    """


class EpisodeParameters(ContractModel):
    """
    Agrupación de observaciones en episodios de zona y tope de duración de cada tramo (BR-CTR-33, BR-CTR-34).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    grouping_window_ms: Annotated[StrictInt, Field(ge=1000, le=300000)]
    """
    Ventana de agrupación en milisegundos, de 1 000 a 300 000; 3 000 por defecto `[objetivo propio]` (decisión D-11).
    """
    max_segment_ms: Annotated[StrictInt, Field(ge=60000, le=3600000)]
    """
    Tope de duración de un tramo en milisegundos, de 60 000 a 3 600 000; 900 000 por defecto.
    """


class ProcessScale(ContractModel):
    """
    Escala lineal 4-20 mA: el valor en unidades de ingeniería a 4 mA y a 20 mA; distintos entre sí (verificado en el modelo).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    at_4_ma: Annotated[StrictFloat, Field(ge=-1000000000000.0, le=1000000000000.0)]
    """
    Valor a 4 mA.
    """
    at_20_ma: Annotated[StrictFloat, Field(ge=-1000000000000.0, le=1000000000000.0)]
    """
    Valor a 20 mA; distinto de `at_4_ma`.
    """


class SignalDeclaration(ContractModel):
    """
    Señal declarada de la zona. El nodo convierte el nivel físico leído en `asserted` o `deasserted` comparándolo con `asserted_level`. Desde v1.2.0, `no_data: true` declara una señal sin dato (sin cableado o sin canal útil todavía): el nodo no la lee y la trata siempre como `valid = false`, `value = unknown` (BR-BOR-12).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    signal_id: UUID
    """
    Identificador de la señal.
    """
    code: Code
    """
    Código legible de la señal.
    """
    role: SignalRole
    """
    Rol de la señal; `auxiliary` nunca participa en un predicado.
    """
    asserted_level: SignalLevel
    """
    Nivel físico que se interpreta como afirmado.
    """
    source: SignalSource
    """
    Origen físico de la señal. En una señal `no_data` es el lector y el canal previstos (donde se cableará), que el nodo no lee.
    """
    no_data: StrictTrue | None = None
    """
    Opcional (v1.2.0), siempre `true`: señal declarada **sin dato** (sin cableado o sin canal útil todavía). Su ausencia significa que la señal tiene dato (forma de v1.1.0). Es una lectura inválida permanente: el nodo no la lee y la trata siempre como `valid = false`, `value = unknown` (BR-BOR-12), y la agregación por rol **no cambia**. En `guard`, una señal sin dato deja el rol `unknown` (BR-BOR-13), así que un `guard_bypass` con las puertas `guard` sin dato es `undeterminable` en vez de evaluarse solo sobre las demás señales `guard`. En `energy` y `start_command` el rol sigue BR-BOR-14: `asserted` si otra señal válida del rol está afirmada, y `unknown` si ninguna válida lo está. Una condición de `guard_conditions` que la cite es desconocida y su predicado `undeterminable` (BR-BOR-29).
    """
    description_es: Annotated[StrictStr, Field(max_length=120, min_length=1)]
    """
    Descripción de la señal en español.
    """


class ProcessVariableDeclaration(ContractModel):
    """
    Variable de proceso declarada. `analog`: lector y canal 4-20 mA (`source`), `unit`, `scale` y `decimals`. `binary`: la `signal_id` de una señal de `signals` (verificado en el modelo) y el par de etiquetas `states`; la variable no repite la fuente, toma la lectura ya interpretada de la señal.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    variable_id: UUID
    """
    Identificador de la variable.
    """
    code: Code
    """
    Código legible de la variable; único en el catálogo (verificado en el modelo).
    """
    kind: ProcessVariableKind
    """
    Clase de la variable.
    """
    description_es: Annotated[StrictStr, Field(max_length=120, min_length=1)]
    """
    Nombre de la variable para quien clasifica (p. ej. «Velocidad de la máquina»), de 1 a 120 caracteres. Solo vive en el catálogo, nunca en un registro (BR-CTR-13).
    """
    source: SignalSource | None = None
    """
    Analógica: lector y canal 4-20 mA.
    """
    unit: ProcessUnit | None = None
    """
    Analógica: unidad de ingeniería.
    """
    scale: ProcessScale | None = None
    """
    Analógica: conversión lineal de mA a unidades de ingeniería.
    """
    decimals: Annotated[StrictInt | None, Field(ge=0, le=3)] = None
    """
    Analógica: decimales con que se muestra, de 0 a 3.
    """
    signal_id: UUID | None = None
    """
    De estado: señal de `signals` del mismo catálogo (verificado en el modelo).
    """
    states: ProcessStatePair | None = None
    """
    De estado: etiquetas del valor afirmado y del no afirmado.
    """


class ProcessContextDeclaration(ContractModel):
    """
    Variables de proceso de la zona y su ventana (A-129). Reglas que verifica el modelo: regla (7) del catálogo.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    before_ms: Annotated[StrictInt, Field(ge=0, le=120000)]
    """
    Cuánto antes del inicio del tramo empieza la ventana, de 0 a 120 000 ms (30 000 en Pope, A-129).
    """
    variables: Annotated[list[ProcessVariableDeclaration], Field(max_length=12, min_length=1)]
    """
    De 1 a 12 variables; `variable_id` y `code` únicos (verificado en el modelo).
    """


class ZoneCatalog(ContractModel):
    """
    Catálogo de una zona: cámaras, cobertura mínima, señales, estándares declarados y parámetros de detección (domain-entities.md §3.1). Siempre viaja firmado, como `SignedEnvelope<ZoneCatalog>` (`#/$defs/SignedZoneCatalog`), con una clave de propósito `catalog`. `version` es monótona por zona y cualquier cambio la incrementa. Reglas entre campos que JSON Schema 2020-12 no expresa y que verifican los modelos (VIG-29), la plataforma al publicar y la suite de conformidad: (1) `thresholds.review < thresholds.publication`; (2) `minimum_coverage.required_count ≤ len(cameras)`; (3) `minimum_coverage.required_count ≥ len(minimum_coverage.required_camera_ids)` (pendiente nº 34, entrada A-03 de la adenda); (4) toda cámara de `required_camera_ids` está en `cameras`; (5) `camera_id` y `code` únicos en `cameras`, `signal_id` y `code` únicos en `signals`, y un solo `standard_id` por catálogo en `standards` (una sola versión vigente); (6) desde v1.2.0, todo `signal_id` de `guard_conditions` en los predicados de `standards` es una señal de `signals` con rol `guard` (entrada A-77 de la adenda); (7) desde v1.6.0, en `process_context.variables`, `variable_id` y `code` únicos, toda `signal_id` de una variable `binary` es una señal de `signals` y en una `analog` `scale.at_4_ma ≠ scale.at_20_ma` (entrada A-129 de la adenda). Un catálogo que viole (2) a (4) no es satisfacible: U-03 lo rechaza con `unsatisfiable_coverage` y los generadores del kit nunca lo producen.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    zone_id: UUID
    """
    Identificador de la zona.
    """
    zone_code: Code
    """
    Código legible de la zona.
    """
    plant_id: UUID
    """
    Planta de la zona.
    """
    organization_id: UUID
    """
    Organización de la zona.
    """
    version: Annotated[StrictInt, Field(ge=1, le=2147483647)]
    """
    Versión del catálogo; monótona por zona.
    """
    issued_at: Timestamp
    """
    Instante de emisión de esta versión.
    """
    cameras: Annotated[list[CatalogCamera], Field(max_length=8, min_length=1)]
    """
    Cámaras de la zona, de 1 a 8; cada `camera_id` y cada `code` una sola vez (verificado en el modelo).
    """
    minimum_coverage: MinimumCoverage
    """
    Cobertura mínima de la zona.
    """
    signals: Annotated[list[SignalDeclaration], Field(max_length=32, min_length=0)]
    """
    Señales declaradas de la zona, de 0 a 32; cada `signal_id` y cada `code` una sola vez (verificado en el modelo).
    """
    standards: Annotated[list[DeclaredStandard], Field(max_length=32, min_length=1)]
    """
    Estándares declarados vigentes, de 1 a 32; una sola versión por `standard_id` (verificado en el modelo).
    """
    thresholds: Thresholds
    """
    Umbrales de confianza del detector.
    """
    clip_window: ClipWindow
    """
    Ventana de los clips alrededor del tramo.
    """
    episode: EpisodeParameters
    """
    Parámetros de agrupación y tope de los episodios.
    """
    commissioning_watermark: StrictTrue
    """
    Siempre `true`: recuerda al nodo que el modo comisionamiento lleva marca de agua.
    """
    process_context: ProcessContextDeclaration | None = None
    """
    Variables de proceso de la zona (v1.6.0, adenda A-129), opcional: de 1 a 12 variables analógicas 4-20 mA o de estado sobre una señal declarada, y la ventana previa. Viajan firmadas y versionadas con el catálogo; el nodo las resume en `process_context` de cada hallazgo, detección y foto del episodio. Son contexto: nunca participan en un predicado ni en el aviso (BR-BOR-15). Un nodo v1.5.0 las ignora (lectura tolerante, BR-CTR-24).
    """


Payload = TypeAliasType("Payload", ZoneCatalog)
"""
La carga del sobre es un `ZoneCatalog` (referencia absoluta: la resuelve el sobre).
"""


class SignedEnvelope(ContractModel):
    """
    Sobre firmado `SignedEnvelope<T>` (domain-entities.md §3.5). La firma es Ed25519 sobre la serialización canónica RFC 8785 de `payload`; el receptor verifica con la clave pública cuyo `key_id` coincide y cuyo `purpose` corresponde al tipo de carga. Un sobre que no verifica no se aplica ni se cachea. Es genérico: `payload` se resuelve por `$dynamicRef` al ancla dinámica `payload`, y quien lo usa lo especializa con `{"$ref": "signed_envelope.schema.json", "$defs": {"payload": {"$dynamicAnchor": "payload", "$ref": "<esquema de la carga>"}}}`. Sin especializar no admite ninguna carga.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    payload: Payload
    """
    Carga firmada; su esquema lo fija la especialización.
    """
    payload_canonical_sha256: Sha256Hex
    """
    SHA-256 de la serialización canónica RFC 8785 de `payload`.
    """
    signature: Annotated[
        StrictStr, Field(max_length=88, min_length=88, pattern="^[A-Za-z0-9+/]{86}==$")
    ]
    """
    Firma Ed25519 (64 bytes) de la serialización canónica de `payload`, en base64 estándar con relleno.
    """
    key_id: KeyId
    """
    Identificador de la clave pública con que se verifica la firma.
    """
    signed_at: Timestamp
    """
    Instante de la firma.
    """


SignedZoneCatalog = TypeAliasType(
    "SignedZoneCatalog", Annotated[SignedEnvelope, Field(title="SignedZoneCatalog")]
)
"""
`SignedEnvelope<ZoneCatalog>`: especialización del sobre firmado con esta carga, verificada con una clave de propósito `catalog`.
"""
