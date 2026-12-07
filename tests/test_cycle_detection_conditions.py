from __future__ import annotations

from app.domain.process_ir import ProcessSpec
from app.simulation.config import SimulationConfig
from app.simulation.engine import run_simulation
from tests.helpers import document_from_spec, reliability_document_from_process


def _cycle_process(prefix: str, *, set_fault: bool) -> ProcessSpec:
    test_id = f"{prefix}_test"
    dec_id = f"{prefix}_fault_dec"
    repair_id = f"{prefix}_repair"
    pass_id = f"{prefix}_2"
    return ProcessSpec.model_validate(
        {
            "schema_version": "process-ir/1.0",
            "name": f"{prefix} test cycle",
            "description": "",
            "status_catalog": [],
            "start_node_id": "start",
            "end_node_ids": ["end"],
            "nodes": [
                {"id": "start", "type": "start", "name": "start"},
                {
                    "id": "setup",
                    "type": "task",
                    "name": "setup",
                    "duration": 0,
                    "on_enter": (
                        [
                            {
                                "op": "set_state",
                                "name": "currently_failed",
                                "value": True,
                            }
                        ]
                        if set_fault
                        else []
                    ),
                },
                {"id": test_id, "type": "task", "name": "检查", "duration": 0},
                {"id": dec_id, "type": "decision", "name": "是否故障"},
                {
                    "id": repair_id,
                    "type": "task",
                    "name": "维修",
                    "duration": 0.5,
                },
                {"id": pass_id, "type": "task", "name": "通过", "duration": 1},
                {"id": "end", "type": "end", "name": "结束"},
            ],
            "edges": [
                {
                    "id": "e_start_setup",
                    "from": "start",
                    "to": "setup",
                    "kind": "normal",
                },
                {
                    "id": "e_setup_test",
                    "from": "setup",
                    "to": test_id,
                    "kind": "normal",
                },
                {
                    "id": "e_test_dec",
                    "from": test_id,
                    "to": dec_id,
                    "kind": "normal",
                },
                {
                    "id": "e_dec_fault",
                    "from": dec_id,
                    "to": repair_id,
                    "kind": "conditional",
                    "condition": {
                        "op": "eq",
                        "field": "attributes.test_detected",
                        "value": True,
                    },
                },
                {
                    "id": "e_repair_test",
                    "from": repair_id,
                    "to": test_id,
                    "kind": "normal",
                },
                {
                    "id": "e_dec_pass",
                    "from": dec_id,
                    "to": pass_id,
                    "kind": "default",
                },
                {
                    "id": "e_pass_end",
                    "from": pass_id,
                    "to": "end",
                    "kind": "normal",
                },
            ],
            "guards": {"max_node_visits": 100},
        }
    )


def _run(prefix: str, *, set_fault: bool, ft: float):
    spec = _cycle_process(prefix, set_fault=set_fault)
    process = document_from_spec(spec)
    reliability = reliability_document_from_process(
        process,
        [
            {
                "node_id": "setup",
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            },
            {
                "node_id": f"{prefix}_test",
                "module_type": "test",
                "participates": False,
                "detection_rate": ft,
                "lambda_unit": "per_day",
            },
            {
                "node_id": f"{prefix}_repair",
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            },
            {
                "node_id": f"{prefix}_2",
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            },
        ],
    )
    return run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=1,
            simulation_end=20,
            random_seed=7,
            simulation_unit="day",
        ),
    )


def test_no_fault_goes_to_pass_branch_for_both_loops():
    for prefix in ("transport", "onboard"):
        result = _run(prefix, set_fault=False, ft=1.0)
        entity = result.entities[0]
        assert entity.attributes.get("test_detected") is False
        assert entity.currently_failed is False
        assert entity.final_node_id == "end"
        assert any(
            event.event_type == "edge_taken"
            and event.node_id == f"{prefix}_fault_dec"
            and event.data.get("target") == f"{prefix}_2"
            for event in entity.history
        )


def test_fault_detected_repairs_and_retests_until_pass_for_both_loops():
    for prefix in ("transport", "onboard"):
        result = _run(prefix, set_fault=True, ft=1.0)
        entity = result.entities[0]
        assert entity.currently_failed is False
        assert entity.completed is True
        assert entity.repair_count == 1
        assert any(
            event.event_type == "repair_completed"
            for event in entity.history
        )
        assert (
            sum(
                1
                for event in entity.history
                if event.event_type == "test_detection"
            )
            >= 2
        )
        assert entity.final_node_id == "end"


def test_fault_not_detected_does_not_repair_for_both_loops():
    for prefix in ("transport", "onboard"):
        result = _run(prefix, set_fault=True, ft=0.0)
        entity = result.entities[0]
        assert entity.currently_failed is True
        assert entity.repair_count == 0
        assert not any(
            event.event_type == "repair_completed"
            for event in entity.history
        )
        assert entity.final_node_id == "end"
        assert entity.attributes.get("test_detected") is False
