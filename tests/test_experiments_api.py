from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.evaluation.evaluator import evaluate_simulation
from app.experiments.store import ExperimentStore
from app.main import create_app
from app.processes.store import ProcessStore
from app.reliability.store import ReliabilityStore
from app.simulation.config import SimulationConfig
from tests.evaluation.helpers import (
    completed_entity,
    make_process,
    make_reliability,
    make_result,
)
from tests.helpers import failure_process_dict, project_payload


def _client(tmp_path) -> TestClient:
    app = create_app(
        process_store=ProcessStore(tmp_path / "processes"),
        reliability_store=ReliabilityStore(tmp_path / "reliability"),
        experiment_store=ExperimentStore(tmp_path / "experiments"),
    )
    return TestClient(app)


def test_experiment_is_persisted_and_queryable_by_result_id(tmp_path) -> None:
    with _client(tmp_path) as client:
        process = client.post(
            "/api/processes", json=failure_process_dict()
        ).json()["process"]
        reliability = client.put(
            f"/api/processes/{process['process_id']}/reliability",
            json={
                "process_version": process["version"],
                "process_hash": process["content_hash"],
                "nodes": [
                    {"node_id": "inspect", "participates": True, "lambda": 0.0},
                    {"node_id": "repair", "participates": False},
                ],
            },
        )
        assert reliability.status_code == 200, reliability.text

        response = client.post(
            f"/api/processes/{process['process_id']}/experiments",
            json={
                "entity_count": 3,
                "simulation_end": 10,
                "random_seed": 7,
                "failure_policy": "require_failure_exit",
                "project": project_payload(
                    missile_count=3, simulation_total_time=10
                ),
                "evaluation_targets": {"overall_reliability_min": 1.0},
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["result_id"].startswith("exp_")
        assert body["simulation"]["process_id"] == process["process_id"]
        assert body["evaluation"]["overall"]["entity_count"] == 3

        listed = client.get("/api/experiments")
        assert listed.status_code == 200
        summaries = listed.json()["experiments"]
        assert summaries[0]["result_id"] == body["result_id"]
        assert summaries[0]["process_id"] == process["process_id"]
        assert summaries[0]["runtime_semantic_version"] == body[
            "simulation"
        ]["runtime_semantic_version"]

        fetched = client.get(f"/api/experiments/{body['result_id']}")
        assert fetched.status_code == 200
        record = fetched.json()["experiment"]
        assert record["result_id"] == body["result_id"]
        assert record["process_version"] == process["version"]
        assert record["reliability_revision"] == reliability.json()["reliability"]["revision"]


def test_experiment_requires_bound_reliability(tmp_path) -> None:
    with _client(tmp_path) as client:
        process = client.post(
            "/api/processes", json=failure_process_dict()
        ).json()["process"]
        response = client.post(
            f"/api/processes/{process['process_id']}/experiments",
            json={
                "entity_count": 3,
                "simulation_end": 10,
                "random_seed": 7,
                "failure_policy": "require_failure_exit",
            },
        )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "reliability_not_bound"


def test_project_total_time_controls_runtime_and_is_persisted(tmp_path) -> None:
    with _client(tmp_path) as client:
        process = client.post(
            "/api/processes", json=failure_process_dict()
        ).json()["process"]
        reliability = client.put(
            f"/api/processes/{process['process_id']}/reliability",
            json={
                "process_version": process["version"],
                "process_hash": process["content_hash"],
                "nodes": [
                    {"node_id": "inspect", "participates": True, "lambda": 0.0},
                    {"node_id": "repair", "participates": False},
                ],
            },
        )
        assert reliability.status_code == 200, reliability.text

        response = client.post(
            f"/api/processes/{process['process_id']}/experiments",
            json={
                "entity_count": 2,
                "random_seed": 11,
                "project": project_payload(
                    missile_count=2, simulation_total_time=12.5
                ),
            },
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["simulation"]["simulation_duration"] == 12.5
        assert body["simulation"]["simulation_end"] == 12.5
        assert body["simulation"]["simulation_unit"] == "day"
        assert body["simulation"]["project"]["simulation_total_time"] == 12.5

        stored = client.get(f"/api/experiments/{body['result_id']}").json()[
            "experiment"
        ]
        assert stored["project"]["simulation_total_time"] == 12.5
        assert stored["simulation_config"]["simulation_duration"] == 12.5
        summary = client.get("/api/experiments").json()["experiments"][0]
        assert summary["simulation_total_time"] == 12.5
        assert summary["simulation_duration"] == 12.5
        assert summary["simulation_unit"] == "day"


def test_experiment_records_and_reproduces_reliability_step(tmp_path) -> None:
    with _client(tmp_path) as client:
        process = client.post(
            "/api/processes", json=failure_process_dict()
        ).json()["process"]
        reliability = client.put(
            f"/api/processes/{process['process_id']}/reliability",
            json={
                "process_version": process["version"],
                "process_hash": process["content_hash"],
                "nodes": [
                    {"node_id": "inspect", "participates": True, "lambda": 0.4},
                    {"node_id": "repair", "participates": False},
                ],
            },
        )
        assert reliability.status_code == 200, reliability.text

        payload = {
            "entity_count": 2,
            "simulation_end": 10,
            "random_seed": 21,
            "failure_policy": "require_failure_exit",
            "reliability_step": 1,
            "reliability_step_unit": "day",
            "project": project_payload(
                missile_count=2, simulation_total_time=10
            ),
        }
        first = client.post(
            f"/api/processes/{process['process_id']}/experiments",
            json=payload,
        )
        second = client.post(
            f"/api/processes/{process['process_id']}/experiments",
            json=payload,
        )
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        first_body = first.json()
        second_body = second.json()
        assert first_body["simulation"] == second_body["simulation"]

        simulation = first_body["simulation"]
        assert simulation["reliability_step"] == 1
        assert simulation["reliability_step_unit"] == "day"
        assert simulation["reliability_step_unit_source"] == "explicit"
        assert simulation["reliability_step_effective"] == 1

        stored = client.get(
            f"/api/experiments/{first_body['result_id']}"
        ).json()["experiment"]
        assert stored["simulation"]["reliability_step"] == 1
        assert stored["simulation_config"]["reliability_step"] == 1
        assert (
            stored["simulation_config"]["reliability_step_unit"] == "day"
        )

        summaries = client.get("/api/experiments").json()["experiments"]
        summary = next(
            item
            for item in summaries
            if item["result_id"] == first_body["result_id"]
        )
        assert summary["reliability_step"] == 1
        assert summary["reliability_step_unit"] == "day"
        assert summary["reliability_step_unit_source"] == "explicit"
        assert summary["reliability_step_effective"] == 1


def test_summary_resolves_legacy_step_from_simulation_config(tmp_path) -> None:
    process = make_process()
    reliability = make_reliability(process, lam=0.1)
    result = make_result(
        process,
        reliability,
        [completed_entity("e1")],
        [],
    ).model_copy(update={"simulation_unit": "year"})
    config = SimulationConfig(
        entity_count=1,
        simulation_end=10,
        simulation_unit="year",
        reliability_step=1 / 365,
        reliability_step_unit=None,
    )
    evaluation = evaluate_simulation(process, reliability, result)
    store = ExperimentStore(tmp_path / "experiments")
    record = store.save(
        process=process,
        reliability=reliability,
        simulation_config=config,
        evaluation_targets=None,
        simulation=result,
        evaluation=evaluation,
        explanation="legacy record",
    )

    summary = next(
        item
        for item in store.list_summaries()
        if item["result_id"] == record.result_id
    )
    assert summary["reliability_step"] == pytest.approx(1 / 365)
    assert summary["reliability_step_unit"] == "year"
    assert summary["reliability_step_unit_source"] == "legacy_simulation_unit"
    assert summary["reliability_step_effective"] == pytest.approx(1 / 365)


def test_project_total_time_must_match_runtime_duration(tmp_path) -> None:
    with _client(tmp_path) as client:
        process = client.post(
            "/api/processes", json=failure_process_dict()
        ).json()["process"]
        reliability = client.put(
            f"/api/processes/{process['process_id']}/reliability",
            json={
                "process_version": process["version"],
                "process_hash": process["content_hash"],
                "nodes": [
                    {"node_id": "inspect", "participates": True, "lambda": 0.0},
                    {"node_id": "repair", "participates": False},
                ],
            },
        )
        assert reliability.status_code == 200, reliability.text

        response = client.post(
            f"/api/processes/{process['process_id']}/experiments",
            json={
                "entity_count": 2,
                "simulation_duration": 10,
                "random_seed": 11,
                "project": project_payload(
                    missile_count=2, simulation_total_time=12
                ),
            },
        )
    assert response.status_code == 422
    assert "simulation_total_time" in response.text
