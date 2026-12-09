from __future__ import annotations

import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from app.domain.process_ir import ProcessSpec
from app.evaluation.evaluator import evaluate_simulation
from app.simulation.config import SimulationConfig
from app.simulation.engine import run_simulation
from app.simulation.readiness import check_simulation_readiness
from tests.helpers import (
    document_from_spec,
    equipment_reliability_nodes,
    reliability_document_from_process,
)

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "equipment_support_reliability_flow.json"


def _load_example() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def _run_example(
    *,
    lambda1: float = 0.0,
    lambda2: float = 0.0,
    ft: float = 1.0,
    entities: int = 1,
    horizon: float = 60.0,
    seed: int = 1,
    mutate=None,
):
    data = _load_example()
    if mutate is not None:
        mutate(data)
    spec = ProcessSpec.model_validate(data)
    process = document_from_spec(spec)
    reliability = reliability_document_from_process(
        process,
        equipment_reliability_nodes(
            process,
            lambda1=lambda1,
            lambda2=lambda2,
            detection_rate=ft,
        ),
    )
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=entities,
            simulation_end=horizon,
            random_seed=seed,
            simulation_unit="day",
        ),
    )
    return process, reliability, result


def _minimal_fault_test_process():
    spec = ProcessSpec.model_validate(
        {
            "schema_version": "process-ir/1.1",
            "name": "检测字段兼容测试",
            "start_node_id": "start",
            "end_node_ids": ["end"],
            "status_catalog": [],
            "nodes": [
                {"id": "start", "type": "start", "name": "开始"},
                {
                    "id": "stage",
                    "type": "subprocess",
                    "name": "贮存",
                    "subflow": {
                        "start_node_id": "s_start",
                        "end_node_ids": ["s_end"],
                        "nodes": [
                            {"id": "s_start", "type": "start", "name": "开始"},
                            {
                                "id": "s_store",
                                "type": "task",
                                "name": "贮存",
                                "duration": 1,
                            },
                            {"id": "s_end", "type": "end", "name": "结束"},
                        ],
                        "edges": [
                            {
                                "id": "se_start_store",
                                "from": "s_start",
                                "to": "s_store",
                                "kind": "normal",
                            },
                            {
                                "id": "se_store_end",
                                "from": "s_store",
                                "to": "s_end",
                                "kind": "normal",
                            },
                        ],
                    },
                },
                {
                    "id": "t_test",
                    "type": "task",
                    "name": "检测",
                    "duration": 1,
                },
                {"id": "dec", "type": "decision", "name": "是否故障"},
                {
                    "id": "repair",
                    "type": "task",
                    "name": "维修",
                    "duration": 1,
                    "on_complete": [
                        {
                            "op": "set_state",
                            "name": "currently_failed",
                            "value": False,
                        }
                    ],
                },
                {"id": "end", "type": "end", "name": "结束"},
            ],
            "edges": [
                {
                    "id": "e_start_stage",
                    "from": "start",
                    "to": "stage",
                    "kind": "normal",
                },
                {
                    "id": "e_stage_test",
                    "from": "stage",
                    "to": "t_test",
                    "kind": "normal",
                    "subflow_exit": "s_end",
                },
                {
                    "id": "e_test_dec",
                    "from": "t_test",
                    "to": "dec",
                    "kind": "normal",
                },
                {
                    "id": "e_dec_repair",
                    "from": "dec",
                    "to": "repair",
                    "kind": "conditional",
                    "condition": {
                        "op": "eq",
                        "field": "attributes.fault_detected",
                        "value": True,
                    },
                },
                {
                    "id": "e_dec_end",
                    "from": "dec",
                    "to": "end",
                    "kind": "default",
                },
                {
                    "id": "e_repair_end",
                    "from": "repair",
                    "to": "end",
                    "kind": "normal",
                },
            ],
        }
    )
    process = document_from_spec(spec)
    reliability = reliability_document_from_process(
        process,
        [
            {
                "node_id": "stage",
                "module_type": "stage",
                "participates": True,
                "lambda": 1e9,
                "lambda_unit": "per_day",
                "stage_task_id": "s_store",
            },
            {
                "node_id": "s_store",
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            },
            {
                "node_id": "t_test",
                "module_type": "test",
                "participates": False,
                "detection_rate": 1.0,
                "lambda_unit": "per_day",
            },
            {
                "node_id": "repair",
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            },
        ],
    )
    return process, reliability


def test_fault_detected_alias_controls_attribute_condition() -> None:
    process, reliability = _minimal_fault_test_process()
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(entity_count=1, simulation_end=10, random_seed=1),
    )
    entity = result.entities[0]
    event_types = [event.event_type for event in entity.history]
    assert result.total_failure_count == 1
    assert "fault_detected" in event_types
    assert entity.repair_count == 1
    assert entity.currently_failed is False
    assert entity.completed is True
    assert entity.final_node_id == "end"
    assert entity.attributes["fault_detected"] is True
    assert any(
        event.event_type == "repair_started" for event in entity.history
    )


def test_storage_repair_returns_to_stage_activity_from_explicit_edge() -> None:
    _, _, result = _run_example(
        lambda1=1e9,
        lambda2=0.0,
        ft=1.0,
        entities=1,
        horizon=80,
        seed=1,
    )
    entity = result.entities[0]
    edge_events = [
        event
        for event in entity.history
        if event.event_type == "edge_taken"
    ]
    assert entity.failure_count >= 1
    assert entity.repair_count >= 1
    assert any(
        event.data.get("edge_id") == "stage_lifecycle_repair_task_completed_return"
        for event in edge_events
    )
    assert any(
        event.data.get("target") == "s_store"
        for event in edge_events
        if event.data.get("edge_id")
        == "stage_lifecycle_repair_task_completed_return"
    )
    assert entity.failure_records[0].repaired is True
    assert entity.failure_records[0].fault_clear_time is not None


def test_storage_repair_retests_when_process_edge_returns_to_test() -> None:
    def repair_returns_to_test(data: dict) -> None:
        for node in data["nodes"]:
            if node["id"] != "n_storage":
                continue
            for edge in node["subflow"]["edges"]:
                if edge["id"] == "e_s_repair_store":
                    edge["to"] = "s_inspect"

    _, _, result = _run_example(
        lambda1=1e9,
        lambda2=0.0,
        ft=1.0,
        entities=1,
        horizon=80,
        seed=1,
        mutate=repair_returns_to_test,
    )
    entity = result.entities[0]
    edge_events = [
        event
        for event in entity.history
        if event.event_type == "edge_taken"
    ]
    assert any(
        event.data.get("edge_id") == "stage_lifecycle_repair_task_completed_retest"
        for event in edge_events
    )
    repair_completed = [
        event for event in entity.history if event.event_type == "repair_completed"
    ]
    post_repair_tests = [
        event
        for event in entity.history
        if event.event_type == "test_detection"
        and event.seq > repair_completed[0].seq
    ]
    assert repair_completed
    assert post_repair_tests
    assert entity.failure_count >= 1

def test_repair_without_explicit_recovery_clears_current_fault_and_returns_to_stage() -> None:
    def remove_storage_recovery(data: dict) -> None:
        for node in data["nodes"]:
            if node["id"] != "n_storage":
                continue
            for child in node["subflow"]["nodes"]:
                if child["id"] == "s_repair":
                    child["on_complete"] = []

    _, _, result = _run_example(
        lambda1=1e9,
        lambda2=0.0,
        ft=1.0,
        entities=1,
        horizon=80,
        seed=1,
        mutate=remove_storage_recovery,
    )
    entity = result.entities[0]
    event_types = [event.event_type for event in entity.history]
    repair_completed = [
        event
        for event in entity.history
        if event.event_type == "repair_completed"
    ]
    fault_cleared = [
        event
        for event in entity.history
        if event.event_type == "fault_cleared"
    ]
    post_repair_tests = [
        event
        for event in entity.history
        if event.event_type == "test_detection"
        and event.seq > repair_completed[0].seq
    ]

    assert entity.failure_count >= 1
    assert entity.repair_count >= 1
    assert event_types.count("repair_started") >= 1
    assert event_types.count("repair_completed") >= 1
    assert len(fault_cleared) >= 1
    assert fault_cleared[0].time == repair_completed[0].time
    assert repair_completed[0].data["currently_failed"] is False
    assert repair_completed[0].data["repaired"] is True
    assert entity.ever_failed is True
    assert len(entity.failure_records) >= 1
    assert entity.failure_records[0].repaired is True
    assert entity.failure_records[0].fault_clear_time == repair_completed[0].time

    assert "stage_lifecycle_repair_task_completed_return" in {
        event.data.get("edge_id")
        for event in entity.history
        if event.event_type == "edge_taken"
    }
    assert any(
        event.data.get("target") == "s_store"
        for event in entity.history
        if event.event_type == "edge_taken"
        and event.data.get("edge_id")
        == "stage_lifecycle_repair_task_completed_return"
    )
    assert post_repair_tests


def test_simulation_cutoff_exits_open_duty_parent_to_process_end() -> None:
    process, reliability, result = _run_example(
        lambda1=0.0,
        lambda2=0.0,
        ft=1.0,
        entities=5,
        horizon=100,
        seed=3,
    )
    assert result.completed_count == 5
    assert all(entity.completed for entity in result.entities)
    for entity in result.entities:
        assert entity.final_node_id == "n_end"
        assert "n_duty" not in entity.scope_path
        parent_exit = next(
            event for event in entity.history
            if event.event_type == "edge_taken"
            and event.node_id == "n_duty"
            and event.data.get("reason") == "simulation_end_parent_exit"
        )
        assert parent_exit.data["target"] == "n_end"
        assert any(
            event.event_type == "node_entered" and event.node_id == "n_end"
            for event in entity.history
        )
    evaluation = evaluate_simulation(process, reliability, result)
    assert evaluation.overall.completed_entity_count == 5
    assert evaluation.overall.ongoing_end_count == 0
    assert evaluation.overall.unknown_end_count == 0
    # The snapshot uses the actual process simulation window even when a stage
    # does not declare a separate total duration.
    assert evaluation.overall.end_available_count == 5
    assert evaluation.overall.end_availability == 1.0
    assert evaluation.overall.end_availability_time == 100
    assert not any(w.code == "availability_period_missing" for w in evaluation.warnings)
    assert evaluation.overall.overall_reliability == 1.0


def test_metric_formulas_are_unchanged() -> None:
    process, reliability, result = _run_example(
        lambda1=0.02,
        lambda2=0.02,
        ft=0.5,
        entities=20,
        horizon=80,
        seed=42,
    )
    evaluation = evaluate_simulation(process, reliability, result)
    overall = evaluation.overall
    horizon = result.simulation_end - result.simulation_start
    assert overall.overall_reliability == 1.0 - (
        overall.ever_failed_entity_count / overall.entity_count
    )
    assert overall.end_availability is not None  # snapshot uses simulation_end
    assert overall.end_availability_time == 80
    assert overall.readiness == overall.total_available_time / (
        horizon * overall.entity_count
    )


def test_readiness_rejects_storage_exit_not_connected_to_transport() -> None:
    data = _load_example()
    for edge in data["edges"]:
        if edge["id"] == "e_storage_transport":
            edge["to"] = "n_end"
    spec = ProcessSpec.model_validate(data)
    process = document_from_spec(spec)
    reliability = reliability_document_from_process(
        process,
        equipment_reliability_nodes(process, lambda1=0.0, lambda2=0.0),
    )
    issues = check_simulation_readiness(process, reliability, "day")
    assert "storage_exit_not_connected_to_transport" in {
        issue.code for issue in issues
    }


def test_readiness_rejects_fault_not_routed_to_repair() -> None:
    data = _load_example()
    for node in data["nodes"]:
        if node["id"] != "n_storage":
            continue
        for edge in node["subflow"]["edges"]:
            if edge["id"] == "e_s_dec_repair":
                edge["to"] = "s_done"
    spec = ProcessSpec.model_validate(data)
    process = document_from_spec(spec)
    reliability = reliability_document_from_process(
        process,
        equipment_reliability_nodes(process, lambda1=0.0, lambda2=0.0),
    )
    issues = check_simulation_readiness(process, reliability, "day")
    assert "stage_fault_condition_missing" in {
        issue.code for issue in issues
    }
