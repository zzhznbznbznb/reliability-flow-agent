"""Pure evaluation of a completed SimulationResult."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any, Iterable

from app.domain.process_ir import ProcessDocument, StatusDefinition
from app.domain.reliability_ir import (
    ReliabilityDocument,
    lambda_unit_for_simulation_unit,
)
from app.evaluation.models import (
    METRIC_SEMANTICS_VERSION,
    EntityMetrics,
    EvaluationConfig,
    EvaluationResult,
    EvaluationTargets,
    EvaluationWarning,
    NodeMetrics,
    OverallMetrics,
    PerEntityNodeMetrics,
    ProcessBinding,
    ReliabilityBinding,
    TargetResult,
    TargetStatus,
    TestMetrics,
)
from app.simulation.config import convert_time
from app.simulation.models import (
    EntitySimulationResult,
    RUNTIME_SEMANTIC_VERSION,
    ReliabilitySample,
    SimulationResult,
)

def _iter_nodes(nodes):
    for node in nodes:
        yield node
        if node.subflow is not None:
            yield from _iter_nodes(node.subflow.nodes)


def _iter_nodes_with_scope(nodes, path=()):
    for node in nodes:
        yield node, path
        if node.subflow is not None:
            yield from _iter_nodes_with_scope(
                node.subflow.nodes, path + (node.id,)
            )


def _first_stage_task_id(node) -> str | None:
    if node.subflow is None:
        return None
    for child in node.subflow.nodes:
        if child.type == "task":
            return child.id
        nested = _first_stage_task_id(child)
        if nested is not None:
            return nested
    return None

def _config_distribution(config_item) -> str:
    return getattr(config_item, "distribution", "exponential")


def _config_eta(config_item, simulation_unit: str) -> float | None:
    if getattr(config_item, "eta", None) is None:
        return None
    unit = (
        getattr(config_item, "eta_unit", None)
        or getattr(config_item, "lambda_unit", "per_day")
    )
    return convert_time(
        float(config_item.eta), unit.removeprefix("per_"), simulation_unit
    )



_LIMITATIONS = [
    "单次仿真经验指标，不提供统计置信区间。",
    "阶段节点按时间步条件故障概率抽样，指数与 Weibull 共用贮存/值班累计暴露时间。",
    "阶段访问生存概率使用共享累计年龄和对应分布参数计算。",
    "阶段节点的设备理论生存概率按该设备实际经历的阶段访问序列相乘；"
    "访问序列本身受故障结果影响，因此不是前瞻性的系统可靠度。",
    "阶段节点的联合理论无故障概率未输出，因为实际访问序列依赖故障结果，"
    "无法给出单一且可解释的联合概率。",
    "普通活动节点不配置故障率，只按持续时间执行。",
    "不同节点的理论可靠度不会被合并为系统整体理论可靠度。",
    "装备完好率按指定统计时刻的确认故障快照计算，不要求设备到达流程 end。",
    "维修周期依赖事件顺序重建，当前 Runtime 没有唯一维修周期 ID。",
]


def _finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _canonical_number(value: float) -> int | float:
    numeric = float(value)
    if numeric == 0:
        return 0
    if numeric.is_integer():
        return int(numeric)
    return numeric


def compute_reliability_hash(reliability: ReliabilityDocument) -> str:
    nodes = []
    for config in sorted(reliability.nodes, key=lambda item: item.node_id):
        payload = {
            "node_id": config.node_id,
            "participates": bool(config.participates),
            "distribution": config.distribution,
            "module_type": getattr(config, "module_type", "activity"),
            "stage_task_id": getattr(config, "stage_task_id", None),
            "detection_rate": getattr(config, "detection_rate", None),
            "test_time": getattr(config, "test_time", None),
            "lambda": (
                None
                if config.lambda_per_day is None
                else _canonical_number(config.lambda_per_day)
            ),
            "lambda_unit": config.lambda_unit,
        }
        if config.distribution == "weibull":
            payload["beta"] = (
                None
                if config.beta is None
                else _canonical_number(config.beta)
            )
            payload["eta"] = (
                None
                if config.eta is None
                else _canonical_number(config.eta)
            )
            payload["eta_unit"] = config.eta_unit
        nodes.append(payload)
    payload = {
        "schema_version": reliability.schema_version,
        "nodes": nodes,
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return f"sha256:{hashlib.sha256(encoded).hexdigest()}"


@dataclass
class _ActualReconstruction:
    totals: dict[str, float] = field(default_factory=dict)
    complete: dict[str, bool] = field(default_factory=dict)
    visits: dict[str, int] = field(default_factory=dict)
    anomalies: list[dict[str, Any]] = field(default_factory=list)


def _reconstruct_actual_elapsed(
    entity: EntitySimulationResult,
    ignored_node_ids: set[str] | None = None,
) -> _ActualReconstruction:
    ignored = ignored_node_ids or set()
    reconstruction = _ActualReconstruction()
    open_node: str | None = None
    last_sample_exposure: float | None = None

    def mark_incomplete(node_id: str, code: str, message: str, **details: Any) -> None:
        reconstruction.complete[node_id] = False
        reconstruction.anomalies.append(
            {
                "code": code,
                "node_id": node_id,
                "message": message,
                **details,
            }
        )

    for event in entity.history:
        event_type = event.event_type
        node_id = event.node_id
        if node_id in ignored:
            continue
        if event_type == "node_entered" and node_id is not None:
            reconstruction.totals.setdefault(node_id, 0.0)
            reconstruction.complete.setdefault(node_id, True)
            reconstruction.visits[node_id] = (
                reconstruction.visits.get(node_id, 0) + 1
            )
            if open_node is not None:
                mark_incomplete(
                    open_node,
                    "event_sequence_invalid",
                    "节点访问尚未结束就进入了下一个节点。",
                    next_node_id=node_id,
                )
            open_node = node_id
            last_sample_exposure = None
        elif event_type == "node_completed" and node_id is not None:
            reconstruction.totals.setdefault(node_id, 0.0)
            if open_node is None or open_node != node_id:
                mark_incomplete(
                    node_id,
                    "event_sequence_invalid",
                    "节点完成事件没有对应的打开访问。",
                )
                open_node = None
                last_sample_exposure = None
                continue
            elapsed = event.data.get("elapsed")
            if not _finite(elapsed) or float(elapsed) < 0:
                mark_incomplete(
                    node_id,
                    "event_sequence_invalid",
                    "节点完成事件缺少合法的 elapsed。",
                )
            else:
                reconstruction.totals[node_id] += float(elapsed)
            open_node = None
            last_sample_exposure = None
        elif event_type == "reliability_sample" and node_id is not None:
            if open_node == node_id:
                exposure = event.data.get("exposure_time")
                if _finite(exposure) and float(exposure) >= 0:
                    last_sample_exposure = float(exposure)
                else:
                    mark_incomplete(
                        node_id,
                        "event_sequence_invalid",
                        "可靠性抽样事件缺少合法的 exposure_time。",
                    )
        elif event_type == "reliability_failure" and node_id is not None:
            reconstruction.totals.setdefault(node_id, 0.0)
            if open_node != node_id:
                mark_incomplete(
                    node_id,
                    "event_sequence_invalid",
                    "可靠性故障事件没有对应的打开访问。",
                )
                continue
            if last_sample_exposure is None:
                mark_incomplete(
                    node_id,
                    "event_sequence_invalid",
                    "可靠性故障事件缺少匹配的抽样暴露时间。",
                )
            else:
                reconstruction.totals[node_id] += last_sample_exposure
            open_node = None
            last_sample_exposure = None

    if open_node is not None:
        reconstruction.totals.setdefault(open_node, 0.0)
        if (
            entity.final_node_id == open_node
            and _finite(entity.node_elapsed_time)
            and float(entity.node_elapsed_time) >= 0
        ):
            reconstruction.totals[open_node] += float(entity.node_elapsed_time)
        else:
            mark_incomplete(
                open_node,
                "actual_elapsed_incomplete",
                "仿真结束时打开的节点访问无法还原实际停留时间。",
            )

    for node_id, visits in entity.node_visits.items():
        if node_id in ignored:
            continue
        if visits <= 0:
            continue
        reconstruction.totals.setdefault(node_id, 0.0)
        if node_id not in reconstruction.complete:
            reconstruction.complete[node_id] = False
            reconstruction.anomalies.append(
                {
                    "code": "actual_elapsed_incomplete",
                    "node_id": node_id,
                    "message": "node_visits 记录了一次访问，但事件历史中没有对应访问。",
                }
            )
        elif reconstruction.visits.get(node_id, 0) != visits:
            reconstruction.complete[node_id] = False
            reconstruction.anomalies.append(
                {
                    "code": "node_visit_history_mismatch",
                    "node_id": node_id,
                    "message": "node_visits 计数与 node_entered 事件数不一致。",
                    "node_visits": visits,
                    "event_visits": reconstruction.visits.get(node_id, 0),
                }
            )

    return reconstruction


def _classify_end_state(
    entity: EntitySimulationResult,
    status_map: dict[str, StatusDefinition],
    ongoing_scopes: set[str] | None = None,
) -> str:
    if entity.currently_failed:
        return "bad"
    if (
        ongoing_scopes
        and not entity.completed
        and not entity.stopped
        and ongoing_scopes.intersection(entity.scope_path)
    ):
        return "ongoing"
    status = entity.current_status
    if status is None or status not in status_map:
        return "unknown"
    return "good" if status_map[status].counts_as_available else "bad"


def _infer_step(samples: list[ReliabilitySample]) -> float:
    cumulative = [
        float(sample.cumulative_exposure)
        for sample in samples
        if sample.cumulative_exposure is not None
    ]
    differences = [
        right - left
        for left, right in zip(cumulative, cumulative[1:])
        if right > left
    ]
    if differences:
        first = differences[0]
        if all(math.isclose(item, first, rel_tol=1e-9) for item in differences):
            return first
    positive = [value for value in cumulative if value > 0]
    return min(positive) if positive else 1.0


def _group_stage_visits(
    samples: list[ReliabilitySample],
) -> list[list[ReliabilitySample]]:
    visits: list[list[ReliabilitySample]] = []
    current: list[ReliabilitySample] = []
    previous_cumulative: float | None = None
    for sample in samples:
        cumulative = sample.cumulative_exposure
        starts_new_visit = False
        if current:
            if sample.step_index is not None and sample.step_index == 1:
                starts_new_visit = True
            elif (
                previous_cumulative is not None
                and cumulative is not None
                and cumulative <= previous_cumulative
            ):
                starts_new_visit = True
        if starts_new_visit:
            visits.append(current)
            current = []
        current.append(sample)
        previous_cumulative = cumulative
    if current:
        visits.append(current)
    return visits


def _stage_duration_survival(
    lam: float,
    duration: float | None,
    step: float,
    *,
    distribution: str = "exponential",
    beta: float | None = None,
    eta: float | None = None,
    start_age: float = 0.0,
) -> float:
    if duration is None or duration <= 0:
        return 1.0
    if distribution == "weibull":
        if beta is None or eta is None or beta <= 0 or eta <= 0:
            return 1.0
        exponent_start = (
            0.0
            if start_age <= 0
            else (start_age / eta) ** beta
        )
        exponent_end = ((start_age + duration) / eta) ** beta
        return math.exp(-max(0.0, exponent_end - exponent_start))
    if lam <= 0:
        return 1.0
    return math.exp(-lam * duration)


def _stage_visit_survival(
    samples: list[ReliabilitySample],
    lam: float,
    planned_duration: float | None,
    step: float,
    *,
    distribution: str = "exponential",
    beta: float | None = None,
    eta: float | None = None,
    start_age: float = 0.0,
) -> float:
    probabilities = [
        float(sample.step_failure_probability)
        for sample in samples
        if sample.step_failure_probability is not None
    ]
    if probabilities:
        survival = 1.0
        for probability in probabilities:
            survival *= max(0.0, 1.0 - probability)
        return survival
    if distribution == "exponential":
        cumulative_values = [
            float(sample.cumulative_exposure)
            for sample in samples
            if sample.cumulative_exposure is not None
        ]
        if cumulative_values:
            return math.exp(-lam * sum(cumulative_values))
    duration = planned_duration
    if duration is None or duration <= 0:
        duration = sum(float(sample.exposure_time) for sample in samples)
    return _stage_duration_survival(
        lam,
        duration,
        step,
        distribution=distribution,
        beta=beta,
        eta=eta,
        start_age=start_age,
    )


def _stage_cumulative_visit_survival(
    samples: list[ReliabilitySample],
    lam: float,
    *,
    distribution: str = "exponential",
    beta: float | None = None,
    eta: float | None = None,
) -> float:
    """Survival for the user-defined cumulative-exposure sampler.

    Every step stores ``P_fail(t_k) = 1 - exp(-lambda * t_k)`` for the
    exponential model, where ``t_k`` is the shared cumulative exposure. The
    probability of surviving the visit is the product of the per-step survival
    probabilities.
    """

    survival = 1.0
    for sample in samples:
        probability = sample.step_failure_probability
        if probability is None:
            cumulative = sample.cumulative_exposure
            if cumulative is None:
                continue
            if distribution == "weibull":
                if beta is None or eta is None or beta <= 0 or eta <= 0:
                    continue
                probability = 1.0 - math.exp(
                    -((float(cumulative) / eta) ** beta)
                )
            else:
                if lam <= 0:
                    continue
                probability = 1.0 - math.exp(-lam * float(cumulative))
        survival *= max(0.0, 1.0 - float(probability))
    return survival


def _repair_activity(
    entities: Iterable[EntitySimulationResult],
) -> tuple[set[str], int, list[EntitySimulationResult]]:
    active_entities: set[str] = set()
    overlap_entities: list[EntitySimulationResult] = []
    completed_count = 0
    for entity in entities:
        active = False
        overlapped = False
        for event in entity.history:
            if event.event_type == "repair_started":
                if active:
                    overlapped = True
                active = True
            elif event.event_type == "repair_completed":
                completed_count += 1
                active = False
        if active:
            active_entities.add(entity.entity_id)
        if overlapped:
            overlap_entities.append(entity)
    return active_entities, completed_count, overlap_entities


def _target_result(
    metric: str,
    configured: bool,
    actual: float | None,
    target: float | None,
    *,
    unevaluable_reason: str | None = None,
) -> TargetResult:
    if not configured or target is None:
        return TargetResult(
            metric=metric,
            configured=False,
            actual=actual,
            target=None,
            met=None,
            gap=None,
            status="not_configured",
            reason="用户未设置该目标",
        )
    if unevaluable_reason is not None or actual is None:
        return TargetResult(
            metric=metric,
            configured=True,
            actual=None,
            target=target,
            met=None,
            gap=None,
            status="unevaluable",
            reason=unevaluable_reason or "评价数据不完整，无法判断目标。",
        )
    met = actual >= target
    return TargetResult(
        metric=metric,
        configured=True,
        actual=actual,
        target=target,
        met=met,
        gap=actual - target,
        status="achieved" if met else "not_achieved",
        reason=None if met else "实际值低于目标值。",
    )


def _overall_target_status(targets: list[TargetResult]) -> TargetStatus:
    configured = [target for target in targets if target.configured]
    if not configured:
        return "not_configured"
    if any(target.status == "not_achieved" for target in configured):
        return "not_achieved"
    if any(target.status == "unevaluable" for target in configured):
        return "unevaluable"
    if all(target.status == "achieved" for target in configured):
        return "achieved"
    return "not_configured"


def evaluate_simulation(
    process: ProcessDocument,
    reliability: ReliabilityDocument,
    result: SimulationResult,
    targets: EvaluationTargets | None = None,
    evaluation_config: EvaluationConfig | None = None,
) -> EvaluationResult:
    config = evaluation_config or EvaluationConfig()
    target_config = targets or EvaluationTargets()
    warnings: list[EvaluationWarning] = []
    process_node_map = {node.id: node for node in _iter_nodes(process.nodes)}
    process_node_scope = {
        node.id: list(path)
        for node, path in _iter_nodes_with_scope(process.nodes)
    }

    def warn(
        code: str,
        scope: str,
        message: str,
        *,
        node_id: str | None = None,
        entity_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        warnings.append(
            EvaluationWarning(
                code=code,
                scope=scope,
                message=message,
                node_id=node_id,
                entity_id=entity_id,
                details=details or {},
            )
        )

    if (
        result.process_id != process.process_id
        or result.process_version != process.version
        or result.process_hash != process.content_hash
    ):
        warn(
            "process_binding_mismatch",
            "experiment",
            "SimulationResult 与给定 Process IR 的绑定不一致。",
            details={
                "result_process_id": result.process_id,
                "result_process_version": result.process_version,
                "result_process_hash": result.process_hash,
            },
        )
    if (
        result.reliability_id != reliability.reliability_id
        or result.reliability_revision != reliability.revision
    ):
        warn(
            "reliability_binding_mismatch",
            "experiment",
            "SimulationResult 与给定 Reliability IR 的绑定不一致。",
            details={
                "result_reliability_id": result.reliability_id,
                "result_reliability_revision": result.reliability_revision,
            },
        )

    for simulation_warning in result.warnings:
        warn(
            simulation_warning.code,
            "system",
            simulation_warning.message,
            node_id=simulation_warning.node_id,
            details={"source": "simulation"},
        )

    entities = sorted(result.entities, key=lambda item: item.entity_id)
    entity_ids = {entity.entity_id for entity in entities}
    n_total = result.entity_count
    if len(entities) != n_total:
        warn(
            "entity_count_mismatch",
            "system",
            "SimulationResult.entity_count 与实际 entities 数量不一致。",
            details={
                "entity_count": n_total,
                "entities_length": len(entities),
            },
        )

    status_map = {status.id: status for status in process.status_catalog}
    ongoing_scopes = {
        node_id
        for node_id, node in process_node_map.items()
        if node.type == "subprocess"
        and ("值班" in node.name or "duty" in node.id.lower())
    }
    subprocess_ids = {
        node_id
        for node_id, node in process_node_map.items()
        if node.type == "subprocess"
    }
    reconstructed = {
        entity.entity_id: _reconstruct_actual_elapsed(
            entity, ignored_node_ids=subprocess_ids
        )
        for entity in entities
    }
    for entity in entities:
        for anomaly in reconstructed[entity.entity_id].anomalies:
            warn(
                anomaly["code"],
                "entity",
                anomaly["message"],
                entity_id=entity.entity_id,
                node_id=anomaly.get("node_id"),
                details={
                    key: value
                    for key, value in anomaly.items()
                    if key not in {"code", "message", "node_id"}
                },
            )

    classifications = {
        entity.entity_id: _classify_end_state(
            entity, status_map, ongoing_scopes
        )
        for entity in entities
    }
    good_count = sum(1 for value in classifications.values() if value == "good")
    bad_count = sum(1 for value in classifications.values() if value == "bad")
    unknown_count = sum(
        1 for value in classifications.values() if value == "unknown"
    )
    ongoing_count = sum(
        1 for value in classifications.values() if value == "ongoing"
    )
    if unknown_count:
        warn(
            "unknown_end_state",
            "system",
            (
                f"存在 {unknown_count} 台设备未到达流程结束或缺少状态目录映射，"
                "流程结束状态无法判定；该诊断不影响仿真结束可用性。"
            ),
            details={
                "unknown_end_count": unknown_count,
                "entity_ids": [
                    entity_id
                    for entity_id, value in classifications.items()
                    if value == "unknown"
                ],
            },
        )

    status_distribution: dict[str, int] = {}
    for entity in entities:
        key = (
            entity.current_status
            if entity.current_status in status_map
            else "unknown"
        )
        status_distribution[key] = status_distribution.get(key, 0) + 1

    ever_failed_count = sum(1 for entity in entities if entity.ever_failed)
    overall_reliability = 1.0 - ever_failed_count / n_total
    sample_failure_count = sum(
        1 for sample in result.reliability_samples if sample.failure_occurred
    )
    runtime_failure_counter_total = sum(
        entity.failure_count for entity in entities
    )
    failure_consistent = sample_failure_count == runtime_failure_counter_total
    if not failure_consistent:
        warn(
            "failure_counter_mismatch",
            "system",
            "可靠性样本故障数与 Runtime failure_count 总和不一致。",
            details={
                "sample_failure_count": sample_failure_count,
                "runtime_failure_counter_total": runtime_failure_counter_total,
            },
        )

    active_repairs, repair_completed_count, overlap_entities = _repair_activity(
        entities
    )
    for entity in overlap_entities:
        warn(
            "repair_cycle_overlap",
            "entity",
            "同一设备在已有维修活动时再次开始维修，维修周期存在歧义。",
            entity_id=entity.entity_id,
        )
    total_repair_count = sum(entity.repair_count for entity in entities)
    if total_repair_count != repair_completed_count:
        warn(
            "repair_counter_mismatch",
            "system",
            "Runtime repair_count 总和与 repair_completed 事件数不一致。",
            details={
                "total_repair_count": total_repair_count,
                "repair_completed_count": repair_completed_count,
            },
        )

    # Equipment availability uses a fixed storage + duty snapshot when those
    # stages exist. Generic processes retain the historical simulation cutoff.
    stages = [node for node in process_node_map.values() if node.type == "subprocess"]
    storage = [node for node in stages if "贮存" in node.name or "storage" in node.id.lower()]
    duty = [node for node in stages if "值班" in node.name or "duty" in node.id.lower()]
    fixed_period = bool(storage or duty)
    cutoff = result.simulation_end
    basis = "simulation_end_snapshot"
    availability_evaluable = n_total > 0
    if fixed_period:
        basis = "storage_duty_snapshot"
        if (len(storage) != 1 or len(duty) != 1 or storage[0].subflow is None
                or duty[0].subflow is None or storage[0].subflow.total_duration is None
                or duty[0].subflow.total_duration is None):
            cutoff = None
            availability_evaluable = False
            warn("availability_period_missing", "system", "无法唯一确定贮存和值班阶段总时长，装备完好率不可评价。")
        else:
            cutoff = (result.simulation_start + storage[0].subflow.total_duration
                      + duty[0].subflow.total_duration)
            if cutoff > result.simulation_end + 1e-9:
                availability_evaluable = False
                warn("availability_cutoff_outside_simulation", "system", "贮存期与值班期之和超过仿真窗口，装备完好率不可评价。", details={"cutoff": cutoff, "simulation_end": result.simulation_end})

    confirmed_failure_ids = set()
    snapshot_repairs = set()
    if fixed_period and availability_evaluable and cutoff is not None:
        # Exclude events exactly at the boundary, as in runtime [start, end).
        for entity in entities:
            for record in entity.failure_records:
                detected = record.detection_time is not None and record.detection_time < cutoff
                clear_time = record.fault_clear_time
                if clear_time is None and record.repaired:
                    clear_time = record.repair_end_time
                if detected and (clear_time is None or clear_time >= cutoff):
                    confirmed_failure_ids.add(entity.entity_id)
                    if (record.repair_start_time is not None and record.repair_start_time < cutoff
                            and (record.repair_end_time is None or record.repair_end_time >= cutoff)):
                        snapshot_repairs.add(entity.entity_id)
    elif not fixed_period and availability_evaluable:
        confirmed_failure_ids = {entity.entity_id for entity in entities if any(
            record.detected and not record.repaired for record in entity.failure_records)}
        snapshot_repairs = set(active_repairs) & confirmed_failure_ids
    end_failed_ids = confirmed_failure_ids
    end_repairing_ids = snapshot_repairs
    end_unavailable_ids = end_failed_ids | end_repairing_ids
    end_available_count = n_total - len(end_unavailable_ids) if availability_evaluable else None
    end_unavailable_count = len(end_unavailable_ids) if availability_evaluable else None
    end_availability = (
        end_available_count / n_total if availability_evaluable else None
    )

    is_small_sample = n_total < config.small_sample_threshold
    if is_small_sample:
        warn(
            "small_sample",
            "system",
            f"设备数量 {n_total} 小于 {config.small_sample_threshold}，经验指标存在统计不确定性。",
            details={
                "entity_count": n_total,
                "threshold": config.small_sample_threshold,
            },
        )

    horizon = max(0.0, result.simulation_end - result.simulation_start)
    horizon_total = horizon * n_total
    total_available_time = sum(
        entity.available_time for entity in entities
    )
    total_unavailable_time = sum(
        entity.unavailable_time for entity in entities
    )
    readiness = (
        total_available_time / horizon_total
        if horizon_total > 0
        else None
    )
    mean_entity_availability = (
        sum(
            entity.available_time / horizon
            for entity in entities
            if horizon > 0
        )
        / n_total
        if horizon > 0
        else None
    )

    overall = OverallMetrics(
        entity_count=n_total,
        ever_failed_entity_count=ever_failed_count,
        overall_reliability=overall_reliability,
        good_end_count=good_count,
        bad_end_count=bad_count,
        unknown_end_count=unknown_count,
        ongoing_end_count=ongoing_count,
        ongoing_end_fraction=ongoing_count / n_total,
        availability_evaluable=availability_evaluable,
        end_availability=end_availability,
        end_available_count=end_available_count,
        end_unavailable_count=end_unavailable_count,
        end_failed_count=len(end_failed_ids) if availability_evaluable else None,
        end_repairing_count=len(end_repairing_ids) if availability_evaluable else None,
        end_availability_basis=basis,
        end_availability_time=cutoff,
        observed_good_end_fraction=good_count / n_total,
        total_failure_count=sample_failure_count,
        runtime_failure_counter_total=runtime_failure_counter_total,
        failure_counter_consistent=failure_consistent,
        total_repair_count=total_repair_count,
        repair_completed_count=repair_completed_count,
        repair_pending_count=len(active_repairs),
        repair_in_progress_count=len(active_repairs),
        currently_failed_entity_count=sum(
            1 for entity in entities if entity.currently_failed
        ),
        completed_entity_count=sum(1 for entity in entities if entity.completed),
        stopped_entity_count=sum(1 for entity in entities if entity.stopped),
        unfinished_entity_count=sum(
            1
            for entity in entities
            if not entity.completed and not entity.stopped
        ),
        mean_failure_count_per_entity=sample_failure_count / n_total,
        mean_repair_count_per_entity=total_repair_count / n_total,
        status_distribution=status_distribution,
        total_available_time=total_available_time,
        total_unavailable_time=total_unavailable_time,
        readiness=readiness,
        mean_entity_availability=mean_entity_availability,
    )

    samples_by_node: dict[str, list[ReliabilitySample]] = {}
    sample_entity_ids: dict[str, set[str]] = {}
    for sample in result.reliability_samples:
        samples_by_node.setdefault(sample.node_id, []).append(sample)
        sample_entity_ids.setdefault(sample.node_id, set()).add(
            sample.entity_id
        )
        if sample.entity_id not in entity_ids:
            warn(
                "sample_unknown_entity",
                "node",
                "可靠性抽样引用了 SimulationResult 中不存在的设备。",
                node_id=sample.node_id,
                entity_id=sample.entity_id,
            )

    node_metrics: list[NodeMetrics] = []
    entity_node_map: dict[str, list[PerEntityNodeMetrics]] = {
        entity.entity_id: [] for entity in entities
    }
    participating = sorted(
        (
            config_item
            for config_item in reliability.nodes
            if config_item.participates
            and getattr(config_item, "module_type", "activity") != "test"
        ),
        key=lambda item: item.node_id,
    )
    for config_item in participating:
        process_node = process_node_map.get(config_item.node_id)
        if process_node is None:
            warn(
                "reliability_unknown_node",
                "node",
                "Reliability IR 引用了当前 Process IR 中不存在的节点。",
                node_id=config_item.node_id,
            )
            continue
        module_type = getattr(config_item, "module_type", "activity")
        stage_task_id: str | None = None
        evaluation_node_id = config_item.node_id
        planned_duration = process_node.duration
        if module_type == "stage":
            if process_node.type != "subprocess":
                warn(
                    "reliability_invalid_node_type",
                    "node",
                    "阶段故障率只能配置在 subprocess 节点上。",
                    node_id=config_item.node_id,
                )
                continue
            stage_task_id = getattr(config_item, "stage_task_id", None)
            if stage_task_id is None:
                stage_task_id = _first_stage_task_id(process_node)
            if stage_task_id is None:
                warn(
                    "reliability_missing_stage_task",
                    "node",
                    "阶段节点没有可评价的内部活动节点。",
                    node_id=config_item.node_id,
                )
                continue
            stage_task = process_node_map.get(stage_task_id)
            evaluation_node_id = stage_task_id
            planned_duration = (
                stage_task.duration if stage_task is not None else None
            )
        elif process_node.type != "task":
            warn(
                "reliability_invalid_node_type",
                "node",
                "只有 task 节点可以配置活动级可靠性。",
                node_id=config_item.node_id,
            )
            continue

        lam = float(config_item.lambda_per_day or 0.0)
        distribution = _config_distribution(config_item)
        configured_eta = _config_eta(config_item, result.simulation_unit)
        samples = samples_by_node.get(config_item.node_id, [])
        for sample in samples:
            sample_distribution = getattr(
                sample, "distribution", "exponential"
            )
            mismatch = sample_distribution != distribution
            if not mismatch and distribution == "exponential":
                mismatch = not math.isclose(
                    sample.lambda_per_day or 0.0,
                    lam,
                    rel_tol=1e-12,
                    abs_tol=1e-12,
                )
            elif not mismatch:
                mismatch = (
                    sample.beta is None
                    or sample.eta is None
                    or not math.isclose(
                        sample.beta,
                        float(config_item.beta),
                        rel_tol=1e-12,
                        abs_tol=1e-12,
                    )
                    or not math.isclose(
                        sample.eta,
                        configured_eta or 0.0,
                        rel_tol=1e-9,
                        abs_tol=1e-9,
                    )
                )
            if mismatch:
                warn(
                    "reliability_distribution_mismatch",
                    "node",
                    "可靠性抽样分布参数与当前 Reliability IR 不一致。",
                    node_id=config_item.node_id,
                    details={
                        "sample_distribution": sample_distribution,
                        "configured_distribution": distribution,
                        "sample_lambda": sample.lambda_per_day,
                        "configured_lambda": lam,
                        "sample_beta": sample.beta,
                        "sample_eta": sample.eta,
                        "configured_beta": config_item.beta,
                        "configured_eta": configured_eta,
                    },
                )
                break

        exposure_by_entity: dict[str, float] = {}
        sample_count_by_entity: dict[str, int] = {}
        failure_by_entity: dict[str, int] = {}
        samples_by_entity: dict[str, list[ReliabilitySample]] = {}
        for sample in samples:
            exposure_by_entity[sample.entity_id] = (
                exposure_by_entity.get(sample.entity_id, 0.0)
                + sample.exposure_time
            )
            sample_count_by_entity[sample.entity_id] = (
                sample_count_by_entity.get(sample.entity_id, 0) + 1
            )
            failure_by_entity[sample.entity_id] = (
                failure_by_entity.get(sample.entity_id, 0)
                + (1 if sample.failure_occurred else 0)
            )
            samples_by_entity.setdefault(sample.entity_id, []).append(sample)

        total_exposure = sum(exposure_by_entity.values())
        unique_exposed = sum(
            1 for value in exposure_by_entity.values() if value > 0
        )
        visit_count = sum(
            entity.node_visits.get(evaluation_node_id, 0)
            for entity in entities
        )
        failure_count = sum(failure_by_entity.values())
        sample_count = len(samples)
        stage_visit_survival_by_entity: dict[str, list[float]] = {}
        stage_theoretical_unknown_entities: list[str] = []
        if module_type == "stage":
            step = float(result.reliability_step_effective or 0.0)
            if step <= 0:
                step = _infer_step(samples)
            stage_visit_durations_by_entity: dict[
                str, list[tuple[float | None, float, float | None]]
            ] = {}
            for event in result.events:
                if (
                    event.event_type != "stage_sampling"
                    or event.node_id != config_item.node_id
                ):
                    continue
                event_data = event.data or {}
                duration = event_data.get("duration")
                event_step = event_data.get("step")
                exposure_start = event_data.get("exposure_start")
                stage_visit_durations_by_entity.setdefault(
                    event.entity_id, []
                ).append(
                    (
                        float(duration) if _finite(duration) else None,
                        float(event_step) if _finite(event_step) else step,
                        float(exposure_start)
                        if _finite(exposure_start)
                        else None,
                    )
                )
            stage_entity_ids = set(samples_by_entity) | set(
                stage_visit_durations_by_entity
            )
            cumulative_stage_semantics = (
                result.runtime_semantic_version in {
                    "stepwise-cumulative/2.0", "stepwise-cumulative/4.0"
                }
                or (result.runtime_semantic_version == RUNTIME_SEMANTIC_VERSION
                    and _config_distribution(config_item) == "weibull")
            )
            legacy_stage_semantics = (
                result.runtime_semantic_version
                not in {RUNTIME_SEMANTIC_VERSION, "stepwise-conditional/1.0"}
            )
            for entity_id in stage_entity_ids:
                if cumulative_stage_semantics:
                    visits = _group_stage_visits(
                        samples_by_entity.get(entity_id, [])
                    )
                    if visits:
                        stage_visit_survival_by_entity[entity_id] = [
                            _stage_cumulative_visit_survival(
                                visit,
                                lam,
                                distribution=_config_distribution(
                                    config_item
                                ),
                                beta=config_item.beta,
                                eta=_config_eta(
                                    config_item, result.simulation_unit
                                ),
                            )
                            for visit in visits
                        ]
                    else:
                        stage_theoretical_unknown_entities.append(entity_id)
                    continue
                if legacy_stage_semantics:
                    visits = _group_stage_visits(
                        samples_by_entity.get(entity_id, [])
                    )
                    if visits:
                        stage_visit_survival_by_entity[entity_id] = [
                            _stage_visit_survival(
                                visit,
                                lam,
                                planned_duration,
                                step,
                                distribution=_config_distribution(
                                    config_item
                                ),
                                beta=config_item.beta,
                                eta=_config_eta(
                                    config_item, result.simulation_unit
                                ),
                            )
                            for visit in visits
                        ]
                    else:
                        stage_theoretical_unknown_entities.append(entity_id)
                    continue

                event_visits = stage_visit_durations_by_entity.get(entity_id)
                if event_visits:
                    survivals: list[float] = []
                    valid = True
                    for duration, visit_step, visit_start in event_visits:
                        effective_duration = (
                            duration
                            if duration is not None
                            else planned_duration
                        )
                        if (
                            visit_start is None
                            or effective_duration is None
                            or effective_duration <= 0
                        ):
                            valid = False
                            break
                        survivals.append(
                            _stage_duration_survival(
                                lam,
                                effective_duration,
                                visit_step,
                                distribution=_config_distribution(
                                    config_item
                                ),
                                beta=config_item.beta,
                                eta=_config_eta(
                                    config_item, result.simulation_unit
                                ),
                                start_age=visit_start,
                            )
                        )
                    if valid:
                        stage_visit_survival_by_entity[entity_id] = survivals
                    else:
                        stage_theoretical_unknown_entities.append(entity_id)
                    continue

                visits = _group_stage_visits(
                    samples_by_entity.get(entity_id, [])
                )
                if not visits:
                    stage_theoretical_unknown_entities.append(entity_id)
                    continue
                survivals = []
                valid = True
                for visit in visits:
                    first = visit[0]
                    start_age = None
                    if (
                        first.cumulative_exposure is not None
                        and first.exposure_time is not None
                    ):
                        start_age = (
                            float(first.cumulative_exposure)
                            - float(first.exposure_time)
                        )
                    effective_duration = planned_duration
                    if effective_duration is None:
                        effective_duration = sum(
                            float(sample.exposure_time) for sample in visit
                        )
                    if (
                        start_age is None
                        or effective_duration is None
                        or effective_duration <= 0
                    ):
                        valid = False
                        break
                    survivals.append(
                        _stage_duration_survival(
                            lam,
                            effective_duration,
                            step,
                            distribution=_config_distribution(config_item),
                            beta=config_item.beta,
                            eta=_config_eta(
                                config_item, result.simulation_unit
                            ),
                            start_age=start_age,
                        )
                    )
                if valid:
                    stage_visit_survival_by_entity[entity_id] = survivals
                else:
                    stage_theoretical_unknown_entities.append(entity_id)
            if stage_theoretical_unknown_entities:
                warn(
                    "stage_theoretical_start_age_unknown",
                    "node",
                    (
                        "无法从阶段样本或事件恢复共享累计起始年龄，"
                        "该节点的阶段理论可靠度已标记为不可用。"
                    ),
                    node_id=config_item.node_id,
                    details={
                        "entity_ids": stage_theoretical_unknown_entities,
                    },
                )

        actual_incomplete_entities: list[str] = []
        for entity in entities:
            if entity.node_visits.get(evaluation_node_id, 0) <= 0:
                continue
            reconstruction = reconstructed[entity.entity_id]
            if not reconstruction.complete.get(evaluation_node_id, False):
                actual_incomplete_entities.append(entity.entity_id)
        actual_complete = not actual_incomplete_entities
        total_actual = (
            sum(
                reconstructed[entity.entity_id].totals.get(
                    evaluation_node_id, 0.0
                )
                for entity in entities
            )
            if actual_complete
            else None
        )
        if not actual_complete:
            warn(
                "actual_elapsed_incomplete",
                "node",
                "节点实际停留时间无法完整还原，结果中保留 null。",
                node_id=config_item.node_id,
                details={"entity_ids": actual_incomplete_entities},
            )

        theoretical_evaluable = total_exposure > 0
        if not theoretical_evaluable:
            warn(
                "no_valid_exposure",
                "node",
                "该节点没有有效的正可靠性暴露时间，理论指标不可评价。",
                node_id=config_item.node_id,
                details={
                    "sample_count": sample_count,
                    "total_reliability_exposure_time": total_exposure,
                },
            )

        per_entity_metrics: list[PerEntityNodeMetrics] = []
        theoretical_values: list[float] = []
        for entity in entities:
            visits = entity.node_visits.get(evaluation_node_id, 0)
            if visits <= 0 and sample_count_by_entity.get(entity.entity_id, 0) == 0:
                continue
            exposure = exposure_by_entity.get(entity.entity_id, 0.0)
            entity_reconstruction = reconstructed[entity.entity_id]
            actual_complete_entity = entity_reconstruction.complete.get(
                evaluation_node_id, False
            )
            actual_elapsed = (
                entity_reconstruction.totals.get(evaluation_node_id, 0.0)
                if actual_complete_entity
                else None
            )
            if module_type == "stage":
                visit_survivals = stage_visit_survival_by_entity.get(
                    entity.entity_id, []
                )
                theoretical = (
                    math.prod(visit_survivals)
                    if visit_survivals and theoretical_evaluable
                    else None
                )
            else:
                theoretical = (
                    math.exp(-lam * exposure)
                    if theoretical_evaluable
                    else None
                )
            if theoretical is not None and theoretical_evaluable:
                theoretical_values.append(theoretical)
            per_entity = PerEntityNodeMetrics(
                entity_id=entity.entity_id,
                node_id=config_item.node_id,
                planned_duration=planned_duration,
                visit_count=visits,
                sample_count=sample_count_by_entity.get(entity.entity_id, 0),
                failure_count=failure_by_entity.get(entity.entity_id, 0),
                actual_elapsed_time=actual_elapsed,
                actual_elapsed_complete=actual_complete_entity,
                reliability_exposure_time=exposure,
                theoretical_reliability=theoretical,
            )
            per_entity_metrics.append(per_entity)
            entity_node_map[entity.entity_id].append(per_entity)

        mean_reliability = (
            sum(theoretical_values) / len(theoretical_values)
            if theoretical_values
            else None
        )
        if module_type == "stage":
            joint_probability = None
        else:
            joint_probability = (
                math.exp(-lam * total_exposure)
                if theoretical_evaluable
                else None
            )
        if module_type == "stage":
            empirical_frequency = (
                failure_count / visit_count if visit_count > 0 else None
            )
        else:
            empirical_frequency = (
                failure_count / sample_count if sample_count > 0 else None
            )
        node_small_sample = (
            unique_exposed > 0
            and unique_exposed < config.small_sample_threshold
        )
        if node_small_sample:
            warn(
                "small_sample",
                "node",
                (
                    f"该节点唯一暴露设备数 {unique_exposed} 小于 "
                    f"{config.small_sample_threshold}，节点经验故障频率存在统计不确定性。"
                ),
                node_id=config_item.node_id,
                details={
                    "unique_exposed_entity_count": unique_exposed,
                    "sample_count": sample_count,
                    "threshold": config.small_sample_threshold,
                },
            )

        node_metric = NodeMetrics(
            node_id=config_item.node_id,
            node_name=process_node.name,
            scope_path=process_node_scope.get(config_item.node_id, []),
            lambda_per_day=(
                lam if _config_distribution(config_item) == "exponential"
                else None
            ),
            distribution=_config_distribution(config_item),
            beta=config_item.beta,
            eta=_config_eta(config_item, result.simulation_unit),
            eta_unit=(
                lambda_unit_for_simulation_unit(result.simulation_unit)
                if _config_distribution(config_item) == "weibull"
                else None
            ),
            lambda_unit=config_item.lambda_unit,
            module_type=(
                "stage" if module_type == "stage" else "activity"
            ),
            stage_task_id=stage_task_id,
            planned_duration=planned_duration,
            visit_count=visit_count,
            sample_count=sample_count,
            failure_count=failure_count,
            total_actual_elapsed_time=total_actual,
            actual_elapsed_complete=actual_complete,
            total_reliability_exposure_time=total_exposure,
            unique_exposed_entity_count=unique_exposed,
            node_is_small_sample=node_small_sample,
            empirical_failure_frequency=empirical_frequency,
            mean_entity_theoretical_reliability=mean_reliability,
            joint_theoretical_no_failure_probability=joint_probability,
            per_entity_metrics=sorted(
                per_entity_metrics, key=lambda item: item.entity_id
            ),
        )
        node_metrics.append(node_metric)

    test_metrics: list[TestMetrics] = []
    test_configs = sorted(
        (
            config_item
            for config_item in reliability.nodes
            if getattr(config_item, "module_type", "activity") == "test"
        ),
        key=lambda item: item.node_id,
    )
    for config_item in test_configs:
        process_node = process_node_map.get(config_item.node_id)
        if process_node is None:
            warn(
                "reliability_unknown_node",
                "node",
                "测试模块引用了当前 Process IR 中不存在的节点。",
                node_id=config_item.node_id,
            )
            continue
        records = [
            record
            for entity in entities
            for record in entity.test_records
            if record.node_id == config_item.node_id
        ]
        test_count = len(records)
        had_fault_count = sum(1 for record in records if record.had_fault)
        detected_count = sum(1 for record in records if record.detected)
        undetected_count = had_fault_count - detected_count
        test_metrics.append(
            TestMetrics(
                node_id=config_item.node_id,
                node_name=process_node.name,
                scope_path=process_node_scope.get(config_item.node_id, []),
                detection_rate=float(config_item.detection_rate or 0.0),
                test_count=test_count,
                had_fault_count=had_fault_count,
                detected_count=detected_count,
                undetected_count=undetected_count,
                detection_frequency=(
                    detected_count / had_fault_count
                    if had_fault_count > 0
                    else None
                ),
                test_time=(
                    config_item.test_time
                    if config_item.test_time is not None
                    else process_node.duration
                ),
            )
        )

    entity_metrics = [
        EntityMetrics(
            entity_id=entity.entity_id,
            final_node_id=entity.final_node_id,
            final_status=entity.current_status,
            end_state_classification=classifications[entity.entity_id],
            end_available=(entity.entity_id not in end_unavailable_ids) if availability_evaluable else None,
            end_unavailable_reason=(
                "repairing"
                if entity.entity_id in end_repairing_ids
                else "failed"
                if entity.entity_id in end_failed_ids
                else None
            ),
            failure_count=entity.failure_count,
            repair_count=entity.repair_count,
            ever_failed=entity.ever_failed,
            currently_failed=entity.currently_failed,
            repair_in_progress=entity.entity_id in active_repairs,
            completed=entity.completed,
            stopped=entity.stopped,
            stopped_reason=entity.stopped_reason,
            available_time=entity.available_time,
            unavailable_time=entity.unavailable_time,
            node_metrics=sorted(
                entity_node_map[entity.entity_id],
                key=lambda item: item.node_id,
            ),
        )
        for entity in entities
    ]

    target_results = [
        _target_result(
            "overall_reliability",
            target_config.overall_reliability_min is not None,
            overall_reliability,
            target_config.overall_reliability_min,
        ),
        _target_result(
            "end_availability",
            target_config.end_availability_min is not None,
            overall.end_availability,
            target_config.end_availability_min,
            unevaluable_reason=(
                None
                if overall.end_availability is not None
                else "装备完好率指定截止时刻不可评价。"
            ),
        ),
        _target_result(
            "readiness",
            target_config.readiness_min is not None,
            overall.readiness,
            target_config.readiness_min,
            unevaluable_reason=(
                None
                if overall.readiness is not None
                else "仿真时间窗口无效，时间可用度不可评价。"
            ),
        ),
    ]

    return EvaluationResult(
        metric_semantics_version=METRIC_SEMANTICS_VERSION,
        process_binding=ProcessBinding(
            process_id=process.process_id,
            version=process.version,
            content_hash=process.content_hash,
            name=process.name,
        ),
        reliability_binding=ReliabilityBinding(
            reliability_id=reliability.reliability_id,
            revision=reliability.revision,
            hash=compute_reliability_hash(reliability),
            process_version=reliability.process_version,
            process_hash=reliability.process_hash,
        ),
        sample_size=n_total,
        small_sample_threshold=config.small_sample_threshold,
        is_small_sample=is_small_sample,
        overall=overall,
        nodes=node_metrics,
        tests=test_metrics,
        entities=entity_metrics,
        targets=target_results,
        target_status=_overall_target_status(target_results),
        warnings=warnings,
        limitations=list(_LIMITATIONS),
    )


__all__ = ["compute_reliability_hash", "evaluate_simulation"]
