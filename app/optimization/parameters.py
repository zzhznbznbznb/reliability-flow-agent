"""Parameter discovery, validation, and candidate document construction."""

from __future__ import annotations

from typing import Any

from app.domain.process_ir import ProcessDocument, ProcessNode, ProcessSpec
from app.domain.reliability_ir import ReliabilityDocument
from app.domain.reliability_validation import validate_reliability
from app.domain.validation import validate_process
from app.domain.versioning import compute_content_hash
from app.optimization.models import (
    OptimizationParameterDefinition,
    OptimizationParameterSnapshot,
    OptimizationParameterValue,
)
from app.simulation.readiness import check_simulation_readiness


class OptimizationParameterError(Exception):
    def __init__(self, code: str, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "field": self.field}


def _module_type(config: Any) -> str:
    return getattr(config, "module_type", "activity")


def _is_repair_node(node: ProcessNode) -> bool:
    return "repair" in node.id.lower() or "维修" in node.name


def _iter_nodes(
    nodes: list[ProcessNode], path: tuple[str, ...] = ()
):
    for node in nodes:
        yield node, path
        if node.subflow is not None:
            yield from _iter_nodes(
                node.subflow.nodes, path + (node.id,)
            )


def _find_node(process: ProcessDocument, node_id: str) -> ProcessNode | None:
    for node, _ in _iter_nodes(process.nodes):
        if node.id == node_id:
            return node
    return None


def build_parameter_catalog(
    process: ProcessDocument,
    reliability: ReliabilityDocument,
    simulation_unit: str,
) -> list[OptimizationParameterDefinition]:
    """Return every currently eligible parameter, without auto-selecting any."""

    node_map = {node.id: node for node, _ in _iter_nodes(process.nodes)}
    configs = {config.node_id: config for config in reliability.nodes}
    result: list[OptimizationParameterDefinition] = []

    for config in reliability.nodes:
        node = node_map.get(config.node_id)
        if node is None:
            continue
        module_type = _module_type(config)
        distribution = getattr(config, "distribution", "exponential")
        if module_type == "stage" and node.type == "subprocess":
            if distribution == "weibull":
                # Weibull stages expose their own shape/scale parameters. They
                # must never produce a lambda parameter, and each stage node
                # keeps its own independent beta/eta entries.
                beta = config.beta
                result.append(
                    OptimizationParameterDefinition(
                        parameter_id=f"stage_weibull_beta:{node.id}",
                        parameter_type="stage_weibull_beta",
                        node_id=node.id,
                        node_name=node.name,
                        source="reliability_ir",
                        current_value=beta,
                        unit=None,
                        optimizable=(
                            beta is not None and beta > 0
                        ),
                        reason=(
                            None
                            if (beta is not None and beta > 0)
                            else "Weibull 形状参数 β 必须大于 0"
                        ),
                        order_index=len(result),
                    )
                )
                eta = config.eta
                result.append(
                    OptimizationParameterDefinition(
                        parameter_id=f"stage_weibull_eta:{node.id}",
                        parameter_type="stage_weibull_eta",
                        node_id=node.id,
                        node_name=node.name,
                        source="reliability_ir",
                        current_value=eta,
                        unit=config.eta_unit,
                        optimizable=(
                            eta is not None and eta > 0
                        ),
                        reason=(
                            None
                            if (eta is not None and eta > 0)
                            else "Weibull 尺度参数 η 必须大于 0"
                        ),
                        order_index=len(result),
                    )
                )
            else:
                result.append(
                    OptimizationParameterDefinition(
                        parameter_id=f"stage_lambda:{node.id}",
                        parameter_type="stage_lambda",
                        node_id=node.id,
                        node_name=node.name,
                        source="reliability_ir",
                        current_value=config.lambda_per_day,
                        unit=config.lambda_unit,
                        optimizable=(
                            config.lambda_per_day is not None
                            and config.lambda_per_day > 0
                        ),
                        reason=(
                            None
                            if (
                                config.lambda_per_day is not None
                                and config.lambda_per_day > 0
                            )
                            else "阶段节点故障率 λ 必须大于 0"
                        ),
                        order_index=len(result),
                    )
                )
        elif module_type == "test" and node.type == "task":
            result.append(
                OptimizationParameterDefinition(
                    parameter_id=f"detection_rate:{node.id}",
                    parameter_type="detection_rate",
                    node_id=node.id,
                    node_name=node.name,
                    source="reliability_ir",
                    current_value=config.detection_rate,
                    unit=None,
                    optimizable=config.detection_rate is not None,
                    reason=(
                        None
                        if config.detection_rate is not None
                        else "检测节点尚未配置检测率 Ft"
                    ),
                    order_index=len(result),
                )
            )

    for node, _ in _iter_nodes(process.nodes):
        if node.type != "task" or not _is_repair_node(node):
            continue
        if node.duration is None:
            continue
        result.append(
            OptimizationParameterDefinition(
                parameter_id=f"repair_duration:{node.id}",
                parameter_type="repair_duration",
                node_id=node.id,
                node_name=node.name,
                source="process_ir",
                current_value=float(node.duration),
                unit=simulation_unit,
                optimizable=float(node.duration) >= 0,
                reason=None,
                order_index=len(result),
            )
        )

    return result


def resolve_selected_parameters(
    values: list[OptimizationParameterValue],
    catalog: list[OptimizationParameterDefinition],
    *,
    simulation_unit: str,
) -> list[OptimizationParameterSnapshot]:
    by_id = {item.parameter_id: item for item in catalog}
    result: list[OptimizationParameterSnapshot] = []
    for item in values:
        definition = by_id.get(item.parameter_id)
        if definition is None:
            raise OptimizationParameterError(
                "unknown_optimization_parameter",
                f"优化参数不存在或节点已变化: {item.parameter_id}",
                field=item.parameter_id,
            )
        if not definition.optimizable:
            raise OptimizationParameterError(
                "parameter_not_optimizable",
                definition.reason or f"参数不可优化: {item.parameter_id}",
                field=item.parameter_id,
            )
        value = float(item.initial_value)
        if definition.parameter_type == "stage_lambda":
            if value <= 0:
                raise OptimizationParameterError(
                    "invalid_lambda",
                    "λ 必须严格大于 0",
                    field=item.parameter_id,
                )
            if definition.unit and definition.unit != _lambda_unit_for_unit(
                simulation_unit
            ):
                raise OptimizationParameterError(
                    "lambda_unit_mismatch",
                    (
                        f"节点「{definition.node_name}」的 λ 单位与仿真单位"
                        "不一致，请先修正 Reliability IR。"
                    ),
                    field=item.parameter_id,
                )
        elif definition.parameter_type == "stage_weibull_beta":
            if value <= 0:
                raise OptimizationParameterError(
                    "invalid_weibull_beta",
                    "Weibull 形状参数 β 必须严格大于 0",
                    field=item.parameter_id,
                )
        elif definition.parameter_type == "stage_weibull_eta":
            if value <= 0:
                raise OptimizationParameterError(
                    "invalid_weibull_eta",
                    "Weibull 尺度参数 η 必须严格大于 0",
                    field=item.parameter_id,
                )
        elif definition.parameter_type == "detection_rate":
            if value < 0 or value > 1:
                raise OptimizationParameterError(
                    "invalid_detection_rate",
                    "Ft 必须在 0 到 1 之间",
                    field=item.parameter_id,
                )
        elif definition.parameter_type == "repair_duration":
            if value < 0:
                raise OptimizationParameterError(
                    "invalid_repair_duration",
                    "维修时长必须大于或等于 0",
                    field=item.parameter_id,
                )
        result.append(
            OptimizationParameterSnapshot(
                parameter_id=definition.parameter_id,
                node_id=definition.node_id,
                node_name=definition.node_name,
                parameter_type=definition.parameter_type,
                value=value,
                unit=definition.unit,
            )
        )
    if not result:
        raise OptimizationParameterError(
            "missing_optimization_parameter",
            "至少选择一个参与优化的参数",
        )
    return result


def _lambda_unit_for_unit(simulation_unit: str) -> str:
    return {
        "hour": "per_hour",
        "day": "per_day",
        "month": "per_month",
        "year": "per_year",
    }.get(simulation_unit, "per_day")


def _process_spec(process: ProcessDocument) -> ProcessSpec:
    payload = process.model_dump(mode="python", by_alias=True)
    for key in ("process_id", "version", "content_hash", "created_at"):
        payload.pop(key, None)
    return ProcessSpec.model_validate(payload)


def apply_parameters(
    process: ProcessDocument,
    reliability: ReliabilityDocument,
    values: list[OptimizationParameterSnapshot],
) -> tuple[ProcessDocument, ReliabilityDocument, bool]:
    """Return candidate documents and whether Process IR changed."""

    candidate_process = process.model_copy(deep=True)
    candidate_reliability = reliability.model_copy(deep=True)
    process_changed = False

    config_by_node = {
        config.node_id: config for config in candidate_reliability.nodes
    }
    for item in values:
        if item.parameter_type == "stage_lambda":
            config = config_by_node.get(item.node_id)
            if config is None:
                raise OptimizationParameterError(
                    "parameter_node_missing",
                    f"Reliability IR 缺少节点 {item.node_id}",
                    field=item.parameter_id,
                )
            config.lambda_per_day = float(item.value)
        elif item.parameter_type == "stage_weibull_beta":
            config = config_by_node.get(item.node_id)
            if config is None:
                raise OptimizationParameterError(
                    "parameter_node_missing",
                    f"Reliability IR 缺少节点 {item.node_id}",
                    field=item.parameter_id,
                )
            config.beta = float(item.value)
        elif item.parameter_type == "stage_weibull_eta":
            config = config_by_node.get(item.node_id)
            if config is None:
                raise OptimizationParameterError(
                    "parameter_node_missing",
                    f"Reliability IR 缺少节点 {item.node_id}",
                    field=item.parameter_id,
                )
            config.eta = float(item.value)
        elif item.parameter_type == "detection_rate":
            config = config_by_node.get(item.node_id)
            if config is None:
                raise OptimizationParameterError(
                    "parameter_node_missing",
                    f"Reliability IR 缺少节点 {item.node_id}",
                    field=item.parameter_id,
                )
            config.detection_rate = float(item.value)
        elif item.parameter_type == "repair_duration":
            node = _find_node(candidate_process, item.node_id)
            if node is None:
                raise OptimizationParameterError(
                    "parameter_node_missing",
                    f"Process IR 缺少维修节点 {item.node_id}",
                    field=item.parameter_id,
                )
            node.duration = float(item.value)
            process_changed = True
        else:
            raise OptimizationParameterError(
                "unsupported_parameter_type",
                f"不支持的参数类型: {item.parameter_type}",
                field=item.parameter_id,
            )

    if process_changed:
        spec = _process_spec(candidate_process)
        new_hash = compute_content_hash(spec)
        candidate_process = candidate_process.model_copy(
            update={"content_hash": new_hash}, deep=True
        )
        candidate_reliability.process_hash = new_hash
        candidate_reliability.process_version = candidate_process.version
    return candidate_process, candidate_reliability, process_changed


def validate_candidate(
    process: ProcessDocument,
    reliability: ReliabilityDocument,
    *,
    simulation_unit: str,
) -> None:
    process_result = validate_process(
        _process_spec(process), reliability=reliability
    )
    if not process_result.valid:
        raise OptimizationParameterError(
            "invalid_candidate_process",
            "候选参数导致 Process IR 校验失败: "
            + "；".join(issue.message for issue in process_result.errors),
        )
    reliability_result = validate_reliability(process, reliability)
    if not reliability_result.valid:
        raise OptimizationParameterError(
            "invalid_candidate_reliability",
            "候选参数导致 Reliability IR 校验失败: "
            + "；".join(
                issue.message for issue in reliability_result.errors
            ),
        )
    readiness = check_simulation_readiness(
        process, reliability, simulation_unit
    )
    if readiness:
        raise OptimizationParameterError(
            "candidate_not_ready",
            "候选参数未通过仿真前检查: "
            + "；".join(issue.message for issue in readiness),
        )


def snapshot_from_values(
    catalog: list[OptimizationParameterDefinition],
    values: dict[str, float],
) -> list[OptimizationParameterSnapshot]:
    snapshots: list[OptimizationParameterSnapshot] = []
    for definition in catalog:
        if definition.parameter_id not in values:
            continue
        snapshots.append(
            OptimizationParameterSnapshot(
                parameter_id=definition.parameter_id,
                node_id=definition.node_id,
                node_name=definition.node_name,
                parameter_type=definition.parameter_type,
                value=float(values[definition.parameter_id]),
                unit=definition.unit,
            )
        )
    return snapshots


__all__ = [
    "OptimizationParameterError",
    "apply_parameters",
    "build_parameter_catalog",
    "resolve_selected_parameters",
    "snapshot_from_values",
    "validate_candidate",
]
