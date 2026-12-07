from __future__ import annotations

import pytest

from app.domain.process_ir import ProcessSpec
from app.simulation.time_plan import TimePlanError, build_time_plan
from tests.helpers import (
    branching_process_dict,
    document_from_spec,
    loop_process_dict,
    reliability_document_from_process,
)
from tests.test_stage_total_duration import _stage_process


def _process(
    *,
    nodes: list[dict],
    edges: list[dict],
    schema_version: str = "process-ir/1.0",
    start_node_id: str = "start",
    end_node_ids: list[str] | None = None,
):
    spec = ProcessSpec.model_validate(
        {
            "schema_version": schema_version,
            "name": "时间估算测试",
            "description": "",
            "status_catalog": [],
            "start_node_id": start_node_id,
            "end_node_ids": end_node_ids or ["end"],
            "nodes": nodes,
            "edges": edges,
            "guards": {"max_node_visits": 10000},
        }
    )
    return document_from_spec(spec)


def _stage_documents(
    *,
    total_duration: float | None,
    block_id: str = "sub_storage",
    block_name: str = "阶段子流程",
    task_id: str = "storage",
    task_name: str = "阶段任务",
    test_id: str = "stage_test",
    repair_id: str = "stage_repair",
    decision_id: str = "stage_dec",
    end_id: str = "stage_end",
    task_duration: float | None = 10,
    test_duration: float | None = 0,
    repair_duration: float = 1,
):
    spec = ProcessSpec.model_validate(
        _stage_process(
            block_id=block_id,
            block_name=block_name,
            task_id=task_id,
            task_name=task_name,
            test_id=test_id,
            repair_id=repair_id,
            decision_id=decision_id,
            end_id=end_id,
            total_duration=total_duration,
            task_duration=task_duration,
            test_duration=test_duration,
            repair_duration=repair_duration,
        )
    )
    process = document_from_spec(spec)
    reliability = reliability_document_from_process(
        process,
        [
            {
                "node_id": block_id,
                "module_type": "stage",
                "participates": True,
                "lambda": 0.01,
                "lambda_unit": "per_day",
                "stage_task_id": task_id,
            },
            {
                "node_id": task_id,
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            },
            {
                "node_id": test_id,
                "module_type": "test",
                "participates": False,
                "detection_rate": 0.8,
                "lambda_unit": "per_day",
            },
            {
                "node_id": repair_id,
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            },
        ],
    )
    return process, reliability


def _repair_loop_process(
    *,
    prefix_tasks: list[dict] | None = None,
    repair_durations: list[float] | None = None,
):
    prefix_tasks = prefix_tasks or []
    repair_durations = repair_durations or [3.0]
    nodes: list[dict] = [
        {"id": "start", "type": "start", "name": "开始"},
        *prefix_tasks,
        {"id": "inspect", "type": "task", "name": "检测", "duration": 0},
        {"id": "decision", "type": "decision", "name": "是否故障"},
        *[
            {
                "id": f"repair_{index}",
                "type": "task",
                "name": f"维修{index}",
                "duration": duration,
            }
            for index, duration in enumerate(repair_durations)
        ],
        {"id": "end", "type": "end", "name": "结束"},
    ]
    edges: list[dict] = [
        {
            "id": "e_start_inspect",
            "from": "start",
            "to": "inspect",
            "kind": "normal",
        }
        if not prefix_tasks
        else {
            "id": f"e_start_{prefix_tasks[0]['id']}",
            "from": "start",
            "to": prefix_tasks[0]["id"],
            "kind": "normal",
        },
        {
            "id": "e_inspect_decision",
            "from": "inspect",
            "to": "decision",
            "kind": "normal",
        },
        {
            "id": "e_decision_end",
            "from": "decision",
            "to": "end",
            "kind": "default",
        },
    ]
    if prefix_tasks:
        for index, task in enumerate(prefix_tasks):
            target = (
                prefix_tasks[index + 1]["id"]
                if index + 1 < len(prefix_tasks)
                else "inspect"
            )
            edges.append(
                {
                    "id": f"e_{task['id']}_{target}",
                    "from": task["id"],
                    "to": target,
                    "kind": "normal",
                }
            )
    for index, _duration in enumerate(repair_durations):
        edges.append(
            {
                "id": f"e_decision_repair_{index}",
                "from": "decision",
                "to": f"repair_{index}",
                "kind": "conditional",
                "condition": {
                    "op": "eq",
                    "field": "attributes.fault",
                    "value": index,
                },
            }
        )
        edges.append(
            {
                "id": f"e_repair_{index}_inspect",
                "from": f"repair_{index}",
                "to": "inspect",
                "kind": "normal",
            }
        )
    if len(repair_durations) > 1:
        # Replace the plain default with a branch-specific exit.  The exact
        # conditions are irrelevant to the structural estimator.
        pass
    return _process(nodes=nodes, edges=edges)


def test_stage_total_duration_is_atomic() -> None:
    process, reliability = _stage_documents(total_duration=30)
    plan = build_time_plan(process, reliability)
    assert plan.base_duration == 30
    assert plan.total_duration == 36
    assert plan.simulation_end == 36
    assert plan.status == "ok"
    assert [(item.node_id, item.duration) for item in plan.contributions] == [
        ("sub_storage", 30.0)
    ]


def test_stage_without_total_duration_is_estimated_with_warning() -> None:
    process, reliability = _stage_documents(total_duration=None)
    plan = build_time_plan(process, reliability)
    assert plan.base_duration == 11
    assert plan.total_duration == 14
    assert plan.status == "approximate"
    assert any("total_duration" in item for item in plan.warnings)


def test_branching_process_uses_longest_path() -> None:
    process = document_from_spec(
        ProcessSpec.model_validate(branching_process_dict())
    )
    plan = build_time_plan(process, None)
    # start -> prepare(1) -> route -> slow_task(5) -> end
    assert plan.base_duration == 6
    assert plan.total_duration == 8
    assert plan.longest_path_node_ids == [
        "start",
        "prepare",
        "route",
        "slow_task",
        "end",
    ]


def test_detection_repair_cycle_is_estimated() -> None:
    process = _repair_loop_process(repair_durations=[3.0])
    plan = build_time_plan(process, None)
    assert plan.base_duration == 3
    assert plan.total_duration == 4
    assert len(plan.cycle_regions) == 1
    assert plan.cycle_regions[0].duration == 3
    assert plan.cycle_regions[0].method == "simple_cycle"


def test_transport_fault_repair_cycle_is_estimated() -> None:
    process = _repair_loop_process(
        prefix_tasks=[
            {"id": "transport", "type": "task", "name": "运输", "duration": 2}
        ],
        repair_durations=[3.0],
    )
    plan = build_time_plan(process, None)
    assert plan.base_duration == 5
    assert plan.total_duration == 6


def test_load_ship_detection_repair_cycle_is_estimated() -> None:
    process = _repair_loop_process(
        prefix_tasks=[
            {"id": "transport", "type": "task", "name": "运输", "duration": 2},
            {"id": "load", "type": "task", "name": "装舰", "duration": 1},
        ],
        repair_durations=[3.0],
    )
    plan = build_time_plan(process, None)
    assert plan.base_duration == 6
    assert plan.total_duration == 8


def test_storage_subflow_internal_cycle_is_estimated() -> None:
    process, reliability = _stage_documents(
        total_duration=None, block_name="贮存子流程"
    )
    plan = build_time_plan(process, reliability)
    assert plan.base_duration == 11
    assert plan.status == "approximate"
    assert plan.cycle_regions[0].scope_path == ["sub_storage"]


def test_open_ended_duty_without_total_duration_is_approximate() -> None:
    process, reliability = _stage_documents(
        total_duration=None,
        block_id="sub_duty",
        block_name="值班子流程",
        task_id="duty",
        task_name="值班",
        test_id="duty_test",
        repair_id="duty_repair",
        decision_id="duty_dec",
        end_id="duty_end",
        task_duration=5,
        repair_duration=2,
    )
    plan = build_time_plan(process, reliability)
    assert plan.base_duration == 7
    assert plan.status == "approximate"
    assert any("开放值班" in item for item in plan.warnings)


def test_stage_is_not_double_counted() -> None:
    process, reliability = _stage_documents(total_duration=30)
    plan = build_time_plan(process, reliability)
    contribution_ids = {item.node_id for item in plan.contributions}
    assert "sub_storage" in contribution_ids
    assert "storage" not in contribution_ids
    assert "stage_test" not in contribution_ids
    assert plan.base_duration == 30


def test_mutually_exclusive_repair_branches_use_maximum() -> None:
    process = _repair_loop_process(repair_durations=[1.0, 4.0])
    plan = build_time_plan(process, None)
    assert plan.base_duration == 4
    assert plan.cycle_regions[0].duration == 4
    assert plan.cycle_regions[0].method == "simple_cycle"


def test_multiple_sequential_cycle_regions_are_estimated_separately() -> None:
    process = _process(
        nodes=[
            {"id": "start", "type": "start", "name": "开始"},
            {"id": "prepare", "type": "task", "name": "准备", "duration": 1},
            {"id": "dec1", "type": "decision", "name": "判断1"},
            {"id": "repair1", "type": "task", "name": "维修1", "duration": 2},
            {"id": "middle", "type": "task", "name": "中间", "duration": 1},
            {"id": "dec2", "type": "decision", "name": "判断2"},
            {"id": "repair2", "type": "task", "name": "维修2", "duration": 3},
            {"id": "end", "type": "end", "name": "结束"},
        ],
        edges=[
            {"id": "e_start_prepare", "from": "start", "to": "prepare", "kind": "normal"},
            {"id": "e_prepare_dec1", "from": "prepare", "to": "dec1", "kind": "normal"},
            {"id": "e_dec1_repair1", "from": "dec1", "to": "repair1", "kind": "conditional", "condition": {"op": "eq", "field": "attributes.x", "value": 1}},
            {"id": "e_dec1_middle", "from": "dec1", "to": "middle", "kind": "default"},
            {"id": "e_repair1_dec1", "from": "repair1", "to": "dec1", "kind": "normal"},
            {"id": "e_middle_dec2", "from": "middle", "to": "dec2", "kind": "normal"},
            {"id": "e_dec2_repair2", "from": "dec2", "to": "repair2", "kind": "conditional", "condition": {"op": "eq", "field": "attributes.y", "value": 1}},
            {"id": "e_dec2_end", "from": "dec2", "to": "end", "kind": "default"},
            {"id": "e_repair2_dec2", "from": "repair2", "to": "dec2", "kind": "normal"},
        ],
    )
    plan = build_time_plan(process, None)
    assert plan.base_duration == 7
    assert plan.total_duration == 9
    assert len(plan.cycle_regions) == 2


def test_nested_without_stage_is_recursive_without_double_counting() -> None:
    process = _process(
        schema_version="process-ir/1.1",
        nodes=[
            {"id": "start", "type": "start", "name": "开始"},
            {
                "id": "sub",
                "type": "subprocess",
                "name": "普通嵌套块",
                "subflow": {
                    "start_node_id": "s_start",
                    "end_node_ids": ["s_end"],
                    "nodes": [
                        {"id": "s_start", "type": "start", "name": "开始"},
                        {"id": "inner", "type": "task", "name": "内部任务", "duration": 3},
                        {"id": "s_end", "type": "end", "name": "结束"},
                    ],
                    "edges": [
                        {"id": "e_s_start_inner", "from": "s_start", "to": "inner", "kind": "normal"},
                        {"id": "e_inner_s_end", "from": "inner", "to": "s_end", "kind": "normal"},
                    ],
                },
            },
            {"id": "after", "type": "task", "name": "后续", "duration": 2},
            {"id": "end", "type": "end", "name": "结束"},
        ],
        edges=[
            {"id": "e_start_sub", "from": "start", "to": "sub", "kind": "normal"},
            {"id": "e_sub_after", "from": "sub", "to": "after", "kind": "normal", "subflow_exit": "s_end"},
            {"id": "e_after_end", "from": "after", "to": "end", "kind": "normal"},
        ],
    )
    plan = build_time_plan(process, None)
    assert plan.base_duration == 5
    assert plan.total_duration == 6
    assert [(item.node_id, item.scope_path) for item in plan.contributions] == [
        ("inner", ["sub"]),
        ("after", []),
    ]


def test_simulation_unit_is_preserved_without_conversion() -> None:
    process = _repair_loop_process(repair_durations=[3.0])
    plan = build_time_plan(process, None, simulation_unit="hour")
    assert plan.unit == "hour"
    assert plan.base_duration == 3
    assert plan.total_duration == 4


def test_test_time_has_priority_over_task_duration() -> None:
    process = _process(
        nodes=[
            {"id": "start", "type": "start", "name": "开始"},
            {"id": "check", "type": "task", "name": "检测", "duration": 5},
            {"id": "end", "type": "end", "name": "结束"},
        ],
        edges=[
            {"id": "e_start_check", "from": "start", "to": "check", "kind": "normal"},
            {"id": "e_check_end", "from": "check", "to": "end", "kind": "normal"},
        ],
    )
    reliability = reliability_document_from_process(
        process,
        [
            {
                "node_id": "check",
                "module_type": "test",
                "participates": False,
                "detection_rate": 0.8,
                "test_time": 2,
                "lambda_unit": "per_day",
            }
        ],
    )
    plan = build_time_plan(process, reliability)
    assert plan.base_duration == 2
    assert plan.contributions[0].source == "test.test_time"


def test_zero_duration_cycle_is_warned_and_zero_base_is_rejected() -> None:
    process = _process(
        nodes=[
            {"id": "start", "type": "start", "name": "开始"},
            {"id": "work", "type": "task", "name": "工作", "duration": 5},
            {"id": "dec", "type": "decision", "name": "判断"},
            {"id": "loop", "type": "task", "name": "零时长返工", "duration": 0},
            {"id": "end", "type": "end", "name": "结束"},
        ],
        edges=[
            {"id": "e_start_work", "from": "start", "to": "work", "kind": "normal"},
            {"id": "e_work_dec", "from": "work", "to": "dec", "kind": "normal"},
            {"id": "e_dec_loop", "from": "dec", "to": "loop", "kind": "conditional", "condition": {"op": "eq", "field": "attributes.x", "value": 1}},
            {"id": "e_dec_end", "from": "dec", "to": "end", "kind": "default"},
            {"id": "e_loop_dec", "from": "loop", "to": "dec", "kind": "normal"},
        ],
    )
    plan = build_time_plan(process, None)
    assert plan.base_duration == 5
    assert any("单次通过时长为 0" in item for item in plan.warnings)

    zero_process = _process(
        nodes=[
            {"id": "start", "type": "start", "name": "开始"},
            {"id": "work", "type": "task", "name": "零时长工作", "duration": 0},
            {"id": "end", "type": "end", "name": "结束"},
        ],
        edges=[
            {"id": "e_start_work", "from": "start", "to": "work", "kind": "normal"},
            {"id": "e_work_end", "from": "work", "to": "end", "kind": "normal"},
        ],
    )
    with pytest.raises(TimePlanError) as error:
        build_time_plan(zero_process, None)
    assert error.value.code == "zero_duration_time_plan"


def test_unsupported_cycle_is_no_longer_rejected() -> None:
    process = document_from_spec(
        ProcessSpec.model_validate(loop_process_dict())
    )
    plan = build_time_plan(process, None)
    assert plan.base_duration == 0.9
    assert plan.total_duration == 2
    assert plan.cycle_regions[0].duration == 0.4
