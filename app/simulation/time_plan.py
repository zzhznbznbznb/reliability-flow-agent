"""Automatic simulation-window estimation for optimization tasks.

The estimator follows the same timing semantics as the runtime:

* ordinary tasks contribute their configured duration;
* test modules consume zero time;
* decisions, start and end nodes do not consume time;
* a real stage subprocess is atomic when it has ``subflow.total_duration``;
* other subprocesses are estimated recursively by their own scope.

Loops are not rejected.  Every strongly-connected component is analysed as a
loop region.  A region is estimated once, using the maximum simple cycle (or a
conservative upper bound when the region is too complex for exact structural
analysis).  This is only a planning rule: the runtime keeps its original
unbounded loop execution plus hard cutoff/guard limits.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.domain.process_ir import ProcessDocument, ProcessEdge, ProcessNode
from app.domain.reliability_ir import ReliabilityDocument, ReliabilityNodeConfig
from app.domain.time_semantics import (
    NodeTimeSemantics,
    build_node_time_semantics,
)
from app.simulation.config import DEFAULT_LIMITS
from app.simulation.time_cycles import (
    CycleEnumerationLimit,
    condensation_topological_order,
    simple_cycles_from,
    strongly_connected_components,
)

# Kept in the serialized time-plan shape for compatibility with existing
# manifests. New optimization windows use the exact process-block duration.
SAFETY_FACTOR = 1.0
MAX_EXACT_CYCLE_NODES = 20
MAX_CYCLE_ENUMERATIONS = 50_000


class TimePlanError(Exception):
    """Raised when the automatic simulation window cannot be determined."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        node_id: str | None = None,
        node_name: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.node_id = node_id
        self.node_name = node_name

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "node_id": self.node_id,
            "node_name": self.node_name,
        }


@dataclass(frozen=True)
class TimeContribution:
    node_id: str
    node_name: str
    node_type: str
    duration: float
    source: str
    scope_path: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "node_name": self.node_name,
            "node_type": self.node_type,
            "duration": self.duration,
            "source": self.source,
            "scope_path": list(self.scope_path),
        }


@dataclass(frozen=True)
class CycleRegion:
    scope_path: list[str]
    node_ids: list[str]
    node_durations: list[dict[str, Any]]
    entry_node_ids: list[str]
    exit_edges: list[dict[str, Any]]
    duration: float
    method: str
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "scope_path": list(self.scope_path),
            "node_ids": list(self.node_ids),
            "node_durations": [dict(item) for item in self.node_durations],
            "entry_node_ids": list(self.entry_node_ids),
            "exit_edges": [dict(item) for item in self.exit_edges],
            "duration": self.duration,
            "method": self.method,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class TimePlan:
    total_duration: float
    simulation_start: float
    simulation_end: float
    base_duration: float
    safety_factor: float = SAFETY_FACTOR
    unit: str = "day"
    status: str = "ok"
    contributions: list[TimeContribution] = field(default_factory=list)
    cycle_regions: list[CycleRegion] = field(default_factory=list)
    longest_path_node_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def estimated_duration(self) -> float:
        """Final estimated window, kept separate for new callers."""

        return self.total_duration

    @property
    def approximate(self) -> bool:
        return self.status == "approximate"

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "base_duration": self.base_duration,
            "safety_factor": self.safety_factor,
            "estimated_duration": self.estimated_duration,
            "total_duration": self.total_duration,
            "unit": self.unit,
            "simulation_start": self.simulation_start,
            "simulation_end": self.simulation_end,
            "contributions": [
                item.as_dict() for item in self.contributions
            ],
            "cycle_regions": [
                item.as_dict() for item in self.cycle_regions
            ],
            "longest_path_node_ids": list(self.longest_path_node_ids),
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class _Route:
    cost: float
    node_ids: tuple[str, ...]
    contributions: tuple[TimeContribution, ...]


@dataclass(frozen=True)
class _CycleTraversal:
    cost: float
    node_ids: tuple[str, ...]
    method: str
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class _ScopeEstimate:
    base_duration: float
    contributions: list[TimeContribution]
    cycle_regions: list[CycleRegion]
    longest_path_node_ids: list[str]
    warnings: list[str]
    approximate: bool


def _module_type(config: Any) -> str:
    return getattr(config, "module_type", "activity")


def _is_open_ended_duty_node(node: ProcessNode) -> bool:
    return "值班" in node.name or "duty" in node.id.lower()


def _deduplicate_warnings(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return result


def _task_duration(
    node: ProcessNode,
    test_configs: dict[str, ReliabilityNodeConfig],
    time_semantics: NodeTimeSemantics,
) -> tuple[float, str]:
    task_kind = time_semantics.kind_for(node.id)
    test_config = test_configs.get(node.id)
    if task_kind == "test" or test_config is not None:
        return 0.0, "test.default_zero"
    if node.duration is None:
        if task_kind == "ordinary_task":
            return 0.0, "ordinary_task.default_zero"
        raise TimePlanError(
            "time_plan_missing_duration",
            f"任务节点「{node.name}」缺少持续时间，无法计算仿真总时长。",
            node_id=node.id,
            node_name=node.name,
        )
    return float(node.duration), "task.duration"


def _offer_route(
    routes: dict[str, _Route], target: str, route: _Route
) -> None:
    current = routes.get(target)
    if current is None or route.cost > current.cost + 1e-12:
        routes[target] = route


def _route_over_cycle(
    prefix: _Route,
    traversal: _CycleTraversal,
    contribution_map: dict[str, list[TimeContribution]],
) -> _Route:
    contributions: list[TimeContribution] = list(prefix.contributions)
    for node_id in traversal.node_ids:
        contributions.extend(contribution_map.get(node_id, []))
    return _Route(
        cost=prefix.cost + traversal.cost,
        node_ids=prefix.node_ids + traversal.node_ids,
        contributions=tuple(contributions),
    )


def _plan_cycle_component(
    *,
    component: list[str],
    entries: list[str],
    exit_edges: list[ProcessEdge],
    adjacency: dict[str, list[str]],
    weights: dict[str, float],
    node_by_id: dict[str, ProcessNode],
    scope_path: list[str],
) -> tuple[CycleRegion, dict[tuple[str, str | None], _CycleTraversal], list[str]]:
    component_set = set(component)
    upper_bound = sum(max(0.0, weights.get(node, 0.0)) for node in component)
    warnings: list[str] = []
    traversals: dict[tuple[str, str | None], _CycleTraversal] = {}
    fallback_global = False
    cycles_by_entry: dict[str, list[tuple[tuple[str, ...], float]]] = {}

    if len(component) > MAX_EXACT_CYCLE_NODES:
        fallback_global = True
        warnings.append(
            "循环区域节点数量较多，采用保守上界估算："
            + ", ".join(sorted(component))
        )
    else:
        try:
            for entry in entries:
                paths = simple_cycles_from(
                    entry,
                    component_set,
                    adjacency,
                    expansion_limit=MAX_CYCLE_ENUMERATIONS,
                )
                cycles_by_entry[entry] = [
                    (
                        path,
                        sum(max(0.0, weights.get(node, 0.0)) for node in path),
                    )
                    for path in paths
                ]
        except CycleEnumerationLimit:
            fallback_global = True
            warnings.append(
                "循环区域结构复杂，简单环枚举达到上限，采用保守上界估算："
                + ", ".join(sorted(component))
            )

    exit_sources = sorted({edge.source for edge in exit_edges})
    exit_keys: list[str | None] = list(exit_sources) if exit_sources else [None]

    for entry in entries:
        if fallback_global:
            for exit_source in exit_keys:
                traversals[(entry, exit_source)] = _CycleTraversal(
                    cost=upper_bound,
                    node_ids=tuple(component),
                    method="upper_bound",
                )
            continue

        cycles = cycles_by_entry.get(entry, [])
        if not cycles:
            warnings.append(
                f"循环入口 {entry} 未找到可枚举的简单环，采用保守上界估算。"
            )
            for exit_source in exit_keys:
                traversals[(entry, exit_source)] = _CycleTraversal(
                    cost=upper_bound,
                    node_ids=tuple(component),
                    method="upper_bound",
                )
            continue

        for exit_source in exit_keys:
            candidates = (
                cycles
                if exit_source is None
                else [
                    item
                    for item in cycles
                    if exit_source in item[0]
                ]
            )
            if candidates:
                path, cost = max(candidates, key=lambda item: item[1])
                traversals[(entry, exit_source)] = _CycleTraversal(
                    cost=cost,
                    node_ids=path,
                    method="simple_cycle",
                )
            else:
                message = (
                    f"循环入口 {entry} 到出口来源 {exit_source} 没有可枚举的"
                    "简单环，采用保守上界估算。"
                )
                warnings.append(message)
                traversals[(entry, exit_source)] = _CycleTraversal(
                    cost=upper_bound,
                    node_ids=tuple(component),
                    method="upper_bound",
                    warnings=(message,),
                )

    methods = {item.method for item in traversals.values()}
    if methods == {"simple_cycle"}:
        method = "simple_cycle"
    elif methods == {"upper_bound"}:
        method = "upper_bound"
    else:
        method = "mixed"

    duration = max(
        (item.cost for item in traversals.values()), default=upper_bound
    )
    if duration <= 0:
        warnings.append(
            "循环区域 "
            + ", ".join(sorted(component))
            + " 的单次通过时长为 0；估算按 0 计入，"
            "但运行时仍受访问次数和仿真截止时间保护。"
        )
    node_durations = [
        {
            "node_id": node_id,
            "node_name": node_by_id[node_id].name,
            "node_type": node_by_id[node_id].type,
            "duration": max(0.0, weights.get(node_id, 0.0)),
        }
        for node_id in component
    ]
    region = CycleRegion(
        scope_path=list(scope_path),
        node_ids=list(component),
        node_durations=node_durations,
        entry_node_ids=list(entries),
        exit_edges=[
            {
                "edge_id": edge.id,
                "source": edge.source,
                "target": edge.target,
                "kind": edge.kind,
                "subflow_exit": edge.subflow_exit,
            }
            for edge in exit_edges
        ],
        duration=duration,
        method=method,
        warnings=list(warnings),
    )
    return region, traversals, warnings


def _estimate_scope(
    *,
    nodes: list[ProcessNode],
    edges: list[ProcessEdge],
    start_node_id: str,
    end_node_ids: list[str],
    stage_node_ids: set[str],
    test_configs: dict[str, ReliabilityNodeConfig],
    time_semantics: NodeTimeSemantics,
    scope_path: list[str],
    allow_open_ended: bool,
) -> _ScopeEstimate:
    local_nodes = {node.id: node for node in nodes}
    if start_node_id not in local_nodes:
        raise TimePlanError(
            "time_plan_missing_start",
            f"时间规划无法找到作用域开始节点: {start_node_id}",
            node_id=start_node_id,
        )

    weights: dict[str, float] = {}
    contributions_by_node: dict[str, list[TimeContribution]] = {}
    warnings: list[str] = []
    cycle_regions: list[CycleRegion] = []
    approximate = False

    for node in nodes:
        if node.type == "task":
            duration, source = _task_duration(
                node, test_configs, time_semantics
            )
            weights[node.id] = duration
            contributions_by_node[node.id] = [
                TimeContribution(
                    node_id=node.id,
                    node_name=node.name,
                    node_type=node.type,
                    duration=duration,
                    source=source,
                    scope_path=list(scope_path),
                )
            ]
            continue

        if node.type == "subprocess":
            subflow = node.subflow
            if subflow is None:
                raise TimePlanError(
                    "time_plan_missing_subflow",
                    f"子流程「{node.name}」缺少 subflow，无法计算仿真总时长。",
                    node_id=node.id,
                    node_name=node.name,
                )
            if (
                node.id in stage_node_ids
                or time_semantics.is_stage_subprocess(node.id)
            ):
                total_duration = subflow.total_duration
                if total_duration is not None:
                    weights[node.id] = float(total_duration)
                    contributions_by_node[node.id] = [
                        TimeContribution(
                            node_id=node.id,
                            node_name=node.name,
                            node_type=node.type,
                            duration=float(total_duration),
                            source="subflow.total_duration",
                            scope_path=list(scope_path),
                        )
                    ]
                    continue

                child = _estimate_scope(
                    nodes=subflow.nodes,
                    edges=subflow.edges,
                    start_node_id=subflow.start_node_id,
                    end_node_ids=subflow.end_node_ids,
                    stage_node_ids=stage_node_ids,
                    test_configs=test_configs,
                    time_semantics=time_semantics,
                    scope_path=[*scope_path, node.id],
                    allow_open_ended=_is_open_ended_duty_node(node),
                )
                weights[node.id] = child.base_duration
                contributions_by_node[node.id] = list(child.contributions)
                warnings.extend(child.warnings)
                cycle_regions.extend(child.cycle_regions)
                approximate = approximate or child.approximate
                if _is_open_ended_duty_node(node):
                    warnings.append(
                        f"阶段「{node.name}」未配置 subflow.total_duration，"
                        "开放值班阶段没有确定的正常完成时间；当前按单次循环"
                        "近似估算，结果仅供自动优化时间窗口使用。"
                    )
                else:
                    warnings.append(
                        f"阶段「{node.name}」未配置 subflow.total_duration，"
                        "当前按其内部正常流程单次通过近似估算。"
                    )
                approximate = True
                continue

            child = _estimate_scope(
                nodes=subflow.nodes,
                edges=subflow.edges,
                start_node_id=subflow.start_node_id,
                end_node_ids=subflow.end_node_ids,
                stage_node_ids=stage_node_ids,
                test_configs=test_configs,
                time_semantics=time_semantics,
                scope_path=[*scope_path, node.id],
                allow_open_ended=False,
            )
            weights[node.id] = child.base_duration
            contributions_by_node[node.id] = list(child.contributions)
            warnings.extend(child.warnings)
            cycle_regions.extend(child.cycle_regions)
            approximate = approximate or child.approximate
            continue

        weights[node.id] = 0.0
        contributions_by_node[node.id] = []

    local_ids = [node.id for node in nodes]
    local_id_set = set(local_ids)
    outgoing_edges: dict[str, list[ProcessEdge]] = {
        node_id: [] for node_id in local_ids
    }
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in local_ids}
    for edge in edges:
        if edge.source not in local_id_set or edge.target not in local_id_set:
            continue
        outgoing_edges[edge.source].append(edge)
        if edge.target not in adjacency[edge.source]:
            adjacency[edge.source].append(edge.target)

    components = strongly_connected_components(local_ids, adjacency)
    component_order = condensation_topological_order(components, adjacency)
    component_of = {
        node_id: index
        for index, component in enumerate(components)
        for node_id in component
    }
    self_loop_nodes = {
        edge.source for edge in edges if edge.source == edge.target
    }

    incoming_routes: dict[str, _Route] = {}
    if start_node_id in local_id_set:
        incoming_routes[start_node_id] = _Route(0.0, (), ())

    end_id_set = set(end_node_ids)
    end_routes: dict[str, _Route] = {}
    open_candidates: list[_Route] = []

    for component_index in component_order:
        component = components[component_index]
        component_set = set(component)
        is_cycle = len(component) > 1 or component[0] in self_loop_nodes

        if not is_cycle:
            node_id = component[0]
            route = incoming_routes.get(node_id)
            if route is None:
                continue
            completed = _Route(
                cost=route.cost + weights.get(node_id, 0.0),
                node_ids=route.node_ids + (node_id,),
                contributions=route.contributions
                + tuple(contributions_by_node.get(node_id, [])),
            )
            for edge in outgoing_edges.get(node_id, []):
                _offer_route(incoming_routes, edge.target, completed)
            if node_id in end_id_set:
                _offer_route(end_routes, node_id, completed)
            continue

        entries = [
            node_id
            for node_id in component
            if node_id == start_node_id
            or any(
                edge.source not in component_set
                for edge in edges
                if edge.target == node_id
            )
        ]
        if not entries:
            continue
        exit_edges = [
            edge
            for edge in edges
            if edge.source in component_set
            and edge.target in local_id_set
            and edge.target not in component_set
        ]

        region, traversals, region_warnings = _plan_cycle_component(
            component=component,
            entries=entries,
            exit_edges=exit_edges,
            adjacency=adjacency,
            weights=weights,
            node_by_id=local_nodes,
            scope_path=scope_path,
        )
        cycle_regions.append(region)
        warnings.extend(region_warnings)
        if any(
            item.method != "simple_cycle"
            for item in traversals.values()
        ):
            approximate = True

        for entry in entries:
            prefix = incoming_routes.get(entry)
            if prefix is None:
                continue
            if exit_edges:
                for edge in exit_edges:
                    traversal = traversals.get((entry, edge.source))
                    if traversal is None:
                        continue
                    completed = _route_over_cycle(
                        prefix, traversal, contributions_by_node
                    )
                    _offer_route(incoming_routes, edge.target, completed)
            else:
                traversal = traversals.get((entry, None))
                if traversal is not None:
                    open_candidates.append(
                        _route_over_cycle(
                            prefix, traversal, contributions_by_node
                        )
                    )

    final_routes = [
        end_routes[node_id]
        for node_id in end_node_ids
        if node_id in end_routes
    ]
    if final_routes:
        best = max(final_routes, key=lambda item: item.cost)
    elif open_candidates:
        best = max(open_candidates, key=lambda item: item.cost)
        warnings.append(
            "当前作用域没有可达的结束节点，按循环区域单次通过进行近似估算。"
        )
        approximate = True
    else:
        raise TimePlanError(
            "time_plan_unreachable_end",
            f"无法从开始节点 {start_node_id} 到达任何结束节点。",
            node_id=start_node_id,
        )

    return _ScopeEstimate(
        base_duration=best.cost,
        contributions=list(best.contributions),
        cycle_regions=cycle_regions,
        longest_path_node_ids=list(best.node_ids),
        warnings=_deduplicate_warnings(warnings),
        approximate=approximate,
    )


def build_time_plan(
    process: ProcessDocument,
    reliability: ReliabilityDocument | None,
    *,
    simulation_start: float = 0.0,
    simulation_unit: str = "day",
) -> TimePlan:
    """Build a single frozen simulation window for an optimization task."""

    stage_node_ids: set[str] = set()
    test_configs: dict[str, ReliabilityNodeConfig] = {}
    if reliability is not None:
        for config in reliability.nodes:
            module_type = _module_type(config)
            if module_type == "stage":
                stage_node_ids.add(config.node_id)
            elif module_type == "test":
                test_configs[config.node_id] = config

    time_semantics = build_node_time_semantics(process, reliability)
    scope = _estimate_scope(
        nodes=process.nodes,
        edges=process.edges,
        start_node_id=process.start_node_id,
        end_node_ids=process.end_node_ids,
        stage_node_ids=stage_node_ids,
        test_configs=test_configs,
        time_semantics=time_semantics,
        scope_path=[],
        allow_open_ended=False,
    )

    if scope.base_duration <= 0:
        raise TimePlanError(
            "zero_duration_time_plan",
            "正常流程结构估算出的基础时间为 0，无法自动生成仿真总时长。",
        )

    # The formal simulation uses the configured process-block duration as its
    # authoritative window. Optimization must use the same window so that its
    # end-of-period readiness metric is evaluated at the same instant.
    estimated_duration = float(scope.base_duration)
    if estimated_duration <= 0:
        raise TimePlanError(
            "zero_duration_time_plan",
            "正常流程结构估算出的仿真总时长为 0，无法自动生成仿真窗口。",
        )

    start = float(simulation_start)
    end = start + estimated_duration
    if end > DEFAULT_LIMITS.max_simulation_days:
        raise TimePlanError(
            "time_plan_exceeds_simulation_limit",
            (
                f"自动估算的仿真结束时间 {end:g} 超过引擎支持的时长上限 "
                f"{DEFAULT_LIMITS.max_simulation_days:g}。"
            ),
        )

    return TimePlan(
        total_duration=estimated_duration,
        simulation_start=start,
        simulation_end=end,
        base_duration=scope.base_duration,
        safety_factor=SAFETY_FACTOR,
        unit=simulation_unit,
        status="approximate" if scope.approximate else "ok",
        contributions=scope.contributions,
        cycle_regions=scope.cycle_regions,
        longest_path_node_ids=scope.longest_path_node_ids,
        warnings=scope.warnings,
    )


__all__ = [
    "SAFETY_FACTOR",
    "CycleRegion",
    "TimeContribution",
    "TimePlan",
    "TimePlanError",
    "build_time_plan",
]
