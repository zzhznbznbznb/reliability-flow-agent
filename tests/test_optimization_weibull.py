from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from app.domain.process_ir import ProcessSpec
from app.optimization.models import (
    OptimizationParameterDefinition,
    OptimizationParameterValue,
    OptimizationTargets,
)
from app.optimization.parameters import (
    OptimizationParameterError,
    apply_parameters,
    build_parameter_catalog,
    resolve_selected_parameters,
    validate_candidate,
)
from app.optimization.search import (
    MIN_WEIBULL_PARAMETER,
    AdaptiveNeighborhoodSearch,
    clamp_parameter_value,
    compare_parameter_objective,
    parameter_objective,
)
from app.simulation.config import SimulationConfig
from app.simulation.engine import run_simulation
from tests.helpers import (
    document_from_spec,
    reliability_document_from_process,
)
from tests.test_optimization_api import _client, _wait
from tests.test_stage_total_duration import _stage_process
from tests.test_weibull_reliability import _three_stage_process_documents


def _definition(
    parameter_id: str, parameter_type: str
) -> OptimizationParameterDefinition:
    node_id = parameter_id.split(":", 1)[-1]
    return OptimizationParameterDefinition(
        parameter_id=parameter_id,
        parameter_type=parameter_type,
        node_id=node_id,
        node_name=node_id,
        source="reliability_ir",
    )


def _single_weibull_documents(
    *, beta: float = 2.0, eta: float = 100.0
):
    spec = ProcessSpec.model_validate(
        _stage_process(
            block_name="阶段子流程",
            task_name="阶段任务",
            test_id="stage_test",
            repair_id="stage_repair",
            decision_id="stage_dec",
            end_id="stage_end",
            total_duration=30.0,
            task_duration=10.0,
            repair_recovers=True,
        )
    )
    process = document_from_spec(spec)
    reliability = reliability_document_from_process(
        process,
        [
            {
                "node_id": "sub_storage",
                "module_type": "stage",
                "participates": True,
                "distribution": "weibull",
                "beta": beta,
                "eta": eta,
                "eta_unit": "per_day",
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
                "detection_rate": 0.0,
                "lambda_unit": "per_day",
            },
            {
                "node_id": "stage_repair",
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            },
        ],
    )
    return process, reliability


# ---------------------------------------------------------------------------
# Catalog / validation / write-back
# ---------------------------------------------------------------------------


def test_catalog_exposes_weibull_beta_and_eta_not_lambda() -> None:
    process, reliability = _single_weibull_documents()
    catalog = build_parameter_catalog(process, reliability, "day")
    by_id = {item.parameter_id: item for item in catalog}

    assert "stage_weibull_beta:sub_storage" in by_id
    assert "stage_weibull_eta:sub_storage" in by_id
    assert "stage_lambda:sub_storage" not in by_id

    beta = by_id["stage_weibull_beta:sub_storage"]
    eta = by_id["stage_weibull_eta:sub_storage"]
    assert beta.parameter_type == "stage_weibull_beta"
    assert eta.parameter_type == "stage_weibull_eta"
    assert beta.current_value == pytest.approx(2.0)
    assert eta.current_value == pytest.approx(100.0)
    assert eta.unit == "per_day"
    assert beta.optimizable is True
    assert eta.optimizable is True


def test_selected_weibull_parameters_write_back_into_reliability_ir() -> None:
    process, reliability = _single_weibull_documents()
    catalog = build_parameter_catalog(process, reliability, "day")
    selected = resolve_selected_parameters(
        [
            OptimizationParameterValue(
                parameter_id="stage_weibull_beta:sub_storage",
                initial_value=3.0,
            ),
            OptimizationParameterValue(
                parameter_id="stage_weibull_eta:sub_storage",
                initial_value=80.0,
            ),
        ],
        catalog,
        simulation_unit="day",
    )

    candidate_process, candidate_reliability, process_changed = (
        apply_parameters(process, reliability, selected)
    )

    assert process_changed is False
    assert candidate_process.content_hash == process.content_hash
    stage_config = next(
        item
        for item in candidate_reliability.nodes
        if item.node_id == "sub_storage"
    )
    assert stage_config.distribution == "weibull"
    assert stage_config.beta == pytest.approx(3.0)
    assert stage_config.eta == pytest.approx(80.0)
    assert stage_config.lambda_per_day is None
    validate_candidate(
        candidate_process, candidate_reliability, simulation_unit="day"
    )


def test_unselected_weibull_parameter_keeps_initial_value() -> None:
    process, reliability = _single_weibull_documents()
    catalog = build_parameter_catalog(process, reliability, "day")
    selected = resolve_selected_parameters(
        [
            OptimizationParameterValue(
                parameter_id="stage_weibull_beta:sub_storage",
                initial_value=4.0,
            )
        ],
        catalog,
        simulation_unit="day",
    )

    _, candidate_reliability, _ = apply_parameters(
        process, reliability, selected
    )
    stage_config = next(
        item
        for item in candidate_reliability.nodes
        if item.node_id == "sub_storage"
    )
    assert stage_config.beta == pytest.approx(4.0)
    assert stage_config.eta == pytest.approx(100.0)


def test_weibull_beta_and_eta_must_be_strictly_positive() -> None:
    process, reliability = _single_weibull_documents()
    catalog = build_parameter_catalog(process, reliability, "day")

    for parameter_id in (
        "stage_weibull_beta:sub_storage",
        "stage_weibull_eta:sub_storage",
    ):
        for invalid in (0.0, -1.0):
            with pytest.raises(OptimizationParameterError):
                resolve_selected_parameters(
                    [
                        OptimizationParameterValue(
                            parameter_id=parameter_id,
                            initial_value=invalid,
                        )
                    ],
                    catalog,
                    simulation_unit="day",
                )


def test_weibull_catalog_keeps_each_stage_node_separate() -> None:
    process, reliability = _three_stage_process_documents()
    catalog = build_parameter_catalog(process, reliability, "day")
    ids = {item.parameter_id for item in catalog}

    for block_id in ("storage_a", "duty_b", "storage_c"):
        assert f"stage_weibull_beta:{block_id}" in ids
        assert f"stage_weibull_eta:{block_id}" in ids
    assert not any(item.startswith("stage_lambda:") for item in ids)

    selected = resolve_selected_parameters(
        [
            OptimizationParameterValue(
                parameter_id="stage_weibull_beta:duty_b",
                initial_value=1.5,
            )
        ],
        catalog,
        simulation_unit="day",
    )
    _, candidate_reliability, _ = apply_parameters(
        process, reliability, selected
    )
    configs = {item.node_id: item for item in candidate_reliability.nodes}
    assert configs["duty_b"].beta == pytest.approx(1.5)
    assert configs["storage_a"].beta == pytest.approx(1.0)
    assert configs["storage_c"].beta == pytest.approx(1.0)


def test_mixed_exponential_and_weibull_use_their_own_parameters() -> None:
    process, reliability = _three_stage_process_documents()
    nodes = []
    for config in reliability.nodes:
        payload = config.model_dump(mode="python", by_alias=True)
        if config.node_id == "storage_a":
            payload = {
                "node_id": "storage_a",
                "module_type": "stage",
                "participates": True,
                "distribution": "exponential",
                "lambda": 0.01,
                "lambda_unit": "per_day",
                "stage_task_id": "storage_a_task",
            }
        nodes.append(payload)
    mixed = reliability_document_from_process(process, nodes)

    catalog = build_parameter_catalog(process, mixed, "day")
    ids = {item.parameter_id for item in catalog}

    assert "stage_lambda:storage_a" in ids
    assert "stage_weibull_beta:storage_a" not in ids
    assert "stage_weibull_eta:storage_a" not in ids
    assert "stage_weibull_beta:duty_b" in ids
    assert "stage_weibull_eta:storage_c" in ids
    assert "stage_lambda:duty_b" not in ids


# ---------------------------------------------------------------------------
# Candidate parameters really drive the simulation engine
# ---------------------------------------------------------------------------


def test_candidate_beta_and_eta_are_used_by_the_simulation_engine() -> None:
    process, reliability = _single_weibull_documents(beta=2.0, eta=100.0)
    catalog = build_parameter_catalog(process, reliability, "day")
    selected = resolve_selected_parameters(
        [
            OptimizationParameterValue(
                parameter_id="stage_weibull_beta:sub_storage",
                initial_value=3.0,
            ),
            OptimizationParameterValue(
                parameter_id="stage_weibull_eta:sub_storage",
                initial_value=80.0,
            ),
        ],
        catalog,
        simulation_unit="day",
    )
    candidate_process, candidate_reliability, _ = apply_parameters(
        process, reliability, selected
    )

    result = run_simulation(
        candidate_process,
        candidate_reliability,
        SimulationConfig(
            entity_count=2,
            simulation_end=60.0,
            random_seed=5,
            simulation_unit="day",
        ),
    )
    samples = [
        sample
        for sample in result.reliability_samples
        if sample.host_node_id == "sub_storage"
    ]
    assert samples
    assert all(sample.distribution == "weibull" for sample in samples)
    assert all(sample.beta == pytest.approx(3.0) for sample in samples)
    assert all(sample.eta == pytest.approx(80.0) for sample in samples)
    for sample in samples:
        expected = -math.expm1(
            -(((sample.cumulative_exposure / 80.0)) ** 3.0)
        )
        assert sample.step_failure_probability == pytest.approx(expected)


# ---------------------------------------------------------------------------
# Search strategy for beta / eta
# ---------------------------------------------------------------------------


def test_weibull_eta_phase_minimizes_eta_while_feasible() -> None:
    eta_id = "stage_weibull_eta:stage"
    search = AdaptiveNeighborhoodSearch(
        definitions=[_definition(eta_id, "stage_weibull_eta")],
        initial_values={eta_id: 100.0},
        targets=OptimizationTargets(overall_reliability_min=0.5),
        max_iterations=20,
    )

    search.observe(
        values={eta_id: 100.0},
        overall_reliability=0.9,
        readiness=0.9,
    )
    assert search.phase == "stage_weibull_eta"

    proposal = search.propose()
    assert proposal is not None
    assert proposal[eta_id] < 100.0

    accepted, _, met = search.observe(
        values=proposal,
        overall_reliability=0.8,
        readiness=0.9,
    )
    assert met is True
    assert accepted is True
    assert search.last_was_best is True
    assert search.best_parameter_values[eta_id] == pytest.approx(
        proposal[eta_id]
    )


def test_weibull_eta_is_clamped_above_zero() -> None:
    assert (
        clamp_parameter_value(-5.0, "stage_weibull_eta")
        == MIN_WEIBULL_PARAMETER
    )
    assert (
        clamp_parameter_value(0.0, "stage_weibull_eta")
        == MIN_WEIBULL_PARAMETER
    )
    assert (
        clamp_parameter_value(-5.0, "stage_weibull_beta")
        == MIN_WEIBULL_PARAMETER
    )


def test_beta_is_not_ranked_by_numeric_magnitude() -> None:
    beta_id = "stage_weibull_beta:stage"
    definitions = [_definition(beta_id, "stage_weibull_beta")]

    larger = parameter_objective({beta_id: 3.0}, definitions)
    smaller = parameter_objective({beta_id: 0.5}, definitions)

    # beta never drives the lexicographic parameter comparison.
    assert compare_parameter_objective(larger, smaller) == 0
    assert compare_parameter_objective(smaller, larger) == 0


def test_weibull_beta_phase_uses_metric_margin_not_magnitude() -> None:
    beta_id = "stage_weibull_beta:stage"
    search = AdaptiveNeighborhoodSearch(
        definitions=[_definition(beta_id, "stage_weibull_beta")],
        initial_values={beta_id: 1.0},
        targets=OptimizationTargets(overall_reliability_min=0.5),
        max_iterations=20,
    )

    search.observe(
        values={beta_id: 1.0},
        overall_reliability=0.9,
        readiness=0.9,
    )
    assert search.phase == "stage_weibull_beta"

    proposal = search.propose()
    assert proposal is not None
    assert proposal[beta_id] != pytest.approx(1.0)

    # A feasible beta that brings the metric closer to the target boundary is
    # accepted, regardless of whether it is numerically larger or smaller.
    accepted, _, met = search.observe(
        values=proposal,
        overall_reliability=0.7,
        readiness=0.9,
    )
    assert met is True
    assert accepted is True
    assert search.best_parameter_values[beta_id] == pytest.approx(
        proposal[beta_id]
    )

    # A feasible beta with a larger safety margin is rejected.
    accepted, _, met = search.observe(
        values={beta_id: 1.0},
        overall_reliability=0.95,
        readiness=0.9,
    )
    assert met is True
    assert accepted is False
    assert search.best_parameter_values[beta_id] == pytest.approx(
        proposal[beta_id]
    )


def test_weibull_beta_candidate_violating_target_is_rejected() -> None:
    beta_id = "stage_weibull_beta:stage"
    search = AdaptiveNeighborhoodSearch(
        definitions=[_definition(beta_id, "stage_weibull_beta")],
        initial_values={beta_id: 1.0},
        targets=OptimizationTargets(overall_reliability_min=0.5),
        max_iterations=20,
    )
    search.observe(
        values={beta_id: 1.0},
        overall_reliability=0.9,
        readiness=0.9,
    )
    proposal = search.propose()
    assert proposal is not None

    accepted, _, met = search.observe(
        values=proposal,
        overall_reliability=0.4,
        readiness=0.9,
    )
    assert met is False
    assert accepted is False
    assert search.best_parameter_values[beta_id] == pytest.approx(1.0)


def test_search_completes_with_weibull_parameters_and_keeps_them_positive() -> None:
    beta_id = "stage_weibull_beta:stage"
    eta_id = "stage_weibull_eta:stage"
    search = AdaptiveNeighborhoodSearch(
        definitions=[
            _definition(beta_id, "stage_weibull_beta"),
            _definition(eta_id, "stage_weibull_eta"),
        ],
        initial_values={beta_id: 1.0, eta_id: 100.0},
        targets=OptimizationTargets(overall_reliability_min=0.5),
        max_iterations=50,
    )

    values = {beta_id: 1.0, eta_id: 100.0}
    search.observe(values=values, overall_reliability=0.9, readiness=0.9)
    for _ in range(300):
        proposal = search.propose()
        if proposal is None:
            break
        assert proposal[beta_id] > 0
        assert proposal[eta_id] > 0
        # Keep every candidate feasible so the search reaches completion.
        search.observe(
            values=proposal,
            overall_reliability=0.9,
            readiness=0.9,
        )

    assert search.finished is True
    assert search.best_parameter_values[beta_id] > 0
    assert search.best_parameter_values[eta_id] > 0


# ---------------------------------------------------------------------------
# API integration: catalog, execution, persistence, apply
# ---------------------------------------------------------------------------


def _create_bound_weibull_process(client):
    spec = ProcessSpec.model_validate(
        _stage_process(
            block_name="阶段子流程",
            task_name="阶段任务",
            test_id="stage_test",
            repair_id="stage_repair",
            decision_id="stage_dec",
            end_id="stage_end",
            total_duration=30.0,
            task_duration=10.0,
            repair_recovers=True,
        )
    )
    process = client.post("/api/processes", json=spec.model_dump()).json()[
        "process"
    ]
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
                    "distribution": "weibull",
                    "beta": 2.0,
                    "eta": 100.0,
                    "eta_unit": "per_day",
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


def test_api_weibull_optimization_end_to_end(tmp_path: Path) -> None:
    with _client(tmp_path) as client:
        process = _create_bound_weibull_process(client)

        catalog_response = client.get(
            f"/api/processes/{process['process_id']}/optimization-parameters",
            params={"simulation_unit": "day"},
        )
        assert catalog_response.status_code == 200, catalog_response.text
        catalog = catalog_response.json()["parameters"]
        types = {item["parameter_type"] for item in catalog}
        ids = {item["parameter_id"] for item in catalog}
        assert "stage_weibull_beta" in types
        assert "stage_weibull_eta" in types
        assert "stage_weibull_beta:sub_storage" in ids
        assert "stage_weibull_eta:sub_storage" in ids
        assert "stage_lambda:sub_storage" not in ids

        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json={
                "process_version": process["version"],
                "entity_count": 4,
                "simulation_unit": "day",
                "base_seed": 42,
                "targets": {"overall_reliability_min": 0.0},
                "parameters": [
                    {
                        "parameter_id": "stage_weibull_beta:sub_storage",
                        "initial_value": 2.0,
                    },
                    {
                        "parameter_id": "stage_weibull_eta:sub_storage",
                        "initial_value": 100.0,
                    },
                ],
                "max_iterations": 3,
            },
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        result = _wait(client, job_id, timeout=30.0)

        assert result["status"] == "completed"
        initial = {
            item["parameter_id"]: item
            for item in result["initial_parameters"]
        }
        final = {
            item["parameter_id"]: item for item in result["final_parameters"]
        }
        assert initial[
            "stage_weibull_beta:sub_storage"
        ]["value"] == pytest.approx(2.0)
        assert initial[
            "stage_weibull_eta:sub_storage"
        ]["value"] == pytest.approx(100.0)
        assert final["stage_weibull_beta:sub_storage"]["value"] > 0
        assert final["stage_weibull_eta:sub_storage"]["value"] > 0
        assert final[
            "stage_weibull_beta:sub_storage"
        ]["parameter_type"] == "stage_weibull_beta"
        assert final[
            "stage_weibull_eta:sub_storage"
        ]["parameter_type"] == "stage_weibull_eta"

        job_dir = tmp_path / "optimizations" / job_id
        manifest = json.loads(
            (job_dir / "manifest.json").read_text(encoding="utf-8")
        )
        records = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted((job_dir / "iterations").glob("*.json"))
        ]
        assert records
        for record in records:
            assert record["random_seed"] == 42
            assert record["simulation_end"] == manifest["simulation_end"]
            record_ids = {
                item["parameter_id"] for item in record["parameters"]
            }
            assert "stage_weibull_beta:sub_storage" in record_ids
            assert "stage_weibull_eta:sub_storage" in record_ids
            for item in record["parameters"]:
                assert item["value"] > 0

        assert len(manifest["final_parameters"]) == 2
        assert all(
            item["value"] > 0
            for item in manifest["final_parameters"]
        )

        applied = client.post(
            f"/api/optimizations/{job_id}/apply",
            json={"confirm": True},
        )
        assert applied.status_code == 200, applied.text
        body = applied.json()
        assert body["reliability_created"] is True
        applied_types = {
            item["parameter_type"] for item in body["applied_parameters"]
        }
        assert applied_types == {
            "stage_weibull_beta",
            "stage_weibull_eta",
        }
