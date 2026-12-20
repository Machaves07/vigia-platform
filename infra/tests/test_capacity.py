"""Modalidad económica y entrada de nodos compartida (A-147).

- Lo que se despliega por defecto (``cdk.json``) es la económica con dos balanceadores.
- **Garantías**: la económica solo difiere de la completa en lo que enumera
  :data:`ECONOMY_DIFFERENCES`. Cualquier otra diferencia entre las dos plantillas rompe la prueba:
  es la que impide que un ahorro se lleve por delante el cifrado, las copias, el bloqueo de objetos,
  el aislamiento de la base o el cortafuegos.
- **Vigilancia**: las alarmas son las de ``ESSENTIAL_ALARMS`` y el colector publica las series que
  leen, ni una menos.
- **Entrada compartida**: la escucha 8443 exige lo mismo que la de 443 de ``vigia-alb-nodes``, y el
  cortafuegos deja fuera solo lo que tampoco ve con dos balanceadores.
"""

from __future__ import annotations

import fnmatch
import re
from collections.abc import Iterator, Mapping
from typing import Any
from urllib.parse import unquote

import pytest

from config import Capacity, ContextError, NodesEntry, load_config
from config.pilot import CAPACITIES, ECONOMY_CAPACITY, FULL_CAPACITY
from stacks.alarms import ESSENTIAL_ALARMS
from stacks.compute import (
    COLLECTOR_CONFIG,
    ESSENTIAL_COLLECTOR_CONFIG,
    GITHUB_REPOSITORY,
    GITHUB_SUBJECT_REPOSITORY,
)
from tests.conftest import (
    CAPACITY_DEPLOYMENTS,
    Synthesized,
    _synthesized,
    default_context,
    shipped_context,
)
from tests.template_rules import (
    check_public_ingress,
    describe,
    physical_name,
    properties,
    reference_target,
    render,
    resources,
)

LISTENER = "AWS::ElasticLoadBalancingV2::Listener"
LISTENER_RULE = "AWS::ElasticLoadBalancingV2::ListenerRule"
LOAD_BALANCER = "AWS::ElasticLoadBalancingV2::LoadBalancer"
SECURITY_GROUP = "AWS::EC2::SecurityGroup"
TASK_DEFINITION = "AWS::ECS::TaskDefinition"
ALARM = "AWS::CloudWatch::Alarm"
OWN_NAMESPACE = "Vigia/Platform"
# Espacios con métricas que AWS publica sin cobrar: los únicos del tablero esencial.
FREE_NAMESPACES = {"AWS/ApplicationELB", "AWS/ECS", "AWS/RDS"}
NAT_PER_ZONE_ALARMS = {"nat-a-degraded", "nat-b-degraded"}


@pytest.fixture(scope="module")
def economy() -> Synthesized:
    return _synthesized("pilot-economy")


@pytest.fixture(scope="module")
def full() -> Synthesized:
    return _synthesized("pilot")


@pytest.fixture(scope="module", params=sorted(CAPACITY_DEPLOYMENTS))
def capacity_deployment(request: pytest.FixtureRequest) -> Synthesized:
    return _synthesized(str(request.param))


@pytest.fixture(scope="module", params=["pilot-economy-shared", "pilot-full-shared", "staging-8"])
def shared(request: pytest.FixtureRequest) -> Synthesized:
    return _synthesized(str(request.param))


def _stack(deployment: Synthesized, key: str) -> dict[str, Any]:
    return deployment.templates[deployment.config.stack_name(key)]


def _of_type(template: Mapping[str, Any], kind: str) -> list[tuple[str, Mapping[str, Any]]]:
    return [(i, r) for i, r in resources(template) if r.get("Type") == kind]


def _all(deployment: Synthesized, kind: str) -> Iterator[Mapping[str, Any]]:
    for template in deployment.templates.values():
        for _, resource in _of_type(template, kind):
            yield resource


# --- Elección de la modalidad --------------------------------------------------------------


def test_the_release_ships_the_economy_with_two_load_balancers() -> None:
    config = load_config(shipped_context())
    assert config.capacity is ECONOMY_CAPACITY
    assert config.nodes_entry is NodesEntry.DEDICATED
    assert config.nodes_port == 443


def test_going_back_to_the_design_only_changes_a_context_value() -> None:
    config = load_config({**shipped_context(), "capacity": "full"})
    assert config.capacity is FULL_CAPACITY
    assert (config.db_instance_class, config.db_multi_az) == ("db.t4g.medium", True)
    assert (config.api_min_tasks, config.api_max_tasks) == (2, 6)
    assert set(CAPACITIES) == set(Capacity)


@pytest.mark.parametrize(("key", "value"), [("capacity", "small"), ("nodes_entry", "8443")])
def test_other_values_stop_the_synthesis(key: str, value: str) -> None:
    with pytest.raises(ContextError, match=f"'{key}'"):
        load_config({**default_context(), key: value})


@pytest.mark.parametrize("key", ["capacity", "nodes_entry"])
def test_missing_values_stop_the_synthesis(key: str) -> None:
    context = {k: v for k, v in default_context().items() if k != key}
    with pytest.raises(ContextError, match=f"Falta el contexto '{key}'"):
        load_config(context)


def test_the_shared_entry_needs_mutual_tls_in_the_load_balancer() -> None:
    with pytest.raises(ContextError, match="nodes_entry"):
        load_config({**default_context(), "nodes_entry": "shared", "nodes_tls_mode": "passthrough"})


def test_staging_rehearses_the_shape_that_will_be_deployed() -> None:
    config = load_config({**shipped_context(), "environment": "staging-3"})
    assert config.capacity is ECONOMY_CAPACITY
    assert (config.api_min_tasks, config.worker_min_tasks) == (1, 1)


# --- Garantías: lo único que cambia entre modalidades --------------------------------------

# Pila → tipo → propiedades que pueden cambiar. ``None``: el recurso puede faltar, pero si sigue es
# idéntico (la conexión privada de S3 conserva su política y sus rutas).
ECONOMY_DIFFERENCES: Mapping[str, Mapping[str, frozenset[str] | None]] = {
    "foundation": {
        "AWS::Budgets::Budget": frozenset({"Budget", "NotificationsWithSubscribers"}),
        "AWS::EC2::VPCEndpoint": None,
        "AWS::EC2::SecurityGroup": None,
        "AWS::EC2::SecurityGroupEgress": None,
        "AWS::EC2::SecurityGroupIngress": None,
    },
    "data": {
        "AWS::RDS::DBInstance": frozenset(
            {"DBInstanceClass", "MultiAZ", "AllocatedStorage", "MaxAllocatedStorage"}
        ),
        "AWS::S3::Bucket": frozenset({"MetricsConfigurations"}),
    },
    "edge": {},
    "compute": {
        "AWS::ECS::Cluster": frozenset({"ClusterSettings"}),
        "AWS::ECS::Service": frozenset({"DesiredCount"}),
        TASK_DEFINITION: frozenset({"Cpu", "Memory", "ContainerDefinitions"}),
        "AWS::ApplicationAutoScaling::ScalableTarget": frozenset({"MinCapacity", "MaxCapacity"}),
    },
    "observability": {
        ALARM: None,
        "AWS::CloudWatch::Dashboard": frozenset({"DashboardBody"}),
    },
    "loop": {
        ALARM: None,
        "AWS::EC2::VPCEndpoint": None,
        "AWS::EC2::SecurityGroup": None,
        "AWS::EC2::SecurityGroupIngress": None,
    },
    "datasets": {},
}
# Alarmas que siguen con otro valor: el umbral va con el tamaño de la base, y la del trabajador usa
# una métrica gratuita en vez de Container Insights.
ECONOMY_ALARM_CHANGES: Mapping[str, frozenset[str]] = {
    "worker-absent": frozenset({"MetricName", "Namespace", "Statistic"}),
    "rds-storage-low": frozenset({"Threshold"}),
    "rds-connections-high": frozenset({"Threshold", "AlarmDescription"}),
}


def _permitted_changes(
    permitted: frozenset[str] | None, resource: Mapping[str, Any]
) -> frozenset[str]:
    if permitted is not None:
        return permitted
    if resource["Type"] != ALARM:
        return frozenset()
    name = str(properties(resource)["AlarmName"])
    (found,) = [v for k, v in ECONOMY_ALARM_CHANGES.items() if name.endswith(f"-{k}")] or [
        frozenset()
    ]
    return found


@pytest.mark.parametrize("key", sorted(ECONOMY_DIFFERENCES))
def test_the_economy_only_differs_where_it_is_declared(
    key: str, full: Synthesized, economy: Synthesized
) -> None:
    allowed = ECONOMY_DIFFERENCES[key]
    before = dict(resources(_stack(full, key)))
    after = dict(resources(_stack(economy, key)))
    assert set(after) <= set(before), f"recursos nuevos: {sorted(set(after) - set(before))}"
    for logical_id, resource in before.items():
        permitted = allowed.get(resource["Type"], frozenset())
        if logical_id not in after:
            assert permitted is None, f"falta {resource['Type']} {logical_id}"
            continue
        other = after[logical_id]
        changed = {
            name
            for name in {*properties(resource), *properties(other)}
            if properties(resource).get(name) != properties(other).get(name)
        }
        outer = {name for name in {*resource, *other} if resource.get(name) != other.get(name)}
        assert outer <= {"Properties"}, (logical_id, outer)
        assert changed <= _permitted_changes(permitted, resource), (logical_id, changed)


def test_containers_only_change_the_collector_configuration(
    full: Synthesized, economy: Synthesized
) -> None:
    before = dict(_of_type(_stack(full, "compute"), TASK_DEFINITION))
    for logical_id, task in _of_type(_stack(economy, "compute"), TASK_DEFINITION):
        old = properties(before[logical_id])["ContainerDefinitions"]
        new = properties(task)["ContainerDefinitions"]
        assert [c["Name"] for c in old] == [c["Name"] for c in new]
        for one, two in zip(old, new, strict=True):
            ignored = {"Environment"} if one["Name"] == "otel" else set()
            assert {k: v for k, v in one.items() if k not in ignored} == {
                k: v for k, v in two.items() if k not in ignored
            }, one["Name"]


def test_the_database_keeps_its_guarantees_in_every_capacity(
    capacity_deployment: Synthesized,
) -> None:
    ((_, database),) = _of_type(_stack(capacity_deployment, "data"), "AWS::RDS::DBInstance")
    props = properties(database)
    assert props["StorageEncrypted"] is True and props["KmsKeyId"]
    assert props["PubliclyAccessible"] is False
    if capacity_deployment.config.ephemeral:
        return
    assert props["BackupRetentionPeriod"] == 35
    assert props["DeletionProtection"] is True
    assert database["DeletionPolicy"] == "Retain"
    assert database["UpdateReplacePolicy"] == "Snapshot"


def test_the_economy_database_is_small_and_its_disk_is_capped(economy: Synthesized) -> None:
    ((_, database),) = _of_type(_stack(economy, "data"), "AWS::RDS::DBInstance")
    props = properties(database)
    assert props["DBInstanceClass"] == "db.t4g.small"
    assert props["MultiAZ"] is False
    assert (props["AllocatedStorage"], props["MaxAllocatedStorage"]) == ("20", 100)


def test_locks_and_monthly_copies_stay_in_the_economy(economy: Synthesized) -> None:
    template = _stack(economy, "data")
    locks = {}
    for _, bucket in _of_type(template, "AWS::S3::Bucket"):
        rule = properties(bucket).get("ObjectLockConfiguration", {}).get("Rule", {})
        if retention := rule.get("DefaultRetention"):
            name = (physical_name(bucket, template) or "").split("-<")[0]
            locks[name] = (retention["Mode"], retention["Days"])
    assert locks == {"vigia-evidence": ("GOVERNANCE", 365), "vigia-archive": ("COMPLIANCE", 3653)}
    ((_, plan),) = _of_type(template, "AWS::Backup::BackupPlan")
    (rule,) = properties(plan)["BackupPlan"]["BackupPlanRule"]
    assert rule["Lifecycle"] == {"DeleteAfterDays": 365}
    assert _of_type(template, "AWS::Backup::BackupSelection")


# --- Red ----------------------------------------------------------------------------------


def test_the_economy_has_no_interface_endpoint_and_keeps_the_free_one(
    full: Synthesized, economy: Synthesized
) -> None:
    (gateway,) = [properties(r) for r in _all(economy, "AWS::EC2::VPCEndpoint")]
    assert gateway["VpcEndpointType"] == "Gateway"
    assert gateway["PolicyDocument"]["Statement"]
    (before,) = [
        properties(r)
        for r in _all(full, "AWS::EC2::VPCEndpoint")
        if properties(r).get("VpcEndpointType") == "Gateway"
    ]
    assert gateway == before
    names = {
        properties(r)["GroupName"]
        for _, r in _of_type(_stack(economy, "foundation"), SECURITY_GROUP)
    }
    assert names == {"sg-api", "sg-worker", "sg-tasks", "sg-db"}


def test_economy_tasks_only_reach_the_database_and_https(economy: Synthesized) -> None:
    """Sin puntos privados, 443 sigue siendo el único puerto hacia Internet, y nada entra."""
    template = _stack(economy, "foundation")
    groups = [properties(group) for _, group in _of_type(template, SECURITY_GROUP)]
    to_internet = {
        props["GroupName"]: [
            (rule["IpProtocol"], rule["FromPort"], rule["ToPort"])
            for rule in props.get("SecurityGroupEgress", [])
            if rule.get("CidrIp") == "0.0.0.0/0"
        ]
        for props in groups
        if props["GroupName"] != "sg-db"
    }
    https = [("tcp", 443, 443)]
    assert to_internet == {"sg-api": https, "sg-worker": https, "sg-tasks": https}
    for _, rule in _of_type(template, "AWS::EC2::SecurityGroupEgress"):
        assert (properties(rule)["FromPort"], properties(rule)["ToPort"]) == (5432, 5432)
    assert all("SecurityGroupIngress" not in props for props in groups)


def test_the_email_queue_still_demands_tls_and_names_its_consumer(economy: Synthesized) -> None:
    """El punto privado de la cola limitaba quién la usa; sin él lo hace la propia cola."""
    policies = _of_type(_stack(economy, "loop"), "AWS::SQS::QueuePolicy")
    assert len(policies) == 2
    for _, policy in policies:
        statements = properties(policy)["PolicyDocument"]["Statement"]
        assert "WorkerConsumes" in {s.get("Sid") for s in statements}
        assert any(
            s["Effect"] == "Deny" and s["Condition"] == {"Bool": {"aws:SecureTransport": "false"}}
            for s in statements
        )


# --- Vigilancia ---------------------------------------------------------------------------


def _metrics(alarm: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    props = properties(alarm)
    if "MetricName" in props:
        return [props]
    return [m["MetricStat"]["Metric"] for m in props["Metrics"] if "MetricStat" in m]


def _alarms(deployment: Synthesized, *stacks: str) -> dict[str, Mapping[str, Any]]:
    """Alarmas por su clave; las de escalado, sin nombre, por su identificador."""
    suffix = deployment.config.name_suffix
    return {
        str(properties(alarm).get("AlarmName", logical_id))
        .removeprefix("vigia-")
        .removesuffix(suffix): alarm
        for key in stacks
        for logical_id, alarm in _of_type(_stack(deployment, key), ALARM)
    }


def test_every_essential_alarm_is_one_of_the_design(full: Synthesized) -> None:
    """Una clave mal escrita sería una alarma que nadie crea."""
    design = set(_alarms(full, "observability", "loop")) | NAT_PER_ZONE_ALARMS
    assert design >= ESSENTIAL_ALARMS, ESSENTIAL_ALARMS - design


@pytest.mark.parametrize("name", ["pilot-economy", "pilot-economy-shared", "staging-8"])
def test_the_economy_creates_exactly_the_essential_alarms(name: str) -> None:
    deployment = _synthesized(name)
    expected = set(ESSENTIAL_ALARMS) - NAT_PER_ZONE_ALARMS
    if not deployment.config.waf_enabled:
        expected -= {"waf-blocked-spike"}
    assert set(_alarms(deployment, "observability", "loop")) == expected


@pytest.mark.parametrize(
    "key",
    [
        "integrity-compromised",
        "security-alert",
        "periodic-task-stale-detect-mute-nodes",
        "node-permanent-reject-rate",
        "periodic-task-stale-archive-audit-partitions",
        "periodic-task-stale-evidence-sample",
        "periodic-task-stale-review-reminders",
        "periodic-task-stale-interim-control-review-due",
        "restore-drill-overdue",
        "rds-storage-low",
        "worker-absent",
        "availability-internal-probe",
        "email-events-dlq",
        "otel-dropped",
    ],
)
def test_alarms_that_no_saving_may_remove(key: str) -> None:
    assert key in ESSENTIAL_ALARMS


def test_essential_alarms_all_reach_the_alerts_topic(economy: Synthesized) -> None:
    for key, alarm in _alarms(economy, "observability", "loop", "edge").items():
        assert len(properties(alarm)["AlarmActions"]) == 1, key


def test_the_worker_alarm_fires_without_container_insights(economy: Synthesized) -> None:
    """Sin tareas, ECS no publica CPU: la falta de datos tiene que disparar."""
    props = properties(_alarms(economy, "observability")["worker-absent"])
    assert (props["Namespace"], props["MetricName"], props["Statistic"]) == (
        "AWS/ECS",
        "CPUUtilization",
        "SampleCount",
    )
    assert props["TreatMissingData"] == "breaching"
    assert (props["Threshold"], props["ComparisonOperator"]) == (1, "LessThanThreshold")
    dimensions = {d["Name"]: d["Value"] for d in props["Dimensions"]}
    assert dimensions == {"ClusterName": "vigia-pilot", "ServiceName": "vigia-worker"}


def test_storage_alarm_follows_the_size_of_the_disk(
    full: Synthesized, economy: Synthesized
) -> None:
    for deployment, gigabytes in ((full, 100), (economy, 20)):
        alarm = properties(_alarms(deployment, "observability")["rds-storage-low"])
        assert alarm["Threshold"] == gigabytes * 1024**3 * 20 / 100


Declaration = tuple[frozenset[str], str, tuple[list[str], str] | None]


def _declarations(text: str) -> list[Declaration]:
    """``(dimensiones, selector de nombre, (etiquetas, condición))`` de ``metric_declarations``."""
    body = text[text.index("metric_declarations:") : text.index("\n  debug:")]
    found: list[Declaration] = []
    for block in body.split("- dimensions:")[1:]:
        (dimensions,) = re.findall(r"- \[([a-z_, ]+)\]\n\s+metric_name_selectors", block)
        names, _, rest = block.partition("label_matchers:")
        matcher = None
        if rest:
            # Una sola condición: si hubiera dos, el colector las sumaría.
            ((labels, regex),) = re.findall(r'label_names: \[([a-z_, ]+)\]\n\s+regex: "(.*)"', rest)
            matcher = (labels.split(", "), regex)
        for selector in re.findall(r'- "(.*)"', names):
            found.append((frozenset(dimensions.split(", ")), selector, matcher))
    return found


def _published(declarations: list[Declaration], name: str, labels: Mapping[str, str]) -> bool:
    for dimensions, selector, matcher in declarations:
        if dimensions == set(labels) and re.search(selector, name):
            if matcher is None:
                return True
            keys, regex = matcher
            if re.search(regex, ";".join(labels[key] for key in keys)):
                return True
    return False


def _included(text: str) -> set[str]:
    return set(re.findall(r"^          - ([a-z_]+)$", text, re.M))


def _own_series(deployment: Synthesized) -> set[tuple[str, tuple[tuple[str, str], ...]]]:
    return {
        (metric["MetricName"], tuple(sorted((d["Name"], d["Value"]) for d in metric["Dimensions"])))
        for alarm in _alarms(deployment, "compute", "observability", "loop").values()
        for metric in _metrics(alarm)
        if metric["Namespace"] == OWN_NAMESPACE
    }


def test_the_collector_publishes_every_series_that_an_essential_alarm_reads(
    economy: Synthesized,
) -> None:
    """Una alarma sobre una serie que nadie publica no avisa nunca."""
    text = ESSENTIAL_COLLECTOR_CONFIG.read_text(encoding="utf-8")
    declarations = _declarations(text)
    series = _own_series(economy)
    assert series
    for name, labels in series:
        assert name in _included(text), f"el filtro descarta {name}"
        assert _published(declarations, name, dict(labels)), (name, labels)


def test_the_collector_publishes_nothing_that_no_alarm_reads(
    full: Synthesized, economy: Synthesized
) -> None:
    """Cada serie propia se cobra. Contra las que leen todas las alarmas del diseño."""
    text = ESSENTIAL_COLLECTOR_CONFIG.read_text(encoding="utf-8")
    declarations = _declarations(text)
    read = _own_series(economy)
    assert _included(text) == {name for name, _ in read}
    for dimensions, selector, _ in declarations:
        assert any(
            re.search(selector, name) and dimensions == {key for key, _ in labels}
            for name, labels in read
        ), f"declaración sin alarma: {selector}"
    extra = {
        (name, labels)
        for name, labels in _own_series(full) - read
        if _published(declarations, name, dict(labels))
    }
    assert extra == set()
    errors = {"service": "vigia-api", "environment": "pilot", "route": "/api/nodes/findings"}
    for status, published in (("4xx", True), ("5xx", False)):
        labels = {**errors, "status_class": status}
        assert _published(declarations, "http_server_errors_total", labels) is published


def test_the_essential_collector_keeps_the_privacy_filter_and_the_local_receiver() -> None:
    def section(text: str) -> list[str]:
        body = text[text.index("\nreceivers:") : text.index("\n  attributes/dimensions:")]
        return [line for line in body.splitlines() if line.strip() and "#" not in line]

    design = COLLECTOR_CONFIG.read_text(encoding="utf-8")
    essential = ESSENTIAL_COLLECTOR_CONFIG.read_text(encoding="utf-8")
    assert section(design) == section(essential)
    pipeline = essential[essential.index("\n    metrics:\n      receivers") :]
    assert "- attributes/allowlist" in pipeline


def test_the_economy_drops_traces_without_refusing_them(economy: Synthesized) -> None:
    """Se reciben y se descartan: rechazarlas contaría como perdidas (``otel-dropped``)."""
    configurations = [
        entry["Value"]
        for task in _all(economy, TASK_DEFINITION)
        for container in properties(task)["ContainerDefinitions"]
        for entry in container.get("Environment", [])
        if entry["Name"] == "AOT_CONFIG_CONTENT"
    ]
    assert len(configurations) == 2
    for text in configurations:
        assert "awsxray" not in text
        traces = text[text.index("\n    traces:\n      receivers") :].split("\n    metrics:")[0]
        assert "receivers: [otlp]" in traces
        assert "filter/no_traces" in traces


def test_the_economy_pays_for_no_optional_metric(economy: Synthesized) -> None:
    (cluster,) = _all(economy, "AWS::ECS::Cluster")
    assert properties(cluster)["ClusterSettings"] == [
        {"Name": "containerInsights", "Value": "disabled"}
    ]
    assert all(
        "MetricsConfigurations" not in properties(b) for b in _all(economy, "AWS::S3::Bucket")
    )
    for alarm in _alarms(economy, "observability", "loop").values():
        for metric in _metrics(alarm):
            assert metric["Namespace"] not in {"ECS/ContainerInsights", "AWS/S3"}
    template = _stack(economy, "observability")
    ((_, dashboard),) = _of_type(template, "AWS::CloudWatch::Dashboard")
    body = render(properties(dashboard)["DashboardBody"], template)
    assert set(re.findall(r'\["((?:AWS|ECS|Vigia)/[A-Za-z0-9]+)"', body)) == FREE_NAMESPACES


@pytest.mark.parametrize(
    ("name", "amount", "percentages"),
    [("pilot-economy", 280, [90, 100]), ("pilot", 400, [80, 100])],
)
def test_the_monthly_budget_follows_the_capacity(
    name: str, amount: int, percentages: list[int]
) -> None:
    budgets = {
        properties(r)["Budget"]["BudgetName"]: properties(r)
        for r in _all(_synthesized(name), "AWS::Budgets::Budget")
    }
    monthly = budgets["vigia-monthly"]
    assert monthly["Budget"]["BudgetLimit"] == {"Amount": amount, "Unit": "USD"}
    thresholds = [n["Notification"]["Threshold"] for n in monthly["NotificationsWithSubscribers"]]
    assert thresholds == percentages
    assert budgets["vigia-staging"]["Budget"]["BudgetLimit"]["Amount"] == 40


# --- Entrada de nodos compartida -----------------------------------------------------------


def _listeners(deployment: Synthesized) -> dict[int, tuple[str, Mapping[str, Any]]]:
    return {
        properties(r)["Port"]: (i, properties(r))
        for i, r in _of_type(_stack(deployment, "edge"), LISTENER)
    }


def _rules(template: Mapping[str, Any], listener_id: str) -> list[dict[str, Any]]:
    found = [
        {k: v for k, v in properties(r).items() if k != "ListenerArn"}
        for _, r in _of_type(template, LISTENER_RULE)
        if reference_target(properties(r)["ListenerArn"]) == listener_id
    ]
    return sorted(found, key=lambda rule: int(rule["Priority"]))


def _dedicated_listener(full: Synthesized, *, mutual: bool) -> tuple[str, Mapping[str, Any]]:
    (found,) = [
        (i, properties(r))
        for i, r in _of_type(_stack(full, "edge"), LISTENER)
        if ("MutualAuthentication" in properties(r)) is mutual
    ]
    return found


def test_one_load_balancer_with_443_for_people_and_8443_for_nodes(shared: Synthesized) -> None:
    template = _stack(shared, "edge")
    ((balancer_id, balancer),) = _of_type(template, LOAD_BALANCER)
    assert physical_name(balancer, template) == shared.config.resource_name("alb-app")
    attributes = {a["Key"]: a["Value"] for a in properties(balancer)["LoadBalancerAttributes"]}
    assert attributes["access_logs.s3.enabled"] == "true"
    listeners = _listeners(shared)
    assert set(listeners) == {443, 8443}
    assert {reference_target(p["LoadBalancerArn"]) for _, p in listeners.values()} == {balancer_id}
    # Las personas no tienen certificado: por 443 no se les pide.
    assert "MutualAuthentication" not in listeners[443][1]


def test_the_shared_node_listener_demands_the_same_as_the_dedicated_one(full: Synthesized) -> None:
    """Mismo modo, almacén, política TLS, certificado, acción por defecto y regla única."""
    both = _synthesized("pilot-full-shared")
    dedicated_id, dedicated = _dedicated_listener(full, mutual=True)
    shared_id, listener = _listeners(both)[8443]
    assert listener["MutualAuthentication"]["Mode"] == "verify"
    assert listener["MutualAuthentication"]["IgnoreClientCertificateExpiry"] is False
    assert reference_target(listener["MutualAuthentication"]["TrustStoreArn"])
    ignored = {"Port", "LoadBalancerArn"}
    assert {k: v for k, v in listener.items() if k not in ignored} == {
        k: v for k, v in dedicated.items() if k not in ignored
    }
    (rule,) = _rules(_stack(both, "edge"), shared_id)
    assert [rule] == _rules(_stack(full, "edge"), dedicated_id)
    assert rule["Conditions"] == [
        {"Field": "path-pattern", "PathPatternConfig": {"Values": ["/api/nodes/*"]}}
    ]


def test_people_see_the_same_rules_with_the_shared_entry(full: Synthesized) -> None:
    both = _synthesized("pilot-full-shared")
    dedicated_id, _ = _dedicated_listener(full, mutual=False)
    expected = _rules(_stack(full, "edge"), dedicated_id)
    assert expected
    assert _rules(_stack(both, "edge"), _listeners(both)[443][0]) == expected


def _public_ports(deployment: Synthesized) -> set[int]:
    return {
        rule["FromPort"]
        for group in _all(deployment, SECURITY_GROUP)
        for rule in properties(group).get("SecurityGroupIngress", [])
        if rule.get("CidrIp") == "0.0.0.0/0"
    }


def test_8443_stays_closed_until_its_listener_exists() -> None:
    """En el primer despliegue no hay raíz: abrir 8443 sería abrirlo sin autenticación mutua."""
    first = _synthesized("pilot-economy-shared-first-deploy")
    assert set(_listeners(first)) == {443}
    assert _public_ports(first) == {443}


def test_the_shared_entry_opens_only_443_and_8443(shared: Synthesized) -> None:
    assert _public_ports(shared) == {443, 8443}


def test_the_shared_load_balancer_reaches_only_the_api(shared: Synthesized) -> None:
    """La garantía de ``test_load_balancer_groups_reach_only_sg_api`` con un solo balanceador: sale
    solo hacia ``sg-api`` en 8000, y ``sg-api`` no admite a nadie más."""
    template = _stack(shared, "edge")
    ((group_id, group),) = _of_type(template, SECURITY_GROUP)
    assert properties(group)["GroupName"] == "sg-alb-app"
    ((_, balancer),) = _of_type(template, LOAD_BALANCER)
    assert [reference_target(g) for g in properties(balancer)["SecurityGroups"]] == [group_id]
    (out,) = [properties(r) for _, r in _of_type(template, "AWS::EC2::SecurityGroupEgress")]
    (into,) = [properties(r) for _, r in _of_type(template, "AWS::EC2::SecurityGroupIngress")]
    for rule in (out, into):
        assert (rule["IpProtocol"], rule["FromPort"], rule["ToPort"]) == ("tcp", 8000, 8000)
        assert not {"CidrIp", "CidrIpv6"} & set(rule)
    assert reference_target(out["GroupId"]) == group_id
    assert reference_target(into["SourceSecurityGroupId"]) == group_id
    foundation = _stack(shared, "foundation")
    (api_id,) = [
        logical_id
        for logical_id, r in _of_type(foundation, SECURITY_GROUP)
        if properties(r)["GroupName"] == "sg-api"
    ]
    assert into["GroupId"] == out["DestinationSecurityGroupId"]
    assert api_id in str(into["GroupId"])
    assert not properties(group).get("SecurityGroupEgress")


def test_8443_without_mutual_tls_breaks_the_security_rule() -> None:
    """La excepción de SECURITY-07 depende del certificado, no del puerto."""
    template = _stack(_synthesized("pilot-economy-shared"), "edge")
    assert not check_public_ingress("edge", template)
    weakened: dict[str, Any] = {"Resources": {}}
    for logical_id, resource in resources(template):
        copy = dict(resource)
        if copy["Type"] == LISTENER:
            copy["Properties"] = {
                k: v for k, v in properties(resource).items() if k != "MutualAuthentication"
            }
        weakened["Resources"][logical_id] = copy
    found = check_public_ingress("edge", weakened)
    assert len(found) == 1 and "8443-8443" in found[0].detail, describe(found)


def _environment(deployment: Synthesized, family: str) -> dict[str, str]:
    template = _stack(deployment, "compute")
    for _, task in _of_type(template, TASK_DEFINITION):
        for container in properties(task)["ContainerDefinitions"]:
            if container["Name"] == family:
                entries = container.get("Environment", [])
                return {e["Name"]: render(e["Value"], template) for e in entries}
    raise AssertionError(family)


def test_nodes_receive_the_address_with_its_port(shared: Synthesized, full: Synthesized) -> None:
    assert _environment(shared, "api")["VIGIA_NODES_BASE_URL"].endswith(":8443/api/nodes")
    dedicated = _environment(full, "api")["VIGIA_NODES_BASE_URL"]
    assert ":8443" not in dedicated and dedicated.endswith("/api/nodes")


def test_the_outside_probe_of_the_nodes_uses_the_right_port(shared: Synthesized) -> None:
    checks = {
        tag["Value"]: properties(r)["HealthCheckConfig"]
        for r in _all(shared, "AWS::Route53::HealthCheck")
        for tag in properties(r)["HealthCheckTags"]
        if tag["Key"] == "Name"
    }
    assert checks[shared.config.resource_name("nodes")]["Port"] == 8443
    assert checks[shared.config.resource_name("app")]["Port"] == 443


def test_shared_error_rates_do_not_mix_people_and_nodes(shared: Synthesized) -> None:
    alarms = _alarms(shared, "observability")
    groups = []
    for key in ("server-error-rate-app", "server-error-rate-nodes"):
        targets = {
            str(d["Value"])
            for metric in _metrics(alarms[key])
            for d in metric["Dimensions"]
            if d["Name"] == "TargetGroup"
        }
        assert len(targets) == 1, key
        groups.append(targets)
    assert groups[0] != groups[1]


# --- Cortafuegos con la entrada compartida ---------------------------------------------------


def _matches(statement: Mapping[str, Any], path: str) -> bool:
    """Evalúa las sentencias de ruta del cortafuegos como las describe su documentación."""
    (kind,) = statement
    body = statement[kind]
    if kind == "NotStatement":
        return not _matches(body["Statement"], path)
    if kind == "OrStatement":
        return any(_matches(s, path) for s in body["Statements"])
    assert kind == "ByteMatchStatement", kind
    assert body["FieldToMatch"] == {"UriPath": {}}
    for transformation in sorted(body["TextTransformations"], key=lambda t: int(t["Priority"])):
        assert transformation["Type"] in {"NONE", "URL_DECODE"}
        if transformation["Type"] == "URL_DECODE":
            path = unquote(path)
    needle = str(body["SearchString"])
    return {
        "EXACTLY": path == needle,
        "STARTS_WITH": path.startswith(needle),
        "CONTAINS": needle in path,
    }[str(body["PositionalConstraint"])]


def _watched(deployment: Synthesized, path: str) -> dict[str, bool]:
    """Regla → si inspecciona ``path``."""
    ((_, acl),) = _of_type(_stack(deployment, "edge"), "AWS::WAFv2::WebACL")
    result = {}
    for rule in properties(acl)["Rules"]:
        (body,) = rule["Statement"].values()
        scope = body.get("ScopeDownStatement")
        result[rule["Name"]] = scope is None or _matches(scope, path)
    return result


INSPECTED = {
    "general-rate",
    "AWSManagedRulesAmazonIpReputationList",
    "AWSManagedRulesCommonRuleSet",
    "AWSManagedRulesKnownBadInputsRuleSet",
}


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/auth/login",
        "/api/nodes",
        "/api/nodesx",
        "/api/nodes/enrollment",
        # Retrocesos y codificaciones que podrían disfrazar otra ruta.
        "/api/nodes/../auth/login",
        "/api/nodes/%2e%2e/auth/login",
        "/api/nodes/%252e%252e/auth/login",
        "/api/nodes/..%2fauth/login",
        "//api/nodes/heartbeats",
        "/api%2fnodes/heartbeats",
        "/API/NODES/heartbeats",
    ],
)
def test_the_firewall_still_inspects_everything_people_can_reach(path: str) -> None:
    watched = _watched(_synthesized("pilot-economy-shared"), path)
    assert {rule for rule in INSPECTED if watched[rule]} == INSPECTED


@pytest.mark.parametrize(
    "path", ["/api/nodes/heartbeats", "/api/nodes/episode-photos", "/api/nodes/findings"]
)
def test_what_the_firewall_skips_is_a_404_for_people(path: str) -> None:
    """Lo excluido solo lo contesta la escucha con certificado: por 443 es un ``404`` fijo."""
    deployment = _synthesized("pilot-economy-shared")
    watched = _watched(deployment, path)
    assert not any(watched[rule] for rule in INSPECTED)
    rules = _rules(_stack(deployment, "edge"), _listeners(deployment)[443][0])
    answers = [
        rule["Actions"][0]
        for rule in rules
        for condition in rule["Conditions"]
        if condition["Field"] == "path-pattern"
        and any(fnmatch.fnmatchcase(path, p) for p in condition["PathPatternConfig"]["Values"])
    ]
    assert answers[0]["FixedResponseConfig"]["StatusCode"] == "404"


def test_the_enrollment_limit_survives_the_shared_entry() -> None:
    deployment = _synthesized("pilot-economy-shared")
    assert _watched(deployment, "/api/nodes/enrollment")["enrollment-rate"]
    assert not _watched(deployment, "/auth/login")["enrollment-rate"]


def test_the_firewall_protects_the_people_of_every_permanent_capacity(
    capacity_deployment: Synthesized,
) -> None:
    template = _stack(capacity_deployment, "edge")
    associations = _of_type(template, "AWS::WAFv2::WebACLAssociation")
    if capacity_deployment.config.ephemeral:
        assert not associations
        return
    ((_, association),) = associations
    target = reference_target(properties(association)["ResourceArn"])
    balancers = dict(_of_type(template, LOAD_BALANCER))
    assert physical_name(balancers[str(target)], template) == "vigia-alb-app"


def test_with_two_load_balancers_the_firewall_has_no_exception(economy: Synthesized) -> None:
    ((_, acl),) = _of_type(_stack(economy, "edge"), "AWS::WAFv2::WebACL")
    for rule in properties(acl)["Rules"]:
        if rule["Name"] != "enrollment-rate":
            (body,) = rule["Statement"].values()
            assert "ScopeDownStatement" not in body, rule["Name"]


# --- Lo que impedía usar la plataforma -------------------------------------------------------


def _statements(deployment: Synthesized, sid: str) -> dict[str, Mapping[str, Any]]:
    template = _stack(deployment, "compute")
    return {
        str(physical_name(policy, template)): statement
        for _, policy in _of_type(template, "AWS::IAM::ManagedPolicy")
        for statement in properties(policy)["PolicyDocument"]["Statement"]
        if statement.get("Sid") == sid
    }


def test_enrollment_reads_the_secret_that_bootstrap_creates(economy: Synthesized) -> None:
    """VIG-174. El nombre es el mismo en quien la crea y en quien la lee, y nadie la reescribe."""
    variable = "VIGIA_ENROLLMENT_SOURCE_KEY_SECRET"
    name = "vigia/pilot/enrollment/source-key"
    for family in ("api", "admin"):
        assert _environment(economy, family)[variable] == name, family
    for family in ("worker", "migrate"):
        assert variable not in _environment(economy, family), family
    template = _stack(economy, "compute")
    ((reader, read),) = _statements(economy, "ReadEnrollmentSourceKey").items()
    ((creator, create),) = _statements(economy, "CreateEnrollmentSourceKey").items()
    assert (reader, read["Action"]) == ("vigia-api-task", "secretsmanager:GetSecretValue")
    assert (creator, create["Action"]) == ("vigia-admin-task", "secretsmanager:CreateSecret")
    for statement in (read, create):
        assert render(statement["Resource"], template).endswith(f":secret:{name}-??????")


def test_the_worker_can_send_email_and_read_its_bounces(economy: Synthesized) -> None:
    environment = _environment(economy, "worker")
    (queue,) = [
        properties(r)["QueueName"]
        for r in _all(economy, "AWS::SQS::Queue")
        if "dlq" not in properties(r)["QueueName"]
    ]
    assert environment["VIGIA_EMAIL_EVENTS_QUEUE_URL"].endswith(
        f".amazonaws.com/<AccountId>/{queue}"
    )
    assert environment["VIGIA_EMAIL_SENDER_DOMAIN"]
    assert "VIGIA_EMAIL_SENDER_DOMAIN" not in _environment(economy, "api")


def test_staging_never_gets_a_sender_it_did_not_verify() -> None:
    assert "VIGIA_EMAIL_SENDER_DOMAIN" not in _environment(_synthesized("staging-8"), "worker")


def test_the_deploy_role_trusts_only_the_immutable_identity(economy: Synthesized) -> None:
    """GitHub firma con los identificadores del propietario y del repositorio. Aceptar también el
    formato anterior dejaría entrar a un repositorio recreado con el mismo nombre."""
    owner, name = GITHUB_REPOSITORY.split("/")
    assert re.fullmatch(rf"{owner}@\d+/{name}@\d+", GITHUB_SUBJECT_REPOSITORY)
    (role,) = [
        r
        for r in _all(economy, "AWS::IAM::Role")
        if properties(r).get("RoleName") == "vigia-deploy"
    ]
    (trust,) = properties(role)["AssumeRolePolicyDocument"]["Statement"]
    assert trust["Condition"]["StringEquals"]["token.actions.githubusercontent.com:sub"] == [
        f"repo:{GITHUB_SUBJECT_REPOSITORY}:environment:pilot",
        f"repo:{GITHUB_SUBJECT_REPOSITORY}:environment:staging",
    ]
