from __future__ import annotations

import json
from pathlib import Path

import pytest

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
)
from app.optimization.search import (
    MIN_LAMBDA,
    STOP_FEASIBLE_GRID_CANDIDATE,
    STOP_NO_FEASIBLE_SOLUTION,
    STOP_TARGETS_MET_SEARCH_COMPLETE,
    AdaptiveNeighborhoodSearch,
    clamp_parameter_value,
    compare_parameter_objective,
    order_parameter_definitions,
    parameter_objective,
)
from tests.test_optimization_api import (
    _client,
    _create_bound_process,
    _wait,
)
from tests.test_optimization_parameters import _documents


def _definition(
    parameter_id: str,
    parameter_type: str,
    node_name: str | None = None,
    order_index: int | None = None,
) -> OptimizationParameterDefinition:
    node_id = parameter_id.split(":", 1)[-1]
    return OptimizationParameterDefinition(
        parameter_id=parameter_id,
        parameter_type=parameter_type,
        node_id=node_id,
        node_name=node_name or node_id,
        source=(
            "process_ir"
            if parameter_type == "repair_duration"
            else "reliability_ir"
        ),
        order_index=order_index,
    )


def _search(
    definitions,
    initial_values,
    *,
    reliability_target=0.8,
    readiness_target=None,
):
    return AdaptiveNeighborhoodSearch(
        definitions=definitions,
        initial_values=initial_values,
        targets=OptimizationTargets(
            overall_reliability_min=reliability_target,
            readiness_min=readiness_target,
        ),
        max_iterations=20,
    )


def test_initial_feasible_can_continue_increasing_lambda() -> None:
    lambda_id = "stage_lambda:stage"
    search = _search(
        [_definition(lambda_id, "stage_lambda")],
        {lambda_id: 0.01},
    )

    accepted, _, met = search.observe(
        values={lambda_id: 0.01},
        overall_reliability=0.9,
        readiness=0.9,
    )
    assert met is True
    assert accepted is True
    assert search.last_was_best is True
    assert search.finished is False
    assert search.phase == "stage_lambda"

    proposal = search.propose()
    assert proposal is not None
    assert proposal[lambda_id] > 0.01
    assert set(proposal) == {lambda_id}

    accepted, _, met = search.observe(
        values=proposal,
        overall_reliability=0.85,
        readiness=0.9,
    )
    assert met is True
    assert accepted is True
    assert search.last_was_best is True
    assert search.best_parameter_values[lambda_id] == pytest.approx(
        proposal[lambda_id]
    )


def test_lambda_increase_is_rolled_back_when_target_fails() -> None:
    lambda_id = "stage_lambda:stage"
    search = _search(
        [_definition(lambda_id, "stage_lambda")],
        {lambda_id: 0.01},
    )
    search.observe(
        values={lambda_id: 0.01},
        overall_reliability=0.9,
        readiness=0.9,
    )
    proposal = search.propose()
    assert proposal is not None

    accepted, _, met = search.observe(
        values=proposal,
        overall_reliability=0.7,
        readiness=0.9,
    )

    assert met is False
    assert accepted is False
    assert search.last_was_best is False
    assert search.best_parameter_values[lambda_id] == pytest.approx(0.01)
    assert search.feasible is True


def test_infeasible_search_proposes_joint_lambda_grid_and_stops_when_feasible() -> None:
    storage = "stage_lambda:storage"
    duty = "stage_lambda:duty"
    search = _search(
        [_definition(storage, "stage_lambda"), _definition(duty, "stage_lambda")],
        {storage: 0.008, duty: 0.024},
        reliability_target=0.8,
        readiness_target=0.8,
    )
    search.observe(
        values={storage: 0.008, duty: 0.024},
        overall_reliability=0.5,
        readiness=0.5,
    )

    proposal = search.propose()
    assert proposal == {storage: 0.007, duty: 0.021}
    assert search.phase == "feasibility"

    search.observe(values=proposal, overall_reliability=0.9, readiness=0.9)
    assert search.feasible is True
    assert search.current_values == proposal
    assert search.finished is True
    assert search.stop_reason == STOP_FEASIBLE_GRID_CANDIDATE
    assert all(value > 0 for value in search.current_values.values())


def test_lambda_grid_reaches_zero_in_both_dimensions_when_only_zero_is_feasible() -> None:
    storage = "stage_lambda:storage"
    duty = "stage_lambda:duty"
    search = _search(
        [_definition(storage, "stage_lambda"), _definition(duty, "stage_lambda")],
        {storage: 0.008, duty: 0.024},
        reliability_target=0.8,
        readiness_target=0.8,
    )
    search.observe(
        values={storage: 0.008, duty: 0.024},
        overall_reliability=0.5,
        readiness=0.5,
    )

    proposals = []
    proposal = search.propose()
    while proposal is not None:
        proposals.append(proposal)
        at_zero = proposal[storage] == 0 and proposal[duty] == 0
        metric = 1.0 if at_zero else 0.5
        search.observe(
            values=proposal,
            overall_reliability=metric,
            readiness=metric,
        )
        proposal = search.propose()

    assert proposals[0] == {storage: 0.007, duty: 0.021}
    assert proposals[-1] == {storage: 0.0, duty: 0.0}
    assert len(proposals) == 8
    assert search.feasible is True
    assert search.current_values == {storage: 0.0, duty: 0.0}
    assert search.finished is True
    assert search.stop_reason == STOP_FEASIBLE_GRID_CANDIDATE


def test_lambda_has_priority_over_repair_and_detection() -> None:
    definitions = [
        _definition("stage_lambda:stage", "stage_lambda"),
        _definition("repair_duration:repair", "repair_duration"),
        _definition("detection_rate:test", "detection_rate"),
    ]
    better_lambda = parameter_objective(
        {
            "stage_lambda:stage": 0.0012,
            "repair_duration:repair": 8.0,
            "detection_rate:test": 0.8,
        },
        definitions,
    )
    worse_lambda_better_other = parameter_objective(
        {
            "stage_lambda:stage": 0.0010,
            "repair_duration:repair": 10.0,
            "detection_rate:test": 0.9,
        },
        definitions,
    )

    assert compare_parameter_objective(
        better_lambda, worse_lambda_better_other
    ) == 1
    assert compare_parameter_objective(
        worse_lambda_better_other, better_lambda
    ) == -1


def test_repair_has_priority_over_detection() -> None:
    definitions = [
        _definition("stage_lambda:stage", "stage_lambda"),
        _definition("repair_duration:repair", "repair_duration"),
        _definition("detection_rate:test", "detection_rate"),
    ]
    longer_repair = parameter_objective(
        {
            "stage_lambda:stage": 0.001,
            "repair_duration:repair": 10.0,
            "detection_rate:test": 0.95,
        },
        definitions,
    )
    lower_detection = parameter_objective(
        {
            "stage_lambda:stage": 0.001,
            "repair_duration:repair": 9.0,
            "detection_rate:test": 0.55,
        },
        definitions,
    )

    assert compare_parameter_objective(
        longer_repair, lower_detection
    ) == 1
    assert compare_parameter_objective(
        lower_detection, longer_repair
    ) == -1


def test_two_lambdas_are_not_compared_by_sum() -> None:
    definitions = [
        _definition("stage_lambda:stage_a", "stage_lambda"),
        _definition("stage_lambda:stage_b", "stage_lambda"),
        _definition("repair_duration:repair", "repair_duration"),
        _definition("detection_rate:test", "detection_rate"),
    ]
    higher_first_lambda = parameter_objective(
        {
            "stage_lambda:stage_a": 0.0020,
            "stage_lambda:stage_b": 0.0010,
            "repair_duration:repair": 1.0,
            "detection_rate:test": 1.0,
        },
        definitions,
    )
    higher_sum = parameter_objective(
        {
            "stage_lambda:stage_a": 0.0015,
            "stage_lambda:stage_b": 0.0016,
            "repair_duration:repair": 10.0,
            "detection_rate:test": 0.0,
        },
        definitions,
    )

    assert (
        higher_first_lambda.entries[0].value
        + higher_first_lambda.entries[1].value
        < higher_sum.entries[0].value + higher_sum.entries[1].value
    )
    assert compare_parameter_objective(higher_first_lambda, higher_sum) == 1
    assert compare_parameter_objective(higher_sum, higher_first_lambda) == -1


def test_two_repairs_are_compared_individually_not_by_sum() -> None:
    definitions = [
        _definition("repair_duration:repair_a", "repair_duration"),
        _definition("repair_duration:repair_b", "repair_duration"),
        _definition("detection_rate:test", "detection_rate"),
    ]
    higher_first_repair = parameter_objective(
        {
            "repair_duration:repair_a": 10.0,
            "repair_duration:repair_b": 1.0,
            "detection_rate:test": 1.0,
        },
        definitions,
    )
    higher_sum_repair = parameter_objective(
        {
            "repair_duration:repair_a": 9.0,
            "repair_duration:repair_b": 100.0,
            "detection_rate:test": 0.0,
        },
        definitions,
    )

    assert sum(
        entry.value for entry in higher_first_repair.entries[:2]
    ) < sum(entry.value for entry in higher_sum_repair.entries[:2])
    assert compare_parameter_objective(
        higher_first_repair, higher_sum_repair
    ) == 1


def test_two_detection_rates_are_compared_individually_not_by_sum() -> None:
    definitions = [
        _definition("stage_lambda:stage", "stage_lambda"),
        _definition("repair_duration:repair", "repair_duration"),
        _definition("detection_rate:test_a", "detection_rate"),
        _definition("detection_rate:test_b", "detection_rate"),
    ]
    lower_first_detection = parameter_objective(
        {
            "stage_lambda:stage": 0.001,
            "repair_duration:repair": 5.0,
            "detection_rate:test_a": 0.5,
            "detection_rate:test_b": 0.9,
        },
        definitions,
    )
    lower_sum_detection = parameter_objective(
        {
            "stage_lambda:stage": 0.001,
            "repair_duration:repair": 5.0,
            "detection_rate:test_a": 0.6,
            "detection_rate:test_b": 0.1,
        },
        definitions,
    )

    assert (
        lower_first_detection.entries[2].value
        + lower_first_detection.entries[3].value
        > lower_sum_detection.entries[2].value
        + lower_sum_detection.entries[3].value
    )
    assert compare_parameter_objective(
        lower_first_detection, lower_sum_detection
    ) == 1
    assert compare_parameter_objective(
        lower_sum_detection, lower_first_detection
    ) == -1


def test_catalog_assigns_stable_parameter_order_indexes() -> None:
    process, reliability = _documents()
    catalog = build_parameter_catalog(process, reliability, "day")

    indexes = [item.order_index for item in catalog]
    assert all(index is not None for index in indexes)
    assert indexes == sorted(indexes)
    assert len(set(indexes)) == len(indexes)


def test_parameter_order_is_stable_and_type_grouped() -> None:
    definitions = [
        _definition("detection_rate:test_b", "detection_rate"),
        _definition("stage_lambda:stage_b", "stage_lambda"),
        _definition("repair_duration:repair_b", "repair_duration"),
        _definition("stage_lambda:stage_a", "stage_lambda"),
        _definition("detection_rate:test_a", "detection_rate"),
        _definition("repair_duration:repair_a", "repair_duration"),
    ]

    ordered = order_parameter_definitions(definitions)

    assert [item.parameter_id for item in ordered] == [
        "stage_lambda:stage_a",
        "stage_lambda:stage_b",
        "repair_duration:repair_a",
        "repair_duration:repair_b",
        "detection_rate:test_a",
        "detection_rate:test_b",
    ]


def test_project_catalog_order_is_preserved_within_parameter_type() -> None:
    definitions = [
        _definition(
            "stage_lambda:sub_duty",
            "stage_lambda",
            order_index=1,
        ),
        _definition(
            "stage_lambda:sub_storage",
            "stage_lambda",
            order_index=0,
        ),
        _definition(
            "repair_duration:repair_duty",
            "repair_duration",
            order_index=3,
        ),
        _definition(
            "repair_duration:repair_storage",
            "repair_duration",
            order_index=2,
        ),
    ]

    ordered = order_parameter_definitions(definitions)

    assert [item.parameter_id for item in ordered] == [
        "stage_lambda:sub_storage",
        "stage_lambda:sub_duty",
        "repair_duration:repair_storage",
        "repair_duration:repair_duty",
    ]


def test_second_lambda_optimization_keeps_first_lambda_fixed() -> None:
    first_lambda = "stage_lambda:stage_a"
    second_lambda = "stage_lambda:stage_b"
    search = _search(
        [
            _definition(second_lambda, "stage_lambda"),
            _definition(first_lambda, "stage_lambda"),
        ],
        {first_lambda: 0.01, second_lambda: 0.01},
    )
    search.observe(
        values={first_lambda: 0.01, second_lambda: 0.01},
        overall_reliability=0.9,
        readiness=0.9,
    )
    assert search.current_parameter_id == first_lambda

    first_lambda_at_second_phase = None
    saw_second_phase = False
    for _ in range(200):
        proposal = search.propose()
        if proposal is None:
            break
        if search.current_parameter_id == second_lambda:
            saw_second_phase = True
            if first_lambda_at_second_phase is None:
                first_lambda_at_second_phase = search.best_parameter_values[
                    first_lambda
                ]
            assert proposal[first_lambda] == pytest.approx(
                first_lambda_at_second_phase
            )
        reliability = 0.9 - 10.0 * (
            proposal[first_lambda] - 0.01
        )
        search.observe(
            values=proposal,
            overall_reliability=reliability,
            readiness=0.9,
        )
        if saw_second_phase:
            assert search.best_parameter_values[
                first_lambda
            ] == pytest.approx(first_lambda_at_second_phase)
        if search.finished:
            break

    assert saw_second_phase is True
    assert first_lambda_at_second_phase is not None
    assert search.best_parameter_values[second_lambda] > 0.01


def test_single_selected_parameter_changes_only_that_parameter() -> None:
    lambda_id = "stage_lambda:stage"
    repair_id = "repair_duration:repair"
    search = _search(
        [
            _definition(lambda_id, "stage_lambda"),
            _definition(repair_id, "repair_duration"),
        ],
        {lambda_id: 0.01, repair_id: 5.0},
    )
    search.observe(
        values={lambda_id: 0.01, repair_id: 5.0},
        overall_reliability=0.9,
        readiness=0.9,
    )

    proposal = search.propose()
    assert proposal is not None
    assert proposal[lambda_id] > 0.01
    assert proposal[repair_id] == pytest.approx(5.0)


def test_unselected_parameters_keep_initial_values() -> None:
    from tests.test_time_semantics import _docs
    process, reliability = _docs()
    catalog = build_parameter_catalog(process, reliability, "day")
    selected = resolve_selected_parameters(
        [
            OptimizationParameterValue(
                parameter_id="stage_lambda:sub_storage",
                initial_value=0.02,
            ),
            OptimizationParameterValue(parameter_id="stage_lambda:sub_duty", initial_value=0.01),
        ],
        catalog,
        simulation_unit="day",
    )

    _, candidate_reliability, changed = apply_parameters(
        process, reliability, selected
    )

    assert changed is False
    detection = next(
        item
        for item in candidate_reliability.nodes
        if item.node_id == "storage_test"
    )
    assert detection.detection_rate == pytest.approx(1.0)
    assert next(item for item in candidate_reliability.nodes if item.node_id == "sub_storage").lambda_per_day == pytest.approx(0.02)
    stage = next(node for node in process.nodes if node.id == "sub_storage")
    assert stage.subflow.total_duration == 30


def test_initial_lambda_must_be_positive_and_repair_is_not_optimized() -> None:
    process, reliability = _documents()
    catalog = build_parameter_catalog(process, reliability, "day")

    with pytest.raises(OptimizationParameterError):
        resolve_selected_parameters(
            [
                OptimizationParameterValue(
                    parameter_id="stage_lambda:sub_storage",
                    initial_value=0,
                )
            ],
            catalog,
            simulation_unit="day",
        )

    with pytest.raises(OptimizationParameterError) as exc:
        resolve_selected_parameters(
            [OptimizationParameterValue(parameter_id="repair_duration:stage_repair", initial_value=0)],
            catalog, simulation_unit="day",
        )
    assert exc.value.code == "unknown_optimization_parameter"

    assert clamp_parameter_value(-1, "stage_lambda") == MIN_LAMBDA
    assert clamp_parameter_value(0, "stage_lambda") == MIN_LAMBDA


def test_detection_rate_stays_inside_unit_interval() -> None:
    assert clamp_parameter_value(-1.0, "detection_rate") == 0.0
    assert clamp_parameter_value(0.0, "detection_rate") == 0.0
    assert clamp_parameter_value(0.5, "detection_rate") == 0.5
    assert clamp_parameter_value(1.0, "detection_rate") == 1.0
    assert clamp_parameter_value(2.0, "detection_rate") == 1.0


def test_no_feasible_solution_is_reported_without_success() -> None:
    lambda_id = "stage_lambda:stage"
    search = _search(
        [_definition(lambda_id, "stage_lambda")],
        {lambda_id: 0.01},
        reliability_target=0.99,
    )
    search.observe(
        values={lambda_id: 0.01},
        overall_reliability=0.1,
        readiness=0.1,
    )

    for _ in range(100):
        proposal = search.propose()
        if proposal is None:
            break
        search.observe(
            values=proposal,
            overall_reliability=0.1,
            readiness=0.1,
        )

    assert search.finished is True
    assert search.feasible is False
    assert search.stop_reason == STOP_NO_FEASIBLE_SOLUTION
    assert search.last_was_best is False


def test_search_completion_is_reported_only_after_precision_sweep() -> None:
    lambda_id = "stage_lambda:stage"
    search = _search(
        [_definition(lambda_id, "stage_lambda")],
        {lambda_id: 0.01},
        reliability_target=0.8,
    )

    def reliability_for(value: float) -> float:
        return 0.9 - 10.0 * (value - 0.01)

    search.observe(
        values={lambda_id: 0.01},
        overall_reliability=reliability_for(0.01),
        readiness=0.9,
    )
    for _ in range(200):
        proposal = search.propose()
        if proposal is None:
            break
        search.observe(
            values=proposal,
            overall_reliability=reliability_for(proposal[lambda_id]),
            readiness=0.9,
        )

    assert search.finished is True
    assert search.feasible is True
    assert search.stop_reason == STOP_TARGETS_MET_SEARCH_COMPLETE
    assert search.best_parameter_values[lambda_id] > 0.01


def test_budget_exhaustion_does_not_claim_complete_optimal_search(
    tmp_path: Path,
) -> None:
    with _client(tmp_path) as client:
        process = _create_bound_process(client)
        response = client.post(
            f"/api/processes/{process['process_id']}/optimizations",
            json={
                "process_version": process["version"],
                "entity_count": 4,
                "simulation_unit": "day",
                "base_seed": 77,
                "targets": {"overall_reliability_min": 1.0},
                "parameters": [
                    {
                        "parameter_id": "stage_lambda:sub_storage",
                        "initial_value": 0.5,
                    }, {"parameter_id": "stage_lambda:sub_duty", "initial_value": 0.5}
                ],
                "max_iterations": 2,
            },
        )
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        result = _wait(client, job_id, timeout=20.0)

        assert result["status"] == "completed"
        assert result["stop_reason"] == "search_budget_exhausted"
        assert result["search_completed"] is False
        assert result["targets_met"] is False
        assert result["completed_iterations"] == 2
        assert result["initial_parameters"][0]["value"] == pytest.approx(0.5)
        assert result["final_parameters"][0]["value"] > 0

        job_dir = tmp_path / "optimizations" / job_id
        manifest = json.loads(
            (job_dir / "manifest.json").read_text(encoding="utf-8")
        )
        records = manifest["iterations"]
        assert len(records) == 2
        for record in records:
            assert record["sample_count"] == 1
            assert record["parameters"]
