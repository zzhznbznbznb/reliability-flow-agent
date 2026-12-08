from __future__ import annotations

import pytest

from app.domain.process_ir import ProcessSpec
from app.simulation.config import SimulationConfig
from app.simulation.engine import (
    SimulationRuntime,
    _EntityRuntime,
    run_simulation,
)
from tests.helpers import document_from_spec, reliability_document_from_process


def _stage_block(
    block_id: str,
    name: str,
    prefix: str,
    *,
    task_duration: float = 3.0,
    total_duration: float = 30.0,
) -> tuple[dict, str, str, str]:
    start = f"{prefix}_start"
    task = f"{prefix}_task"
    test = f"{prefix}_test"
    decision = f"{prefix}_decision"
    repair = f"{prefix}_repair"
    end = f"{prefix}_end"
    block = {
        "id": block_id,
        "type": "subprocess",
        "name": name,
        "subflow": {
            "start_node_id": start,
            "end_node_ids": [end],
            "total_duration": total_duration,
            "nodes": [
                {"id": start, "type": "start", "name": "开始"},
                {
                    "id": task,
                    "type": "task",
                    "name": f"{name}任务",
                    "duration": task_duration,
                },
                {
                    "id": test,
                    "type": "task",
                    "name": f"{name}检测",
                    "duration": 0,
                },
                {"id": decision, "type": "decision", "name": "是否故障"},
                {
                    "id": repair,
                    "type": "task",
                    "name": f"{name}维修",
                    "duration": 1,
                    "on_complete": [
                        {
                            "op": "set_state",
                            "name": "currently_failed",
                            "value": False,
                        }
                    ],
                },
                {"id": end, "type": "end", "name": "结束"},
            ],
            "edges": [
                {
                    "id": f"{prefix}_start_task",
                    "from": start,
                    "to": task,
                    "kind": "normal",
                },
                {
                    "id": f"{prefix}_task_test",
                    "from": task,
                    "to": test,
                    "kind": "normal",
                },
                {
                    "id": f"{prefix}_test_decision",
                    "from": test,
                    "to": decision,
                    "kind": "normal",
                },
                {
                    "id": f"{prefix}_fault_repair",
                    "from": decision,
                    "to": repair,
                    "kind": "conditional",
                    "condition": {
                        "op": "eq",
                        "field": "test_detected",
                        "value": True,
                    },
                },
                {
                    "id": f"{prefix}_pass_end",
                    "from": decision,
                    "to": end,
                    "kind": "conditional",
                    "condition": {
                        "op": "eq",
                        "field": "test_detected",
                        "value": False,
                    },
                },
                {
                    "id": f"{prefix}_continue_task",
                    "from": decision,
                    "to": task,
                    "kind": "default",
                },
                {
                    "id": f"{prefix}_repair_task",
                    "from": repair,
                    "to": task,
                    "kind": "normal",
                },
            ],
        },
    }
    return block, task, test, repair


def _two_stage_documents(
    name_a: str, name_b: str
) -> tuple:
    block_a, task_a, test_a, repair_a = _stage_block(
        "stage_a", name_a, "a"
    )
    block_b, task_b, test_b, repair_b = _stage_block(
        "stage_b", name_b, "b"
    )
    spec = ProcessSpec.model_validate(
        {
            "schema_version": "process-ir/1.1",
            "name": "阶段暴露边界测试",
            "description": "",
            "status_catalog": [],
            "start_node_id": "start",
            "end_node_ids": ["end"],
            "nodes": [
                {"id": "start", "type": "start", "name": "开始"},
                block_a,
                block_b,
                {"id": "end", "type": "end", "name": "结束"},
            ],
            "edges": [
                {
                    "id": "e_start_a",
                    "from": "start",
                    "to": "stage_a",
                    "kind": "normal",
                },
                {
                    "id": "e_a_b",
                    "from": "stage_a",
                    "to": "stage_b",
                    "kind": "normal",
                    "subflow_exit": "a_end",
                },
                {
                    "id": "e_b_end",
                    "from": "stage_b",
                    "to": "end",
                    "kind": "normal",
                    "subflow_exit": "b_end",
                },
            ],
            "guards": {"max_node_visits": 10000},
        }
    )
    process = document_from_spec(spec)
    nodes = []
    for block_id, task, test, repair in (
        ("stage_a", task_a, test_a, repair_a),
        ("stage_b", task_b, test_b, repair_b),
    ):
        nodes.append(
            {
                "node_id": block_id,
                "module_type": "stage",
                "participates": True,
                "lambda": 1e-12,
                "lambda_unit": "per_day",
                "stage_task_id": task,
            }
        )
        nodes.append(
            {
                "node_id": task,
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            }
        )
        nodes.append(
            {
                "node_id": test,
                "module_type": "test",
                "participates": False,
                "detection_rate": 0.0,
                "lambda_unit": "per_day",
            }
        )
        nodes.append(
            {
                "node_id": repair,
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            }
        )
    reliability = reliability_document_from_process(process, nodes)
    return process, reliability


def _samples(result, host_node_id: str):
    return [
        sample
        for sample in result.reliability_samples
        if sample.host_node_id == host_node_id
    ]


def test_independent_stages_do_not_inherit_shared_exposure() -> None:
    process, reliability = _two_stage_documents("任务阶段甲", "任务阶段乙")
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=1,
            simulation_end=200.0,
            random_seed=5,
            simulation_unit="day",
        ),
    )
    first = _samples(result, "stage_a")
    second = _samples(result, "stage_b")
    assert first and second
    # stage_a accumulates within itself...
    assert first[-1].cumulative_exposure == pytest.approx(30.0)
    # ...but stage_b starts its own cumulative clock instead of continuing
    # from stage_a's age.
    assert second[0].cumulative_exposure == pytest.approx(1.0)
    second_sampling = [
        event
        for event in result.entities[0].history
        if event.event_type == "stage_sampling"
        and event.data.get("stage_task_id") == "b_task"
    ]
    assert second_sampling
    assert second_sampling[0].data["exposure_start"] == pytest.approx(0.0)


def test_storage_and_duty_still_share_cumulative_exposure() -> None:
    process, reliability = _two_stage_documents("贮存阶段", "值班阶段")
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=1,
            simulation_end=200.0,
            random_seed=5,
            simulation_unit="day",
        ),
    )
    storage = _samples(result, "stage_a")
    duty = _samples(result, "stage_b")
    assert storage and duty
    assert duty[0].cumulative_exposure == pytest.approx(
        storage[-1].cumulative_exposure + duty[0].exposure_time
    )


def test_entities_keep_independent_cumulative_exposure() -> None:
    process, reliability = _two_stage_documents("贮存阶段", "值班阶段")
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=3,
            simulation_end=200.0,
            random_seed=11,
            simulation_unit="day",
        ),
    )
    first_by_entity: dict[str, float] = {}
    for sample in _samples(result, "stage_a"):
        first_by_entity.setdefault(
            sample.entity_id, sample.cumulative_exposure
        )
    assert len(first_by_entity) == 3
    # Each entity starts its own shared storage/duty clock at the first step.
    assert all(
        value == pytest.approx(1.0) for value in first_by_entity.values()
    )


def test_repair_resets_only_the_matching_exposure_scope() -> None:
    independent_process, independent_reliability = _two_stage_documents(
        "任务阶段甲", "任务阶段乙"
    )
    runtime = SimulationRuntime(
        independent_process,
        SimulationConfig(
            entity_count=1, simulation_end=100.0, simulation_unit="day"
        ),
        independent_reliability,
    )
    entity = _EntityRuntime(entity_id="e1", current_node_id="stage_a")
    entity.stage_isolated_exposure["stage_a"] = 7.0
    entity.stage_isolated_exposure["stage_b"] = 9.0
    entity.stage_shared_exposure = 12.0

    runtime._reset_shared_failure_exposure(
        entity,
        runtime.node_by_id["a_repair"],
        5.0,
        source="test",
    )
    assert entity.stage_isolated_exposure["stage_a"] == pytest.approx(0.0)
    assert entity.stage_isolated_exposure["stage_b"] == pytest.approx(9.0)
    assert entity.stage_shared_exposure == pytest.approx(12.0)
    reset_event = next(
        event
        for event in entity.history
        if event.event_type == "stage_exposure_reset"
    )
    assert reset_event.data["scope"] == "isolated"
    assert reset_event.data["block_id"] == "stage_a"

    shared_process, shared_reliability = _two_stage_documents(
        "贮存阶段", "任务阶段乙"
    )
    shared_runtime = SimulationRuntime(
        shared_process,
        SimulationConfig(
            entity_count=1, simulation_end=100.0, simulation_unit="day"
        ),
        shared_reliability,
    )
    shared_entity = _EntityRuntime(entity_id="e2", current_node_id="stage_a")
    shared_entity.stage_shared_exposure = 12.0
    shared_entity.stage_isolated_exposure["stage_b"] = 9.0

    shared_runtime._reset_shared_failure_exposure(
        shared_entity,
        shared_runtime.node_by_id["a_repair"],
        5.0,
        source="test",
    )
    assert shared_entity.stage_shared_exposure == pytest.approx(0.0)
    assert shared_entity.stage_isolated_exposure["stage_b"] == pytest.approx(
        9.0
    )
    shared_reset_event = next(
        event
        for event in shared_entity.history
        if event.event_type == "stage_exposure_reset"
    )
    assert shared_reset_event.data["scope"] == "shared"
    assert shared_reset_event.data["block_id"] == "stage_a"
