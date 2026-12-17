"""Configuración del entorno permanente ``pilot`` (infrastructure-design §2.1).

Columna ``pilot`` de la tabla de D-8 (nota fechada de 2026-09-23 en §2.1):

- Depósitos ``vigia-evidence``, ``vigia-archive`` y ``vigia-edge``: ``vigia-<uso>-<cuenta>-
  us-east-1``; bloqueo de objetos (gobernanza de 365 días en evidencias, cumplimiento de 10
  años en archivos); ``RETAIN``.
- Base de datos: eliminación protegida; ``RETAIN`` con instantánea final; copias de 35 días. La
  clase, la réplica y el disco son de la modalidad (``CAPACITIES``, A-147).
- ``vigia-node-ca``: clave KMS permanente.
- Zona DNS: ``vigia-zone``, alojada en la pila ``vigia-edge``.
- Cortafuegos ``vigia-app-waf``: sí.
- Pila ``vigia-datasets``: única en la cuenta, sin sufijo de entorno.

Una instancia dedicada (``instance=<cliente>``, deployment-architecture §7) usa la misma
configuración con sus propios nombres y sin ``vigia-datasets``, que custodia el conjunto
sellado de U-01 en la cuenta compartida; por eso crea su propio depósito de registros de
acceso, como ``staging``.
"""

from __future__ import annotations

from collections.abc import Mapping

from config.environment import (
    PILOT,
    SHARED_INSTANCE,
    Capacity,
    CapacityConfig,
    EnvironmentConfig,
    LoopConfig,
    NodesEntry,
    NodesTlsMode,
    ObjectLock,
    ObjectLockMode,
    TaskSize,
)

# [objetivo propio] §6.2: gobernanza de 365 días en evidencias (revisar con R5) y
# cumplimiento de 10 años en archivos de auditoría.
EVIDENCE_LOCK_DAYS = 365
ARCHIVE_LOCK_DAYS = 3653  # 10 años, con los días bisiestos
# §6.1: copias automáticas de 35 días, en las dos modalidades.
DB_BACKUP_RETENTION_DAYS = 35
# Ventana máxima de borrado programado de KMS; la clave de pilot se retiene igualmente.
NODE_CA_PENDING_WINDOW_DAYS = 30
# Modalidades (A-147). Para volver a la completa basta con ``capacity=full`` en ``cdk.json``. El
# disco de la base crece, pero RDS no lo reduce; la réplica y la clase cambian en los dos sentidos.
FULL_CAPACITY = CapacityConfig(
    capacity=Capacity.FULL,
    # §6.1.
    db_instance_class="db.t4g.medium",
    db_multi_az=True,
    db_allocated_storage_gb=100,
    db_max_allocated_storage_gb=1000,
    # §5.2 y A-21: vigia-api de 2 a 6 tareas, vigia-worker de 1 a 3.
    api_size=TaskSize(512, 1024),
    api_min_tasks=2,
    api_max_tasks=6,
    worker_size=TaskSize(1024, 2048),
    worker_min_tasks=1,
    worker_max_tasks=3,
    interface_endpoints=True,
    full_monitoring=True,
    monthly_budget_usd=400,
    monthly_alert_percentages=(80, 100),
)
ECONOMY_CAPACITY = CapacityConfig(
    capacity=Capacity.ECONOMY,
    db_instance_class="db.t4g.small",
    db_multi_az=False,
    # El mínimo de gp3 en RDS.
    db_allocated_storage_gb=20,
    db_max_allocated_storage_gb=100,
    api_size=TaskSize(512, 1024),
    api_min_tasks=1,
    api_max_tasks=2,
    worker_size=TaskSize(512, 1024),
    worker_min_tasks=1,
    worker_max_tasks=2,
    interface_endpoints=False,
    full_monitoring=False,
    monthly_budget_usd=280,
    # 90 y no 80: el gasto esperado ronda el 80 % y avisaría todos los meses.
    monthly_alert_percentages=(90, 100),
)
CAPACITIES: Mapping[Capacity, CapacityConfig] = {
    config.capacity: config for config in (ECONOMY_CAPACITY, FULL_CAPACITY)
}
# §9.1: colector lateral ADOT fijado por digest (índice multiarquitectura de v0.45.1; Fargate
# elige la variante linux/arm64). Lo usa también staging: misma plantilla.
OTEL_COLLECTOR_IMAGE = (
    "public.ecr.aws/aws-observability/aws-otel-collector:v0.45.1"
    "@sha256:4eabdc3213c7897d12df8daa4b8f1bf2fd3ebffc72ccdb8279102169a932342e"
)

# --- U-04: pila vigia-loop (infrastructure-design de U-04 §2.1, §5 y §8) --------------------
# Ventana máxima de borrado programado de KMS; la clave de pilot se retiene igualmente.
QUEUE_KEY_PENDING_WINDOW_DAYS = 30
# H-LAZ-9 (§5): el tema usa vigia-queue mientras el primer despliegue no demuestre lo contrario.
EMAIL_TOPIC_SERVICE_MANAGED_KEY = False
# H-LAZ-10 (§9.1): sin la condición del conjunto en ses:SendEmail hasta confirmar su clave.
SES_CONFIGURATION_SET_CONDITION = False
# H-LAZ-11 (§4.2): sin la suscripción de reputación hacia vigia-alerts hasta confirmarla.
SES_REPUTATION_SUBSCRIPTION = False
LOOP = LoopConfig(
    assistant_secret=True,
    email_topic_service_managed_key=EMAIL_TOPIC_SERVICE_MANAGED_KEY,
    retained=True,
    queue_key_pending_window_days=QUEUE_KEY_PENDING_WINDOW_DAYS,
    email_dns=True,
    ses_configuration_set_condition=SES_CONFIGURATION_SET_CONDITION,
    ses_reputation_subscription=SES_REPUTATION_SUBSCRIPTION,
)


def pilot_config(
    *,
    instance: str = SHARED_INSTANCE,
    first_deploy: bool = False,
    ca_rotation: bool = False,
    nat_per_az: bool = False,
    nodes_tls_mode: NodesTlsMode = NodesTlsMode.MTLS,
    capacity: Capacity = Capacity.ECONOMY,
    nodes_entry: NodesEntry = NodesEntry.DEDICATED,
) -> EnvironmentConfig:
    """Configuración de ``pilot`` para la instancia compartida o una dedicada."""
    sizing = CAPACITIES[capacity]
    return EnvironmentConfig(
        environment=PILOT,
        instance=instance,
        first_deploy=first_deploy,
        ca_rotation=ca_rotation,
        ephemeral=False,
        evidence_object_lock=ObjectLock(ObjectLockMode.GOVERNANCE, EVIDENCE_LOCK_DAYS),
        archive_object_lock=ObjectLock(ObjectLockMode.COMPLIANCE, ARCHIVE_LOCK_DAYS),
        buckets_retained=True,
        buckets_auto_delete_objects=False,
        # Sin vigia-datasets, una instancia dedicada crea su propio depósito de registros.
        access_logs_bucket_owned=instance != SHARED_INSTANCE,
        db_instance_class=sizing.db_instance_class,
        db_multi_az=sizing.db_multi_az,
        db_deletion_protection=True,
        db_final_snapshot=True,
        db_backup_retention_days=DB_BACKUP_RETENTION_DAYS,
        node_ca_per_run=False,
        node_ca_pending_window_days=NODE_CA_PENDING_WINDOW_DAYS,
        hosted_zone_owned=True,
        hosted_zone_source=None,
        waf_enabled=True,
        include_datasets=instance == SHARED_INSTANCE,
        api_min_tasks=sizing.api_min_tasks,
        api_max_tasks=sizing.api_max_tasks,
        worker_min_tasks=sizing.worker_min_tasks,
        worker_max_tasks=sizing.worker_max_tasks,
        loop=LOOP,
        capacity=sizing,
        nat_per_az=nat_per_az,
        nodes_tls_mode=nodes_tls_mode,
        nodes_entry=nodes_entry,
    )
