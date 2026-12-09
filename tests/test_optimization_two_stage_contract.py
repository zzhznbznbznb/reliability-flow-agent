import pytest

from app.optimization.models import OptimizationParameterValue
from app.optimization.parameters import (
    OptimizationParameterError,
    apply_parameters,
    build_parameter_catalog,
    resolve_selected_parameters,
)
from tests.test_time_semantics import _docs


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
