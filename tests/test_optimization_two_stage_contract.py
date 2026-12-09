import json
import pytest

from app.optimization.models import OptimizationParameterValue
from app.optimization.parameters import (
    OptimizationParameterError,
    apply_parameters,
    build_parameter_catalog,
    resolve_selected_parameters,
)
from tests.test_time_semantics import _docs
from tests.test_time_semantics import _equipment_support_spec, _equipment_reliability
from tests.test_optimization_api import _client, _wait
from tests.helpers import document_from_spec
from app.domain.process_ir import ProcessSpec


def test_catalog_and_candidate_use_only_both_stage_lambdas():
    process, reliability = _docs()
    catalog = build_parameter_catalog(process, reliability, "day")
    assert {item.parameter_id for item in catalog} == {
        "stage_lambda:sub_storage", "stage_lambda:sub_duty"
    }
    values = [
        OptimizationParameterValue(parameter_id="stage_lambda:sub_storage", initial_value=0.02),
        OptimizationParameterValue(parameter_id="stage_lambda:sub_duty", initial_value=0.03),
    ]
    selected = resolve_selected_parameters(values, catalog, simulation_unit="day")
    candidate_process, candidate, changed = apply_parameters(process, reliability, selected)
    configs = {item.node_id: item for item in candidate.nodes}
    assert not changed
    assert candidate_process.content_hash == process.content_hash
    assert configs["sub_storage"].lambda_per_day == pytest.approx(0.02)
    assert configs["sub_duty"].lambda_per_day == pytest.approx(0.03)
    assert configs["storage_test"].detection_rate == 1.0


def test_selecting_only_one_stage_is_rejected():
    process, reliability = _docs()
    catalog = build_parameter_catalog(process, reliability, "day")
    values = [OptimizationParameterValue(parameter_id="stage_lambda:sub_storage", initial_value=0.02)]
    with pytest.raises(OptimizationParameterError) as exc:
        resolve_selected_parameters(values, catalog, simulation_unit="day")
    assert exc.value.code == "fixed_optimization_parameters_required"


@pytest.mark.parametrize("weibull_nodes", [("sub_storage",), ("sub_storage", "sub_duty")])
def test_weibull_stage_parameters_are_discovered_and_applied(weibull_nodes):
    process, reliability = _docs()
    for config in reliability.nodes:
        if config.node_id in weibull_nodes:
            config.distribution = "weibull"
            config.lambda_per_day = None
            config.beta = 2.0
            config.eta = 100.0
            config.eta_unit = "per_day"
    catalog = build_parameter_catalog(process, reliability, "day")
    for node_id in weibull_nodes:
        assert {f"stage_weibull_beta:{node_id}", f"stage_weibull_eta:{node_id}"} <= {item.parameter_id for item in catalog}
    values = [OptimizationParameterValue(parameter_id=item.parameter_id, initial_value=item.current_value) for item in catalog]
    selected = resolve_selected_parameters(values, catalog, simulation_unit="day")
    _, candidate, changed = apply_parameters(process, reliability, selected)
    assert not changed
    for config in candidate.nodes:
        if config.node_id in weibull_nodes:
            assert config.beta == 2.0 and config.eta == 100.0


@pytest.mark.parametrize("duty_weibull", [False, True])
def test_api_saves_multiple_samples_and_applies_stage_parameters(tmp_path, duty_weibull):
    with _client(tmp_path) as client:
        created = client.post("/api/processes", json=_equipment_support_spec())
        assert created.status_code == 201, created.text
        process = created.json()["process"]
        document = document_from_spec(ProcessSpec.model_validate(_equipment_support_spec()))
        reliability = _equipment_reliability(document)
        if duty_weibull:
            duty = next(item for item in reliability.nodes if item.node_id == "sub_duty")
            duty.distribution = "weibull"
            duty.lambda_per_day = None
            duty.beta, duty.eta, duty.eta_unit = 2.0, 100.0, "per_day"
        saved = client.put(
            f"/api/processes/{process['process_id']}/reliability",
            json={"process_version": process["version"], "process_hash": process["content_hash"],
                  "nodes": [node.model_dump(mode="json", by_alias=True) for node in reliability.nodes]},
        )
        assert saved.status_code == 200, saved.text
        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json={"process_version": process["version"], "entity_count": 3,
                  "targets": {"overall_reliability_min": 0.0},
                  "parameters": [
                      {"parameter_id": "stage_lambda:sub_storage", "initial_value": 0.02},
                      *([{"parameter_id": "stage_weibull_beta:sub_duty", "initial_value": 2.5},
                         {"parameter_id": "stage_weibull_eta:sub_duty", "initial_value": 90.0}]
                        if duty_weibull else [{"parameter_id": "stage_lambda:sub_duty", "initial_value": 0.03}]),
                  ], "samples_per_candidate": 3, "max_iterations": 1},
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        result = _wait(client, job_id)
        assert result["status"] == "completed", result
        record = json.loads((tmp_path / "optimizations" / job_id / "iterations" / "001.json").read_text(encoding="utf-8"))
        assert record["sample_count"] == 3
        assert len({sample["random_seed"] for sample in record["samples"]}) == 3
        assert record["overall_reliability"] == pytest.approx(
            sum(sample["overall_reliability"] for sample in record["samples"]) / 3
        )
        assert len(record["parameters"]) == (3 if duty_weibull else 2)
        assert client.post(f"/api/optimizations/{job_id}/apply", json={"confirm": False}).status_code == 422
        applied = client.post(f"/api/optimizations/{job_id}/apply", json={"confirm": True})
        assert applied.status_code == 200, applied.text
        assert applied.json()["reliability_created"] is True
