from __future__ import annotations

from copy import deepcopy

from fastapi.testclient import TestClient

from app.main import create_app
from app.processes.store import ProcessStore
from app.reliability.store import ReliabilityStore


def _nested_spec(total_duration: float | None = 10.0) -> dict:
    subflow = {
        "start_node_id": "s_start",
        "end_node_ids": ["s_end"],
        "nodes": [
            {"id": "s_start", "type": "start", "name": "子开始"},
            {"id": "s_task", "type": "task", "name": "贮存", "duration": 1},
            {"id": "s_end", "type": "end", "name": "子结束"},
        ],
        "edges": [
            {
                "id": "se_start_task",
                "from": "s_start",
                "to": "s_task",
                "kind": "normal",
            },
            {
                "id": "se_task_end",
                "from": "s_task",
                "to": "s_end",
                "kind": "normal",
            },
        ],
    }
    if total_duration is not None:
        subflow["total_duration"] = total_duration
    return {
        "schema_version": "process-ir/1.1",
        "name": "覆盖率 API 测试",
        "description": "",
        "status_catalog": [],
        "start_node_id": "start",
        "end_node_ids": ["end"],
        "nodes": [
            {"id": "start", "type": "start", "name": "开始"},
            {
                "id": "sub_storage",
                "type": "subprocess",
                "name": "贮存",
                "subflow": subflow,
            },
            {"id": "end", "type": "end", "name": "结束"},
        ],
        "edges": [
            {
                "id": "e_start_sub",
                "from": "start",
                "to": "sub_storage",
                "kind": "normal",
            },
            {
                "id": "e_sub_end",
                "from": "sub_storage",
                "to": "end",
                "kind": "normal",
                "subflow_exit": "s_end",
            },
        ],
    }


def _analysis(total_duration: float | None = 10.0) -> dict:
    sub_extra = (
        {"total_duration": total_duration}
        if total_duration is not None
        else {}
    )
    return {
        "summary": "贮存子流程按总时长退出。",
        "steps": [
            {"id": "start", "name": "开始", "kind": "start"},
            {
                "id": "sub_storage",
                "name": "贮存",
                "kind": "subprocess",
                **sub_extra,
            },
            {"id": "s_start", "name": "子开始", "kind": "start", "parent_id": "sub_storage"},
            {
                "id": "s_task",
                "name": "贮存",
                "kind": "task",
                "parent_id": "sub_storage",
                "duration": 1,
            },
            {"id": "s_end", "name": "子结束", "kind": "end", "parent_id": "sub_storage"},
            {"id": "end", "name": "结束", "kind": "end"},
        ],
        "branches": [
            {
                "id": "start_sub",
                "from_step": "start",
                "to_step": "sub_storage",
                "kind": "normal",
            },
            {
                "id": "sub_end",
                "from_step": "sub_storage",
                "to_step": "end",
                "kind": "normal",
                "exit_step_id": "s_end",
            },
            {
                "id": "s_start_task",
                "from_step": "s_start",
                "to_step": "s_task",
                "kind": "normal",
            },
            {
                "id": "s_task_end",
                "from_step": "s_task",
                "to_step": "s_end",
                "kind": "normal",
            },
        ],
        "ambiguities": [],
    }


def _client(tmp_path) -> TestClient:
    app = create_app(
        process_store=ProcessStore(tmp_path / "processes"),
        reliability_store=ReliabilityStore(tmp_path / "reliability"),
    )
    return TestClient(app)


def test_agent_validation_returns_full_coverage(tmp_path) -> None:
    with _client(tmp_path) as client:
        response = client.post(
            "/api/agent/processes/validate",
            json={"spec": _nested_spec(), "analysis": _analysis()},
        )
    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    assert body["structure_valid"] is True
    assert body["coverage"]["covered"] is True
    assert body["coverage"]["covered_step_count"] == 6
    assert body["coverage"]["covered_branch_count"] == 4


def test_coverage_reports_missing_and_mismatched_total_duration(tmp_path) -> None:
    with _client(tmp_path) as client:
        missing = client.post(
            "/api/agent/processes/validate",
            json={
                "spec": _nested_spec(total_duration=None),
                "analysis": _analysis(10.0),
            },
        )
        mismatch = client.post(
            "/api/agent/processes/validate",
            json={
                "spec": _nested_spec(total_duration=11.0),
                "analysis": _analysis(10.0),
            },
        )
    missing_codes = {
        issue["code"] for issue in missing.json()["coverage"]["issues"]
    }
    mismatch_codes = {
        issue["code"] for issue in mismatch.json()["coverage"]["issues"]
    }
    assert "requirement_subflow_total_duration_missing" in missing_codes
    assert "requirement_subflow_total_duration_mismatch" in mismatch_codes
    assert missing.json()["valid"] is False
    assert mismatch.json()["valid"] is False


def test_runtime_contract_exposes_real_fields_and_time_semantics(tmp_path) -> None:
    with _client(tmp_path) as client:
        response = client.get("/api/schemas/runtime-contract")
    assert response.status_code == 200
    body = response.json()
    process_ir = body["process_ir"]
    assert "process-ir/1.1" in process_ir["schema_versions"]
    assert "subprocess" in process_ir["node_types"]
    assert "test_detected" in process_ir["condition_fields"]
    assert "elapsed_days" in process_ir["unsupported_condition_fields"]
    assert process_ir["subprocess"]["total_duration"]["must_be_positive"] is True
    assert "repair->stage activity" in body["runtime"]["stage_lifecycle"]["fault"]
    assert "completed repair" in body["runtime"]["stage_lifecycle"]["exposure_reset"]


def test_analysis_total_duration_field_is_only_for_subprocess() -> None:
    from app.agent.requirements import (
        RequirementAnalysis,
        validate_requirement_analysis,
    )

    data = deepcopy(_analysis())
    data["steps"][2]["total_duration"] = 5
    analysis = RequirementAnalysis.model_validate(data)
    result = validate_requirement_analysis(analysis)
    assert "requirement_total_duration_not_subprocess" in {
        issue.code for issue in result.issues
    }
