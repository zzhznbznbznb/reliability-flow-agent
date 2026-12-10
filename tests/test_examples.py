from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.domain.process_ir import ProcessSpec
from app.domain.validation import validate_process
from tests.test_optimization_api import _client, _wait

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


@pytest.mark.parametrize(
    "filename",
    [
        "equipment_support_flow.json",
        "manufacturing_flow.json",
        "reliability_maintenance_flow.json",
    ],
)
def test_example_flows_are_valid(filename: str) -> None:
    data = json.loads((EXAMPLES / filename).read_text(encoding="utf-8"))
    spec = ProcessSpec.model_validate(data)
    result = validate_process(spec)
    assert result.valid is True, [issue.model_dump() for issue in result.errors]


def test_civilian_example_can_be_saved_simulated_and_optimized(tmp_path: Path) -> None:
    path = EXAMPLES.parent / "frontend/src/examples/civilian-equipment.json"
    example = json.loads(path.read_text(encoding="utf-8"))
    assert not any(term in json.dumps(example, ensure_ascii=False) for term in ("导弹", "舰", "武器", "军用"))
    with _client(tmp_path) as client:
        created = client.post("/api/processes", json=example["process"])
        assert created.status_code == 201, created.text
        process = created.json()["process"]
        saved = client.put(f"/api/processes/{process['process_id']}/reliability", json={
            "process_version": process["version"], "process_hash": process["content_hash"],
            "nodes": example["reliability_nodes"],
        })
        assert saved.status_code == 200, saved.text
        response = client.post(f"/api/processes/{process['process_id']}/optimizations", json={
            "process_version": process["version"], "entity_count": 2,
            "targets": {"overall_reliability_min": 0.0}, "samples_per_candidate": 2,
            "max_iterations": 1, "parameters": [
                {"parameter_id": "stage_lambda:sub_storage", "initial_value": 0.001},
                {"parameter_id": "stage_lambda:sub_duty", "initial_value": 0.001},
            ],
        })
        assert response.status_code == 202, response.text
        job = _wait(client, response.json()["job_id"])
        assert job["status"] == "completed", job
        assert job["completed_simulations"] == 2
