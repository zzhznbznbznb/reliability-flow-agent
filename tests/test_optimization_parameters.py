from __future__ import annotations

import pytest

from app.domain.process_ir import ProcessSpec
from app.optimization.models import OptimizationParameterValue
from app.optimization.parameters import (
    OptimizationParameterError,
    apply_parameters,
    build_parameter_catalog,
    resolve_selected_parameters,
)
from app.optimization.search import (
    AdaptiveNeighborhoodSearch,
    score_metrics,
    targets_met,
)
from app.optimization.models import OptimizationTargets
from tests.helpers import document_from_spec, reliability_document_from_process
from tests.test_stage_total_duration import _stage_process


def _documents():
    process = document_from_spec(
        ProcessSpec.model_validate(
            _stage_process(
                block_name="阶段子流程",
                task_name="阶段任务",
                test_id="stage_test",
                repair_id="stage_repair",
                decision_id="stage_dec",
                end_id="stage_end",
                total_duration=30,
                task_duration=10,
            )
        )
    )
    reliability = reliability_document_from_process(
        process,
        [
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
    )
    return process, reliability


def test_catalog_keeps_nodes_separate_and_excludes_stage_total() -> None:
    process, reliability = _documents()
    catalog = build_parameter_catalog(process, reliability, "day")
    ids = [item.parameter_id for item in catalog]
    assert "stage_lambda:sub_storage" in ids
    assert "detection_rate:stage_test" in ids
    assert "repair_duration:stage_repair" in ids
    assert not any("total_duration" in item for item in ids)


def test_unselected_parameters_and_process_hash_are_unchanged_for_lambda() -> None:
    process, reliability = _documents()
    catalog = build_parameter_catalog(process, reliability, "day")
    selected = resolve_selected_parameters(
        [
            OptimizationParameterValue(
                parameter_id="stage_lambda:sub_storage",
                initial_value=0.02,
            )
        ],
        catalog,
        simulation_unit="day",
    )
    candidate_process, candidate_reliability, changed = apply_parameters(
        process, reliability, selected
    )
    assert changed is False
    assert candidate_process.content_hash == process.content_hash
    assert candidate_reliability.nodes[0].lambda_per_day == 0.02
    test_config = next(
        item
        for item in candidate_reliability.nodes
        if item.node_id == "stage_test"
    )
    assert test_config.detection_rate == 0.8
    stage_node = next(node for node in process.nodes if node.id == "sub_storage")
    assert stage_node.subflow.total_duration == 30


def test_repair_duration_changes_process_hash_and_keeps_other_parameters() -> None:
    process, reliability = _documents()
    catalog = build_parameter_catalog(process, reliability, "day")
    selected = resolve_selected_parameters(
        [
            OptimizationParameterValue(
                parameter_id="repair_duration:stage_repair",
                initial_value=0.5,
            )
        ],
        catalog,
        simulation_unit="day",
    )
    candidate_process, candidate_reliability, changed = apply_parameters(
        process, reliability, selected
    )
    assert changed is True
    assert candidate_process.content_hash != process.content_hash
    assert candidate_reliability.process_hash == candidate_process.content_hash
    stage_node = next(
        node for node in candidate_process.nodes if node.id == "sub_storage"
    )
    node = next(
        node
        for node in stage_node.subflow.nodes
        if node.id == "stage_repair"
    )
    assert node.duration == 0.5
    assert candidate_reliability.nodes[0].lambda_per_day == 0.01


def test_unknown_or_missing_parameter_is_rejected() -> None:
    process, reliability = _documents()
    catalog = build_parameter_catalog(process, reliability, "day")
    with pytest.raises(OptimizationParameterError):
        resolve_selected_parameters(
            [
                OptimizationParameterValue(
                    parameter_id="stage_lambda:unknown",
                    initial_value=0.1,
                )
            ],
            catalog,
            simulation_unit="day",
        )


def test_target_score_uses_absolute_gaps_and_only_configured_targets() -> None:
    both = score_metrics(
        overall_reliability=0.7,
        readiness=0.9,
        targets=OptimizationTargets(
            overall_reliability_min=0.8,
            readiness_min=0.8,
        ),
    )
    assert both.unmet_count == 1
    assert both.max_gap == pytest.approx(0.1)
    assert both.sum_gap == pytest.approx(0.1)

    only_reliability = score_metrics(
        overall_reliability=0.7,
        readiness=0.9,
        targets=OptimizationTargets(overall_reliability_min=0.8),
    )
    assert only_reliability.unmet_count == 1
    assert only_reliability.max_gap == pytest.approx(0.1)
    assert not targets_met(
        overall_reliability=0.7,
        readiness=0.9,
        targets=OptimizationTargets(overall_reliability_min=0.8),
    )


def test_search_does_not_repeat_initial_parameter_vector() -> None:
    process, reliability = _documents()
    catalog = build_parameter_catalog(process, reliability, "day")
    selected = resolve_selected_parameters(
        [
            OptimizationParameterValue(
                parameter_id="stage_lambda:sub_storage",
                initial_value=0.01,
            ),
            OptimizationParameterValue(
                parameter_id="detection_rate:stage_test",
                initial_value=0.8,
            ),
        ],
        catalog,
        simulation_unit="day",
    )
    definitions = [
        next(item for item in catalog if item.parameter_id == item2.parameter_id)
        for item2 in selected
    ]
    search = AdaptiveNeighborhoodSearch(
        definitions=definitions,
        initial_values={item.parameter_id: item.value for item in selected},
        targets=OptimizationTargets(overall_reliability_min=1.0),
        max_iterations=5,
    )
    search.observe(
        values={item.parameter_id: item.value for item in selected},
        overall_reliability=0.1,
        readiness=0.5,
    )
    proposed = search.propose()
    assert proposed is not None
    assert proposed != {item.parameter_id: item.value for item in selected}
    assert len(proposed) == 2
