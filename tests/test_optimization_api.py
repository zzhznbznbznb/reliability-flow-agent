from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi.testclient import TestClient

import app.optimization.jobs as optimization_jobs
from app.experiments.store import ExperimentStore
from app.main import create_app
from app.optimization.store import OptimizationStore
from app.processes.store import ProcessStore
from app.reliability.store import ReliabilityStore
from tests.test_stage_total_duration import _stage_process


def _client(tmp_path: Path) -> TestClient:
    app = create_app(
        process_store=ProcessStore(tmp_path / "processes"),
        reliability_store=ReliabilityStore(tmp_path / "reliability"),
        experiment_store=ExperimentStore(tmp_path / "experiments"),
        optimization_store=OptimizationStore(tmp_path / "optimizations"),
    )
    return TestClient(app)


def _create_bound_process(client: TestClient, *, total_duration: float | None = 30):
    spec = _stage_process(
        block_name="阶段子流程",
        task_name="阶段任务",
        test_id="stage_test",
        repair_id="stage_repair",
        decision_id="stage_dec",
        end_id="stage_end",
        total_duration=total_duration,
        task_duration=10,
    )
    process = client.post("/api/processes", json=spec).json()["process"]
    response = client.put(
        f"/api/processes/{process['process_id']}/reliability",
        json={
            "process_version": process["version"],
            "process_hash": process["content_hash"],
            "nodes": [
                {
                    "node_id": "sub_storage",
                    "module_type": "stage",
                    "participates": True,
                    "lambda": 0.01,
                    "lambda_unit": "per_day",
                    "stage_task_id": "storage",
                },
                {
                    "node_id": "storage",
                    "module_type": "activity",
                    "participates": False,
                    "lambda_unit": "per_day",
                },
                {
                    "node_id": "stage_test",
                    "module_type": "test",
                    "participates": False,
                    "detection_rate": 0.8,
                    "lambda_unit": "per_day",
                },
                {
                    "node_id": "stage_repair",
                    "module_type": "activity",
                    "participates": False,
                    "lambda_unit": "per_day",
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    return process


def _wait(client: TestClient, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = client.get(f"/api/optimizations/{job_id}")
        assert response.status_code == 200, response.text
        body = response.json()
        if body["status"] in {
            "completed",
            "cancelled",
            "interrupted",
            "failed",
        }:
            return body
        time.sleep(0.05)
    raise AssertionError(f"optimization job did not finish: {job_id}")


def test_catalog_contains_separate_node_parameters(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        process = _create_bound_process(client)
        response = client.get(
            f"/api/processes/{process['process_id']}/optimization-parameters",
            params={"simulation_unit": "day"},
        )
        assert response.status_code == 200, response.text
        parameters = response.json()["parameters"]
        ids = {item["parameter_id"] for item in parameters}
        assert "stage_lambda:sub_storage" in ids
        assert "detection_rate:stage_test" in ids
        assert "repair_duration:stage_repair" in ids
        assert not any("total_duration" in item for item in ids)


def test_optimization_runs_one_simulation_per_iteration_and_saves_full_records(
    tmp_path: Path,
) -> None:
    with _client(tmp_path) as client:
        process = _create_bound_process(client)
        body = {
            "process_version": process["version"],
            "entity_count": 8,
            "simulation_unit": "day",
            "base_seed": 77,
            "targets": {"overall_reliability_min": 1.0},
            "parameters": [
                {
                    "parameter_id": "stage_lambda:sub_storage",
                    "initial_value": 0.01,
                }
            ],
            "max_iterations": 2,
        }
        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json=body,
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        result = _wait(client, job_id)
        assert result["completed_iterations"] == 2
        assert len(result["iteration_summaries"]) == 2
        assert "simulation" not in result
        assert "evaluation" not in result

        job_dir = tmp_path / "optimizations" / job_id
        manifest = json.loads(
            (job_dir / "manifest.json").read_text(encoding="utf-8")
        )
        assert manifest["simulation_total_time"] == 36
        assert manifest["time_plan"]["base_duration"] == 30
        assert manifest["time_plan"]["safety_factor"] == 1.2
        assert manifest["time_plan"]["unit"] == "day"
        assert manifest["metric_semantics_version"] == "detection-confirmed/1.0"
        iteration_files = sorted((job_dir / "iterations").glob("*.json"))
        assert len(iteration_files) == 2
        first = json.loads(iteration_files[0].read_text(encoding="utf-8"))
        assert manifest["runtime_semantic_version"] == first["simulation"][
            "runtime_semantic_version"
        ]
        assert result["runtime_semantic_version"] == first["simulation"][
            "runtime_semantic_version"
        ]
        assert first["simulation"]["runtime_semantic_version"] == (
            "stepwise-exponential-conditional/3.0"
        )
        stage_samples = [
            sample
            for sample in first["simulation"]["reliability_samples"]
            if sample.get("module_type") == "stage"
        ]
        assert stage_samples
        assert all(
            sample.get("probability_semantics") == "conditional_hazard"
            for sample in stage_samples
        )
        assert first["random_seed"] == 77
        assert first["simulation"]["simulation_end"] == 36
        assert first["window_truncated"] in {True, False}
        assert first["evaluation"]["overall"]["entity_count"] == 8
        assert first["parameters"][0]["parameter_id"] == (
            "stage_lambda:sub_storage"
        )
        assert len(first["parameters"]) == 1
        assert not (tmp_path / "experiments").exists() or not list(
            (tmp_path / "experiments").glob("exp_*.json")
        )


def test_optimization_requires_at_least_one_target(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        process = _create_bound_process(client)
        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json={
                "process_version": process["version"],
                "entity_count": 2,
                "targets": {
                    "overall_reliability_min": None,
                    "readiness_min": None,
                },
                "parameters": [
                    {
                        "parameter_id": "stage_lambda:sub_storage",
                        "initial_value": 0.01,
                    }
                ],
            },
        )
        assert response.status_code == 422


def test_missing_stage_total_time_blocks_optimization(
    tmp_path: Path,
) -> None:
    with _client(tmp_path) as client:
        process = _create_bound_process(client, total_duration=None)
        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json={
                "process_version": process["version"],
                "entity_count": 2,
                "targets": {"overall_reliability_min": 0.0},
                "parameters": [
                    {
                        "parameter_id": "stage_lambda:sub_storage",
                        "initial_value": 0.01,
                    }
                ],
                "max_iterations": 1,
            },
        )
        assert response.status_code == 400, response.text
        detail = response.json()["detail"]
        assert detail["code"] == "candidate_not_ready"
        assert "total_duration" in detail["message"]


def test_estimator_runs_once_and_every_iteration_uses_frozen_window(
    tmp_path: Path, monkeypatch
) -> None:
    original = optimization_jobs.build_time_plan
    calls = []

    def counting_build_time_plan(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(
        optimization_jobs, "build_time_plan", counting_build_time_plan
    )
    with _client(tmp_path) as client:
        process = _create_bound_process(client)
        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json={
                "process_version": process["version"],
                "entity_count": 4,
                "targets": {"overall_reliability_min": 1.0},
                "parameters": [
                    {
                        "parameter_id": "stage_lambda:sub_storage",
                        "initial_value": 0.01,
                    }
                ],
                "max_iterations": 3,
            },
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        result = _wait(client, job_id)
        assert len(calls) == 1
        manifest = json.loads(
            (
                tmp_path / "optimizations" / job_id / "manifest.json"
            ).read_text(encoding="utf-8")
        )
        assert result["completed_iterations"] >= 1
        iteration_files = sorted(
            (tmp_path / "optimizations" / job_id / "iterations").glob(
                "*.json"
            )
        )
        assert len(iteration_files) == result["completed_iterations"]
        for path in iteration_files:
            record = json.loads(path.read_text(encoding="utf-8"))
            assert record["simulation_end"] == manifest["simulation_end"]
            assert (
                record["simulation_config"]["simulation_end"]
                == manifest["simulation_end"]
            )
            assert record["simulation_total_time"] == manifest[
                "simulation_total_time"
            ]


def test_apply_requires_confirmation_and_creates_reliability_revision(
    tmp_path: Path,
) -> None:
    with _client(tmp_path) as client:
        process = _create_bound_process(client)
        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json={
                "process_version": process["version"],
                "entity_count": 4,
                "targets": {"overall_reliability_min": 0.0},
                "parameters": [
                    {
                        "parameter_id": "stage_lambda:sub_storage",
                        "initial_value": 0.02,
                    }
                ],
                "max_iterations": 1,
            },
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        _wait(client, job_id)
        denied = client.post(
            f"/api/optimizations/{job_id}/apply",
            json={"confirm": False},
        )
        assert denied.status_code == 422
        applied = client.post(
            f"/api/optimizations/{job_id}/apply",
            json={"confirm": True},
        )
        assert applied.status_code == 200, applied.text
        body = applied.json()
        assert body["applied_iteration"] == 1
        assert body["reliability_created"] is True
        assert body["process_created"] is False
        assert body["process_version"] == process["version"]


def test_apply_repair_parameter_creates_process_version(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        process = _create_bound_process(client)
        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json={
                "process_version": process["version"],
                "entity_count": 4,
                "targets": {"overall_reliability_min": 0.0},
                "parameters": [
                    {
                        "parameter_id": "repair_duration:stage_repair",
                        "initial_value": 0.5,
                    }
                ],
                "max_iterations": 1,
            },
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        _wait(client, job_id)
        applied = client.post(
            f"/api/optimizations/{job_id}/apply",
            json={"confirm": True},
        )
        assert applied.status_code == 200, applied.text
        body = applied.json()
        assert body["process_created"] is True
        assert body["process_version"] == process["version"] + 1
        assert body["process_hash"] != process["content_hash"]
        bound = client.get(
            f"/api/processes/{process['process_id']}/reliability",
            params={"version": body["process_version"]},
        )
        assert bound.status_code == 200
        assert bound.json()["status"] == "bound"


def test_running_manifest_becomes_interrupted_on_recovery(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        process = _create_bound_process(client)
        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json={
                "process_version": process["version"],
                "entity_count": 2,
                "targets": {"overall_reliability_min": 0.0},
                "parameters": [
                    {
                        "parameter_id": "stage_lambda:sub_storage",
                        "initial_value": 0.01,
                    }
                ],
                "max_iterations": 1,
            },
        )
        job_id = response.json()["job_id"]
        _wait(client, job_id)
        manager = client.app.state.optimization_manager
        manifest = manager.get_manifest(job_id)
        manifest.status = "running"
        manager.store.save_manifest(manifest)
        assert manager.mark_interrupted() == 1
        assert manager.get_manifest(job_id).status == "interrupted"


def test_cancel_stops_after_current_iteration(tmp_path: Path, monkeypatch) -> None:
    original = optimization_jobs.simulate_and_evaluate

    def slow_simulate(*args, **kwargs):
        time.sleep(0.05)
        return original(*args, **kwargs)

    monkeypatch.setattr(optimization_jobs, "simulate_and_evaluate", slow_simulate)
    with _client(tmp_path) as client:
        process = _create_bound_process(client)
        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json={
                "process_version": process["version"],
                "entity_count": 4,
                "targets": {"overall_reliability_min": 1.0},
                "parameters": [
                    {
                        "parameter_id": "stage_lambda:sub_storage",
                        "initial_value": 0.01,
                    }
                ],
                "max_iterations": 20,
            },
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        time.sleep(0.02)
        cancelled = client.post(f"/api/optimizations/{job_id}/cancel")
        assert cancelled.status_code == 200
        result = _wait(client, job_id)
        assert result["status"] == "cancelled"
        assert len(result["iteration_summaries"]) <= 1
        files = list(
            (tmp_path / "optimizations" / job_id / "iterations").glob("*.json")
        )
        assert len(files) == len(result["iteration_summaries"])


def test_optimization_list_can_be_filtered_by_process_version(
    tmp_path: Path,
) -> None:
    with _client(tmp_path) as client:
        process = _create_bound_process(client)
        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json={
                "process_version": process["version"],
                "entity_count": 2,
                "targets": {"overall_reliability_min": 0.0},
                "parameters": [
                    {
                        "parameter_id": "stage_lambda:sub_storage",
                        "initial_value": 0.01,
                    }
                ],
                "max_iterations": 1,
            },
        )
        job_id = response.json()["job_id"]
        _wait(client, job_id)
        filtered = client.get(
            "/api/optimizations",
            params={
                "process_id": process["process_id"],
                "process_version": process["version"],
            },
        )
        assert filtered.status_code == 200
        jobs = filtered.json()["optimizations"]
        assert [job["job_id"] for job in jobs] == [job_id]
        assert jobs[0]["process_id"] == process["process_id"]
        assert jobs[0]["process_version"] == process["version"]
        assert "simulation" not in jobs[0]
