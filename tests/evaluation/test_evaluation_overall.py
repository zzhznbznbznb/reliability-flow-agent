from __future__ import annotations

import math
from copy import deepcopy

from app.evaluation.evaluator import evaluate_simulation
from app.evaluation.models import EvaluationConfig, EvaluationTargets
from app.simulation.models import FailureRecord
from tests.evaluation.helpers import (
    STATUS_CATALOG,
    completed_entity,
    entity,
    ev,
    failed_repaired_entity,
    make_process,
    make_reliability,
    make_result,
    sample,
)


def _extract_warning_codes(evaluation) -> set[str]:
    return {warning.code for warning in evaluation.warnings}


def test_all_entities_complete_good_and_no_failure() -> None:
    process = make_process(
        status_catalog=STATUS_CATALOG, status_on_enter="operational"
    )
    reliability = make_reliability(process, lam=0.1)
    entities = [
        completed_entity("e1", seq_base=0),
        completed_entity("e2", seq_base=20),
    ]
    samples = [
        sample("e1", lam=0.1, exposure=1.0),
        sample("e2", lam=0.1, exposure=1.0),
    ]
    evaluation = evaluate_simulation(
        process, reliability, make_result(process, reliability, entities, samples)
    )
    overall = evaluation.overall
    assert overall.overall_reliability == 1.0
    assert overall.ever_failed_entity_count == 0
    assert overall.good_end_count == 2
    assert overall.bad_end_count == 0
    assert overall.unknown_end_count == 0
    assert overall.availability_evaluable is True
    assert overall.end_availability == 1.0
    assert overall.observed_good_end_fraction == 1.0
    assert overall.total_failure_count == 0
    assert overall.failure_counter_consistent is True
    assert evaluation.target_status == "not_configured"


def test_one_failure_with_repair_keeps_ever_failed_but_restores_availability() -> None:
    process = make_process(
        status_catalog=STATUS_CATALOG, status_on_enter="operational"
    )
    reliability = make_reliability(process, lam=0.1)
    entities = [
        failed_repaired_entity("e1", seq_base=0),
        completed_entity("e2", seq_base=30),
    ]
    samples = [
        sample("e1", lam=0.1, exposure=1.0, failure=True, random_value=0.9),
        sample("e2", lam=0.1, exposure=1.0),
    ]
    evaluation = evaluate_simulation(
        process, reliability, make_result(process, reliability, entities, samples)
    )
    overall = evaluation.overall
    assert overall.overall_reliability == 0.5
    assert overall.ever_failed_entity_count == 1
    assert overall.good_end_count == 2
    assert overall.end_availability == 1.0
    assert overall.currently_failed_entity_count == 0
    assert overall.total_repair_count == 1
    assert overall.repair_completed_count == 1
    assert overall.repair_in_progress_count == 0
    failed = next(item for item in evaluation.entities if item.entity_id == "e1")
    assert failed.ever_failed is True
    assert failed.failure_count == 1
    assert failed.repair_count == 1
    work = next(item for item in evaluation.nodes if item.node_id == "work")
    assert work.failure_count == 1
    assert work.sample_count == 2
    assert work.empirical_failure_frequency == 0.5


def test_multiple_failures_on_one_entity_count_once_in_r_e() -> None:
    process = make_process(status_catalog=STATUS_CATALOG, status_on_enter="operational")
    reliability = make_reliability(process, lam=0.1)
    history_entity = entity(
        "e1",
        final_node_id="work",
        status="operational",
        currently_failed=True,
        completed=False,
        failure_count=2,
        ever_failed=True,
        node_visits={"start": 1, "work": 2},
        history=[
            ev(0, 0, "node_entered", "e1", "start"),
            ev(1, 0, "node_completed", "e1", "start", {"elapsed": 0}),
            ev(2, 0, "node_entered", "e1", "work"),
            ev(3, 1, "reliability_sample", "e1", "work", {"exposure_time": 1.0, "failure_occurred": True}),
            ev(4, 1, "reliability_failure", "e1", "work"),
            ev(5, 1, "node_entered", "e1", "work"),
            ev(6, 2, "reliability_sample", "e1", "work", {"exposure_time": 1.0, "failure_occurred": True}),
            ev(7, 2, "reliability_failure", "e1", "work"),
        ],
        node_elapsed_time=1.0,
    )
    samples = [
        sample("e1", exposure=1.0, failure=True),
        sample("e1", exposure=1.0, failure=True),
    ]
    evaluation = evaluate_simulation(
        process, reliability, make_result(process, reliability, [history_entity], samples)
    )
    assert evaluation.overall.overall_reliability == 0.0
    assert evaluation.overall.ever_failed_entity_count == 1
    assert evaluation.overall.total_failure_count == 2
    assert evaluation.overall.mean_failure_count_per_entity == 2.0
    assert evaluation.overall.end_availability == 1.0
    assert evaluation.overall.end_available_count == 1
    assert evaluation.overall.end_unavailable_count == 0
    assert evaluation.overall.end_failed_count == 0


def test_flow_end_status_diagnostics_do_not_drive_end_availability() -> None:
    process = make_process(status_catalog=STATUS_CATALOG, status_on_enter="operational")
    reliability = make_reliability(process, lam=0.0)
    entities = [
        completed_entity("e1", seq_base=0, status="operational"),
        completed_entity("e2", seq_base=20, status="retired"),
        completed_entity("e3", seq_base=40, status=None),
    ]
    evaluation = evaluate_simulation(
        process,
        reliability,
        make_result(process, reliability, entities, []),
        targets=EvaluationTargets(end_availability_min=0.9),
    )
    overall = evaluation.overall
    assert overall.good_end_count == 1
    assert overall.bad_end_count == 1
    assert overall.unknown_end_count == 1
    assert overall.availability_evaluable is True
    assert overall.end_availability == 1.0
    assert overall.end_available_count == 3
    assert overall.end_unavailable_count == 0
    assert overall.end_availability_basis == "simulation_end_snapshot"
    assert overall.observed_good_end_fraction == 1 / 3
    assert overall.good_end_count + overall.bad_end_count + overall.unknown_end_count == 3
    assert "unknown_end_state" in _extract_warning_codes(evaluation)
    assert "availability_unevaluable" not in _extract_warning_codes(evaluation)
    availability_target = next(
        item for item in evaluation.targets if item.metric == "end_availability"
    )
    assert availability_target.status == "achieved"
    assert availability_target.actual == 1.0


def test_failure_counter_mismatch_keeps_sample_metric_and_warns() -> None:
    process = make_process(status_catalog=STATUS_CATALOG, status_on_enter="operational")
    reliability = make_reliability(process, lam=0.1)
    failed = failed_repaired_entity("e1", seq_base=0)
    failed.failure_count = 3
    samples = [sample("e1", lam=0.1, exposure=1.0, failure=True)]
    evaluation = evaluate_simulation(
        process, reliability, make_result(process, reliability, [failed], samples)
    )
    assert evaluation.overall.total_failure_count == 1
    assert evaluation.overall.runtime_failure_counter_total == 3
    assert evaluation.overall.failure_counter_consistent is False
    assert "failure_counter_mismatch" in _extract_warning_codes(evaluation)


def test_repair_counter_mismatch_and_repeated_repair_started() -> None:
    process = make_process(status_catalog=STATUS_CATALOG, status_on_enter="operational")
    reliability = make_reliability(process, lam=0.1)
    repair_entity = entity(
        "e1",
        final_node_id="repair",
        status="under_repair",
        currently_failed=True,
        completed=False,
        failure_count=1,
        repair_count=2,
        ever_failed=True,
        node_visits={"start": 1, "work": 1, "repair": 2},
        history=[
            ev(0, 0, "repair_started", "e1", "repair"),
            ev(1, 0, "repair_started", "e1", "repair"),
        ],
        node_elapsed_time=0.2,
    )
    evaluation = evaluate_simulation(
        process, reliability, make_result(process, reliability, [repair_entity], [])
    )
    overall = evaluation.overall
    assert overall.repair_in_progress_count == 1
    assert overall.repair_pending_count == 1
    assert overall.repair_completed_count == 0
    assert overall.total_repair_count == 2
    assert "repair_cycle_overlap" in _extract_warning_codes(evaluation)
    assert "repair_counter_mismatch" in _extract_warning_codes(evaluation)


def test_multiple_repair_cycles_count_active_device_once() -> None:
    process = make_process(status_catalog=STATUS_CATALOG, status_on_enter="operational")
    reliability = make_reliability(process, lam=0.1)
    repair_entity = entity(
        "e1",
        final_node_id="repair",
        status="under_repair",
        currently_failed=True,
        completed=False,
        failure_count=2,
        repair_count=1,
        ever_failed=True,
        node_visits={"work": 2, "repair": 2},
        history=[
            ev(0, 0, "repair_started", "e1", "repair"),
            ev(1, 1, "repair_completed", "e1", "repair"),
            ev(2, 1, "repair_started", "e1", "repair"),
        ],
        node_elapsed_time=0.2,
    )
    evaluation = evaluate_simulation(
        process, reliability, make_result(process, reliability, [repair_entity], [])
    )
    assert evaluation.overall.repair_completed_count == 1
    assert evaluation.overall.total_repair_count == 1
    assert evaluation.overall.repair_in_progress_count == 1
    assert evaluation.overall.repair_pending_count == 1
    assert "repair_cycle_overlap" not in {
        warning.code for warning in evaluation.warnings
    }


def test_non_participating_node_is_not_in_node_metrics() -> None:
    process = make_process(status_catalog=STATUS_CATALOG, status_on_enter="operational")
    reliability = make_reliability(process, participates=False)
    entity_one = completed_entity("e1", seq_base=0)
    evaluation = evaluate_simulation(
        process,
        reliability,
        make_result(process, reliability, [entity_one], []),
    )
    assert evaluation.nodes == []
    assert evaluation.overall.total_failure_count == 0


def test_targets_achieved_not_achieved_and_snapshot_precedence() -> None:
    process = make_process(status_catalog=STATUS_CATALOG, status_on_enter="operational")
    reliability = make_reliability(process, lam=0.0)

    good_entity = completed_entity("e1", seq_base=0, status="operational")
    achieved = evaluate_simulation(
        process,
        reliability,
        make_result(process, reliability, [good_entity], []),
        targets=EvaluationTargets(
            overall_reliability_min=0.9, end_availability_min=0.9
        ),
    )
    assert achieved.target_status == "achieved"

    failed_entity = completed_entity("e1", seq_base=0, status="operational")
    failed_entity.ever_failed = True
    failed_entity.failure_count = 1
    not_achieved = evaluate_simulation(
        process,
        reliability,
        make_result(process, reliability, [failed_entity], []),
        targets=EvaluationTargets(
            overall_reliability_min=0.9, end_availability_min=0.9
        ),
    )
    assert not_achieved.target_status == "not_achieved"
    assert not_achieved.overall.end_availability == 1.0

    unknown_entity = completed_entity("e1", seq_base=0, status=None)
    unknown_status_available = evaluate_simulation(
        process,
        reliability,
        make_result(process, reliability, [unknown_entity], []),
        targets=EvaluationTargets(
            overall_reliability_min=0.9, end_availability_min=0.9
        ),
    )
    assert unknown_status_available.target_status == "achieved"
    assert unknown_status_available.overall.end_availability == 1.0
    assert unknown_status_available.overall.unknown_end_count == 1

    failed_and_unknown = completed_entity("e1", seq_base=0, status=None)
    failed_and_unknown.ever_failed = True
    failed_and_unknown.failure_count = 1
    mixed = evaluate_simulation(
        process,
        reliability,
        make_result(process, reliability, [failed_and_unknown], []),
        targets=EvaluationTargets(
            overall_reliability_min=0.9, end_availability_min=0.9
        ),
    )
    assert mixed.target_status == "not_achieved"
    assert mixed.overall.end_availability == 1.0


def test_end_availability_snapshot_counts_and_deduplicates_repairing() -> None:
    process = make_process()
    reliability = make_reliability(process, lam=0.0)
    entities = []
    for index in range(52):
        entities.append(
            entity(
                f"available_{index:03d}",
                final_node_id="duty_task",
                status=None,
                completed=False,
            )
        )
    for index in range(33):
        failed = entity(
            f"failed_{index:03d}",
            final_node_id="duty_task",
            status=None,
            currently_failed=True,
            completed=False,
            failure_count=1,
            ever_failed=True,
            node_visits={"duty_task": 1},
        )
        failed.failure_records.append(
            FailureRecord(
                failure_time=10.0,
                node_id="duty_task",
                detected=True,
                detection_time=20.0,
            )
        )
        entities.append(failed)
    for index in range(15):
        entity_id = f"repairing_{index:03d}"
        repairing = entity(
            entity_id,
            final_node_id="repair_duty",
            status=None,
            currently_failed=True,
            completed=False,
            failure_count=1,
            ever_failed=True,
            node_visits={"duty_task": 1, "repair_duty": 1},
            history=[ev(0, 99, "repair_started", entity_id, "repair_duty")],
        )
        repairing.failure_records.append(
            FailureRecord(
                failure_time=10.0,
                node_id="duty_task",
                detected=True,
                detection_time=20.0,
                repair_start_time=99.0,
            )
        )
        entities.append(repairing)
    result = make_result(
        process,
        reliability,
        entities,
        [],
        entity_count=100,
        simulation_end=100.0,
    )

    not_achieved = evaluate_simulation(
        process,
        reliability,
        result,
        targets=EvaluationTargets(end_availability_min=0.8),
    )
    overall = not_achieved.overall
    assert overall.end_available_count == 52
    assert overall.end_unavailable_count == 48
    assert overall.end_failed_count == 48
    assert overall.end_repairing_count == 15
    assert overall.end_availability == 0.52
    assert overall.end_availability_basis == "simulation_end_snapshot"
    assert overall.availability_evaluable is True
    assert overall.good_end_count == 0
    assert overall.bad_end_count == 48
    assert overall.unknown_end_count == 52
    assert overall.observed_good_end_fraction == 0.0
    end_target = next(
        item for item in not_achieved.targets if item.metric == "end_availability"
    )
    assert end_target.status == "not_achieved"
    assert end_target.actual == 0.52

    achieved = evaluate_simulation(
        process,
        reliability,
        result,
        targets=EvaluationTargets(end_availability_min=0.5),
    )
    achieved_target = next(
        item for item in achieved.targets if item.metric == "end_availability"
    )
    assert achieved_target.status == "achieved"

    not_configured = evaluate_simulation(process, reliability, result)
    unconfigured_target = next(
        item
        for item in not_configured.targets
        if item.metric == "end_availability"
    )
    assert unconfigured_target.status == "not_configured"


def test_repairing_without_detection_is_not_confirmed_unavailable() -> None:
    process = make_process()
    reliability = make_reliability(process, lam=0.0)
    repairing = entity(
        "e1",
        final_node_id="repair",
        status=None,
        currently_failed=False,
        completed=False,
        repair_count=0,
        node_visits={"repair": 1},
        history=[ev(0, 5, "repair_started", "e1", "repair")],
    )
    evaluation = evaluate_simulation(
        process,
        reliability,
        make_result(process, reliability, [repairing], []),
    )
    overall = evaluation.overall
    # repair_started alone must not substitute for detection confirmation.
    assert overall.end_available_count == 1
    assert overall.end_unavailable_count == 0
    assert overall.end_failed_count == 0
    assert overall.end_repairing_count == 0
    assert overall.end_availability == 1.0
    entity_result = evaluation.entities[0]
    assert entity_result.end_available is True
    assert entity_result.end_unavailable_reason is None


def test_undetected_current_failure_is_available_at_end() -> None:
    process = make_process()
    reliability = make_reliability(process, lam=0.0)
    failed = entity(
        "e1",
        final_node_id="duty_task",
        status=None,
        currently_failed=True,
        completed=False,
        failure_count=1,
        ever_failed=True,
        node_visits={"duty_task": 1},
    )
    evaluation = evaluate_simulation(
        process,
        reliability,
        make_result(process, reliability, [failed], []),
    )
    overall = evaluation.overall
    assert overall.overall_reliability == 0.0
    assert overall.end_availability == 1.0
    assert overall.end_available_count == 1
    assert overall.end_unavailable_count == 0
    assert overall.end_failed_count == 0
    assert overall.end_repairing_count == 0
    assert evaluation.entities[0].end_unavailable_reason is None


def test_small_sample_does_not_change_metrics() -> None:
    process = make_process(status_catalog=STATUS_CATALOG, status_on_enter="operational")
    reliability = make_reliability(process, lam=0.0)
    entity_one = completed_entity("e1", seq_base=0)
    evaluation = evaluate_simulation(
        process,
        reliability,
        make_result(process, reliability, [entity_one], []),
        evaluation_config=EvaluationConfig(small_sample_threshold=30),
    )
    assert evaluation.is_small_sample is True
    assert evaluation.overall.overall_reliability == 1.0
    assert evaluation.overall.end_availability == 1.0
    assert "small_sample" in _extract_warning_codes(evaluation)


def test_evaluation_is_pure_and_deterministic() -> None:
    process = make_process(status_catalog=STATUS_CATALOG, status_on_enter="operational")
    reliability = make_reliability(process, lam=0.1)
    entities = [completed_entity("e1", seq_base=0)]
    samples = [sample("e1", lam=0.1, exposure=1.0)]
    result = make_result(process, reliability, entities, samples)
    before_process = process.model_dump(mode="json") if hasattr(process, "model_dump") else None
    before_reliability = reliability.model_dump(mode="json")
    before_result = result.model_dump(mode="json")

    first = evaluate_simulation(process, reliability, result)
    second = evaluate_simulation(process, reliability, result)

    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    if before_process is not None:
        assert process.model_dump(mode="json") == before_process
    assert reliability.model_dump(mode="json") == before_reliability
    assert result.model_dump(mode="json") == before_result
