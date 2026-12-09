"""Shared node time semantics for Process IR simulation.

The project distinguishes four kinds of task nodes when deciding whether a
duration is required:

* ``test``: a test/detection node. It consumes no simulation time.
* ``repair``: a repair node, at the top level or inside a nested subprocess.
  It must carry a duration.
* ``stage_activity``: an ordinary activity inside a storage/duty stage
  subprocess. It must carry a duration.
* ``ordinary_task``: every other task. A missing duration means zero duration.

The classification is shared by readiness checks, domain validation, the
runtime engine and the automatic time estimator so that every layer applies the
same rule. Reliability IR ``module_type`` is authoritative; process structure
and the established storage/duty business names are used as fallbacks when the
Reliability IR has not been configured yet.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal

from app.domain.process_ir import ProcessDocument, ProcessNode
from app.domain.reliability_ir import ReliabilityDocument, ReliabilityNodeConfig

TaskTimeKind = Literal[
    "test",
    "repair",
    "stage_activity",
    "ordinary_task",
]

STAGE_NAME_TERMS = ("贮存", "值班")
STAGE_ID_TERMS = ("storage", "duty")
DURATION_REQUIRED_KINDS = frozenset({"repair", "stage_activity"})


def module_type(config: ReliabilityNodeConfig | None) -> str:
    """Return the Reliability IR module type, defaulting to activity."""

    return getattr(config, "module_type", "activity")


def is_test_name(name: str) -> bool:
    """Match the established test-node naming heuristic."""

    text = re.sub(r"[（(][^）)]*[）)]", "", name or "").strip()
    text = text.replace("测试场", "").replace("检测场", "")
    return any(term in text for term in ("测试", "检测", "检验", "检查", "试验", "巡检", "自检", "复检", "点检"))


def is_stage_subprocess_name(node: ProcessNode) -> bool:
    """Fallback stage detection based on the equipment-support names."""

    name = node.name or ""
    node_id = (node.id or "").lower()
    return any(term in name for term in STAGE_NAME_TERMS) or any(
        term in node_id for term in STAGE_ID_TERMS
    )


def is_test_node(
    node: ProcessNode,
    config: ReliabilityNodeConfig | None = None,
) -> bool:
    if node.type != "task":
        return False
    return module_type(config) == "test" or is_test_name(node.name)


def is_repair_node(node: ProcessNode) -> bool:
    if node.type != "task":
        return False
    return "repair" in (node.id or "").lower() or "维修" in (node.name or "")


def is_stage_subprocess(
    node: ProcessNode,
    config: ReliabilityNodeConfig | None = None,
) -> bool:
    if node.type != "subprocess":
        return False
    return module_type(config) == "stage" or is_stage_subprocess_name(node)


def classify_task_kind(
    node: ProcessNode,
    config: ReliabilityNodeConfig | None,
    *,
    inside_stage: bool,
) -> TaskTimeKind:
    """Classify one task with explicit precedence."""

    if is_test_node(node, config):
        return "test"
    if is_repair_node(node):
        return "repair"
    if inside_stage:
        return "stage_activity"
    return "ordinary_task"


@dataclass(frozen=True)
class NodeTimeSemantics:
    """Per-process task time classification."""

    kinds: dict[str, TaskTimeKind]
    stage_subprocess_ids: frozenset[str]
    stage_ancestor_by_task: dict[str, str | None]

    def kind_for(self, node_id: str) -> TaskTimeKind | None:
        return self.kinds.get(node_id)

    def is_test(self, node_id: str) -> bool:
        return self.kinds.get(node_id) == "test"

    def is_repair(self, node_id: str) -> bool:
        return self.kinds.get(node_id) == "repair"

    def is_stage_activity(self, node_id: str) -> bool:
        return self.kinds.get(node_id) == "stage_activity"

    def is_ordinary_task(self, node_id: str) -> bool:
        return self.kinds.get(node_id) == "ordinary_task"

    def is_stage_subprocess(self, node_id: str) -> bool:
        return node_id in self.stage_subprocess_ids

    def stage_ancestor(self, node_id: str) -> str | None:
        return self.stage_ancestor_by_task.get(node_id)

    def requires_duration(self, node_id: str) -> bool:
        return self.kinds.get(node_id) in DURATION_REQUIRED_KINDS

    def task_duration_required(self, node_id: str) -> bool:
        return self.requires_duration(node_id)


def _build_config_map(
    reliability: ReliabilityDocument | None,
) -> dict[str, ReliabilityNodeConfig]:
    if reliability is None:
        return {}
    return {config.node_id: config for config in reliability.nodes}


def build_node_time_semantics(
    process: ProcessDocument,
    reliability: ReliabilityDocument | None,
) -> NodeTimeSemantics:
    """Build the shared task time classification for one process version."""

    configs = _build_config_map(reliability)
    kinds: dict[str, TaskTimeKind] = {}
    stage_ids: set[str] = set()
    stage_ancestors: dict[str, str | None] = {}

    def visit(nodes: list[ProcessNode], stage_ancestor: str | None) -> None:
        for node in nodes:
            if node.type == "subprocess":
                config = configs.get(node.id)
                is_stage = is_stage_subprocess(node, config)
                if is_stage:
                    stage_ids.add(node.id)
                next_ancestor = node.id if is_stage else stage_ancestor
                if node.subflow is not None:
                    visit(node.subflow.nodes, next_ancestor)
                continue
            if node.type != "task":
                continue
            kind = classify_task_kind(
                node,
                configs.get(node.id),
                inside_stage=stage_ancestor is not None,
            )
            kinds[node.id] = kind
            stage_ancestors[node.id] = stage_ancestor

    visit(process.nodes, None)
    return NodeTimeSemantics(
        kinds=kinds,
        stage_subprocess_ids=frozenset(stage_ids),
        stage_ancestor_by_task=stage_ancestors,
    )


__all__ = [
    "DURATION_REQUIRED_KINDS",
    "NodeTimeSemantics",
    "TaskTimeKind",
    "build_node_time_semantics",
    "classify_task_kind",
    "is_repair_node",
    "is_stage_subprocess",
    "is_stage_subprocess_name",
    "is_test_name",
    "is_test_node",
    "module_type",
]
