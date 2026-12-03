# Copia CONGELADA de vigia-contracts v1.6.0 (generated/python/src/vigia_contracts/models/declared_standard.py,
# etiqueta v1.6.0, commit 363c8040): ver el __init__ del paquete. No se regenera ni se edita.
# Generado por scripts/generate.py desde schemas/declared_standard.schema.json con datamodel-code-generator.
# No se edita a mano: `uv run python scripts/generate.py --check` exige diferencia vacía.
# ruff: noqa: E501

from __future__ import annotations

from enum import Enum
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, StrictInt, StrictStr
from typing_extensions import TypeAliasType

from vigia_contracts.models._base import ContractModel, StrictTrue
from vigia_contracts.models.common import UUID, TechnicalId, Timestamp
from vigia_contracts.models.enumerations import ConditionSignalRole as ConditionSignalRole_1
from vigia_contracts.models.enumerations import ConditionSignalValue as ConditionSignalValue_1
from vigia_contracts.models.enumerations import PredicateFamily


class DeclaredBy(ContractModel):
    """
    Firmante responsable de un estándar: usuario de la plataforma, no persona observada. `display_name` es uno de los textos libres admitidos por BR-CTR-13; `role` es un identificador técnico (código de rol de la plataforma) para cumplir la metapropiedad de BR-CTR-13.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    user_id: UUID
    """
    Identificador del usuario de la plataforma que firma.
    """
    display_name: Annotated[StrictStr, Field(max_length=120, min_length=1)]
    """
    Nombre visible del firmante.
    """
    role: TechnicalId
    """
    Rol del firmante en la plataforma, como identificador técnico (por ejemplo `coordinator_sst`).
    """


class PresenceCondition(ContractModel):
    """
    Condición de presencia en la zona. Solo admite `true`: la gramática no puede afirmar ausencia (P2).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    presence: StrictTrue
    """
    Siempre `true`.
    """


class ConditionSignalRole(str, Enum):
    """
    Rol de señal: `energy`, `guard` o `start_command` (subconjunto de `signal_role` sin `auxiliary`).
    """

    ENERGY = "energy"
    GUARD = "guard"
    START_COMMAND = "start_command"


class ConditionSignalValue(str, Enum):
    """
    Valor exigido: `asserted` o `deasserted`.
    """

    ASSERTED = "asserted"
    DEASSERTED = "deasserted"


class EnergyAsserted(ContractModel):
    """
    Condición `{signal_role: energy, value: asserted}`: máquina energizada.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    signal_role: Annotated[Literal["energy"], Field(title="condition_signal_role")]
    """
    Rol de señal: `energy`, `guard` o `start_command` (subconjunto de `signal_role` sin `auxiliary`).
    """
    value: Annotated[Literal["asserted"], Field(title="condition_signal_value")]
    """
    Valor exigido: `asserted` o `deasserted`.
    """


class EnergyDeasserted(ContractModel):
    """
    Condición `{signal_role: energy, value: deasserted}`: máquina en reposo (arranque desde reposo).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    signal_role: Annotated[Literal["energy"], Field(title="condition_signal_role")]
    """
    Rol de señal: `energy`, `guard` o `start_command` (subconjunto de `signal_role` sin `auxiliary`).
    """
    value: Annotated[Literal["deasserted"], Field(title="condition_signal_value")]
    """
    Valor exigido: `asserted` o `deasserted`.
    """


class GuardAsserted(ContractModel):
    """
    Condición `{signal_role: guard, value: asserted}`: resguardo en su nivel afirmado (declarado cerrado).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    signal_role: Annotated[Literal["guard"], Field(title="condition_signal_role")]
    """
    Rol de señal: `energy`, `guard` o `start_command` (subconjunto de `signal_role` sin `auxiliary`).
    """
    value: Annotated[Literal["asserted"], Field(title="condition_signal_value")]
    """
    Valor exigido: `asserted` o `deasserted`.
    """


class StartCommandAsserted(ContractModel):
    """
    Condición `{signal_role: start_command, value: asserted}`: mando de arranque activo.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    signal_role: Annotated[Literal["start_command"], Field(title="condition_signal_role")]
    """
    Rol de señal: `energy`, `guard` o `start_command` (subconjunto de `signal_role` sin `auxiliary`).
    """
    value: Annotated[Literal["asserted"], Field(title="condition_signal_value")]
    """
    Valor exigido: `asserted` o `deasserted`.
    """


class GuardBypassPredicate(ContractModel):
    """
    Plantilla `guard_bypass`: `all_of` contiene presencia y resguardo afirmado (declarado cerrado con persona dentro) y, opcionalmente, energía afirmada; en cualquier orden y sin repetir; `min_duration_ms = 0`.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    all_of: Annotated[
        list[PresenceCondition | GuardAsserted | EnergyAsserted],
        Field(max_length=3, min_length=2),
    ]
    """
    Presencia y resguardo afirmado, con energía afirmada opcional.
    """
    min_duration_ms: Annotated[StrictInt, Field(ge=0, le=0)]
    """
    Siempre 0.
    """


class DwellPredicate(ContractModel):
    """
    Plantilla `dwell`: `all_of` es exactamente presencia y energía afirmada, en cualquier orden; `min_duration_ms` entre 1 000 y 3 600 000.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    all_of: Annotated[list[PresenceCondition | EnergyAsserted], Field(max_length=2, min_length=2)]
    """
    Presencia y energía afirmada, sin repetir.
    """
    min_duration_ms: Annotated[StrictInt, Field(ge=1000, le=3600000)]
    """
    Permanencia mínima en milisegundos, de 1 000 a 3 600 000.
    """


class SignalCondition(ContractModel):
    """
    Condición sobre el valor agregado de las señales de un rol. El rol nunca es `auxiliary` y el valor nunca es `unknown`.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    signal_role: ConditionSignalRole_1
    """
    Rol de señal: `energy`, `guard` o `start_command` (subconjunto de `signal_role` sin `auxiliary`).
    """
    value: ConditionSignalValue_1
    """
    Valor exigido: `asserted` o `deasserted`.
    """


Condition = TypeAliasType(
    "Condition",
    Annotated[PresenceCondition | SignalCondition, Field(title="Condition")],
)
"""
Condición de la gramática: presencia o señal.
"""


class GuardSignalCondition(ContractModel):
    """
    Condición de resguardo sobre **una** señal declarada (v1.2.0, entrada A-77 de la adenda): exige que la señal `signal_id` del catálogo de la zona valga `value`. A diferencia de `SignalCondition`, no mira el valor agregado del rol `guard` (BR-BOR-13), sino solo esa señal, así que las demás señales `guard` de la zona no la afectan. `signal_id` debe ser una señal del mismo `ZoneCatalog` con rol `guard` (regla (6) del catálogo, verificada en el modelo). Si esa señal es inválida en el instante evaluado, o se declaró `no_data`, la condición es desconocida y el predicado es `undeterminable` (BR-BOR-29), nunca `true` ni `false`.
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    signal_id: UUID
    """
    Señal `guard` del catálogo de la zona que se exige (por ejemplo, la de jumbo en posición).
    """
    value: ConditionSignalValue_1
    """
    Valor exigido a esa señal: `asserted` (en su nivel afirmado) o `deasserted` (fuera de él).
    """


class CoexistencePredicate(ContractModel):
    """
    Plantilla `coexistence`: `all_of` es exactamente presencia y energía afirmada, en cualquier orden; `min_duration_ms = 0`; desde v1.2.0, `guard_conditions` opcional exige además una señal `guard` concreta afirmada o no afirmada (por ejemplo, uso indebido con el jumbo en posición o fuera de ella).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    all_of: Annotated[list[PresenceCondition | EnergyAsserted], Field(max_length=2, min_length=2)]
    """
    Presencia y energía afirmada, sin repetir.
    """
    min_duration_ms: Annotated[StrictInt, Field(ge=0, le=0)]
    """
    Siempre 0.
    """
    guard_conditions: Annotated[
        list[GuardSignalCondition] | None, Field(max_length=1, min_length=1)
    ] = None
    """
    Opcional (v1.2.0): condiciones sobre señales `guard` concretas que se suman a `all_of`. Hoy, exactamente una; es una lista para que una versión menor pueda admitir más ampliando `maxItems` (BR-CTR-23). Sin ella, la plantilla es la de v1.1.0.
    """


class StartupTransitionPredicate(ContractModel):
    """
    Plantilla `startup_transition`: `all_of` contiene presencia y mando de arranque afirmado y, opcionalmente, energía no afirmada (arranque desde reposo); en cualquier orden y sin repetir; `min_duration_ms` entre 0 y 60 000; desde v1.2.0, `guard_conditions` opcional exige además una señal `guard` concreta afirmada o no afirmada (por ejemplo, arranque con el jumbo en posición).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    all_of: Annotated[
        list[PresenceCondition | StartCommandAsserted | EnergyDeasserted],
        Field(max_length=3, min_length=2),
    ]
    """
    Presencia y mando de arranque afirmado, con energía no afirmada opcional.
    """
    min_duration_ms: Annotated[StrictInt, Field(ge=0, le=60000)]
    """
    Duración mínima en milisegundos, de 0 a 60 000.
    """
    guard_conditions: Annotated[
        list[GuardSignalCondition] | None, Field(max_length=1, min_length=1)
    ] = None
    """
    Opcional (v1.2.0): condiciones sobre señales `guard` concretas que se suman a `all_of`. Hoy, exactamente una; es una lista para que una versión menor pueda admitir más ampliando `maxItems` (BR-CTR-23). Sin ella, la plantilla es la de v1.1.0.
    """


Predicate = TypeAliasType(
    "Predicate",
    Annotated[
        CoexistencePredicate | GuardBypassPredicate | DwellPredicate | StartupTransitionPredicate,
        Field(title="Predicate"),
    ],
)
"""
Predicado de la gramática booleana cerrada (§3.2.1): `{all_of: [Condition, ...], min_duration_ms}`, conjunción de condiciones sostenida al menos `min_duration_ms`. Desde v1.2.0, `coexistence` y `startup_transition` admiten además `guard_conditions` (lista de `GuardSignalCondition`), cuyas condiciones se suman a la conjunción. Solo son válidas las cuatro plantillas de familia; son disjuntas entre sí, así que todo predicado válido pertenece a exactamente una (`guard_bypass` y `dwell` no admiten `guard_conditions`).
"""


class DeclaredStandard(ContractModel):
    """
    Estándar de seguridad tal como la planta lo declaró (domain-entities.md §3.2). Viaja dentro de `ZoneCatalog.standards`. Cada cambio de texto, predicado o parámetro produce una versión nueva; una versión emitida nunca se edita. `declared_text` es el único texto libre del contrato escrito por la planta. El predicado sigue la gramática booleana cerrada de §3.2.1 y su forma depende de `family`: el esquema empareja cada familia con su plantilla (`oneOf`), así que un predicado con la forma de otra familia es inválido. La gramática no puede expresar, por construcción, ausencia de personas ni negación de presencia (P2), disyunciones, comparaciones o conteos de personas, velocidades, tiempos de ciclo ni ninguna magnitud de productividad (P7).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    standard_id: UUID
    """
    Identificador del estándar declarado, asignado por la plataforma.
    """
    version: Annotated[StrictInt, Field(ge=1, le=2147483647)]
    """
    Versión del estándar; una nueva por cada cambio de texto, predicado o parámetro.
    """
    family: PredicateFamily
    """
    Familia del predicado; fija la plantilla que `predicate` debe cumplir.
    """
    title_es: Annotated[StrictStr, Field(max_length=120, min_length=1)]
    """
    Título del estándar en español.
    """
    declared_text: Annotated[StrictStr, Field(max_length=4000, min_length=1)]
    """
    Texto del estándar escrito por la planta; único texto libre del contrato (BR-CTR-13). Nunca identifica a una persona observada.
    """
    declared_by: DeclaredBy
    """
    Firmante responsable del estándar; no es una persona observada.
    """
    effective_from: Timestamp
    """
    Inicio de vigencia de esta versión.
    """
    tier_policy: Literal["tier_1_when_signal_valid"]
    """
    Política de nivel de evidencia: `tier_1` si hay una señal válida no auxiliar, `tier_2` en otro caso (RF-BOR-03). Con la gramática v1 toda familia exige una señal afirmada, así que el nodo nunca produce `tier_2` (limitación conocida, entrada A-07 de la adenda).
    """
    predicate: Predicate
    """
    Predicado del estándar según la gramática cerrada; su forma la fija `family`.
    """
