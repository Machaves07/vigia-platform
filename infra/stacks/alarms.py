"""Alarmas que se quedan con la vigilancia esencial (modalidad económica, A-147).

CloudWatch cobra por cada métrica que lee una alarma y por cada serie propia publicada. La
modalidad económica conserva las que avisan de algo que se puede perder o que alguien tiene que
atender: integridad del expediente, seguridad, copias, evidencia rechazada, nodos callados,
servicio caído, correo y expedientes que no salen. Se quedan fuera las de latencia, cuotas, margen y
asistente, que sirven para afinar.

Las claves son las de ``AlarmSpec`` y ``LoopAlarm``. ``otel/collector-essential.yaml`` publica solo
las series que estas alarmas y el escalado leen; ``tests/test_capacity.py`` exige que coincidan.
"""

from __future__ import annotations

from typing import Final

from config import EnvironmentConfig

ESSENTIAL_ALARMS: Final[frozenset[str]] = frozenset(
    {
        # Integridad, seguridad y copias.
        "integrity-compromised",
        "security-alert",
        "periodic-task-stale-write-checkpoints",
        "periodic-task-stale-verify-chains-incremental",
        "periodic-task-stale-evidence-sample",
        "periodic-task-stale-create-partitions",
        "periodic-task-stale-archive-audit-partitions",
        "periodic-task-stale-purge-episode-photos",
        "default-partition-rows",
        "key-rotation-overdue",
        "restore-drill-overdue",
        "revocation-list-publish-failed",
        "revocation-list-expiring",
        "periodic-task-stale-regenerate-revocation-list",
        "periodic-task-stale-alert-expiring-certificates",
        "waf-blocked-spike",
        # Nodos: callados, con la evidencia rechazada o con una señal que no cuadra.
        "periodic-task-stale-detect-mute-nodes",
        "periodic-task-stale-evaluate-fleet-alarms",
        "periodic-task-stale-evaluate-signal-alarms",
        "node-permanent-reject-rate",
        # Trabajo que no sale.
        "dead-letter-created",
        "outbox-oldest-age",
        "loop-dead-letter",
        "loop-projection-divergence",
        "export-stuck",
        "export-failed",
        "periodic-task-stale-verify-loop-projection",
        "periodic-task-stale-evaluate-deadlines",
        "periodic-task-stale-review-reminders",
        "periodic-task-stale-interim-control-review-due",
        "periodic-task-stale-monthly-package",
        "periodic-task-stale-email-delivery-events-poll",
        "periodic-task-stale-email-grouping",
        "email-bounce-rate",
        "email-complaint-rate",
        "email-events-dlq",
        "email-events-queue-age",
        # Servicio caído o sin sitio. ``otel-dropped`` avisa de que las demás se quedan ciegas.
        "otel-dropped",
        "availability-internal-probe",
        "server-error-rate-app",
        "server-error-rate-nodes",
        "worker-absent",
        "api-memory-high",
        "rds-storage-low",
        "rds-connections-high",
        "rds-cpu-high",
        "health-check-failed-app",
        "health-check-failed-nodes",
        "vigia-app-index-unhealthy",
        "nat-single-az-degraded",
        "nat-a-degraded",
        "nat-b-degraded",
    }
)


def alarm_enabled(config: EnvironmentConfig, key: str) -> bool:
    """Si el despliegue crea la alarma ``key``."""
    return config.capacity.full_monitoring or key in ESSENTIAL_ALARMS


__all__ = ["ESSENTIAL_ALARMS", "alarm_enabled"]
