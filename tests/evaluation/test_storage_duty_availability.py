from app.evaluation.evaluator import evaluate_simulation
from app.evaluation.models import EvaluationTargets
from app.simulation.models import FailureRecord
from tests.evaluation.helpers import entity, make_result
from tests.test_stage_reliability_runtime import _process, _reliability


def _fixture(horizon=10.0):
    process = _process()
    for node in process.nodes:
        if node.id == 'n_storage':
            node.subflow.total_duration = 3.0
        if node.id == 'n_duty':
            node.subflow.total_duration = 2.0
    reliability = _reliability(process)
    entities = [entity(f'e{i}', failure_count=1, ever_failed=True) for i in range(4)]
    # Confirmed before t=5, fixed only after t=5.
    entities[0].failure_records.append(FailureRecord(failure_time=1, node_id='n_storage', detected=True, detection_time=2, repair_start_time=3, repair_end_time=6, fault_clear_time=6, repaired=True))
    # Real fault has not yet been detected at t=5.
    entities[1].failure_records.append(FailureRecord(failure_time=1, node_id='n_storage', detected=True, detection_time=6, repaired=False))
    # Confirmed and repaired before t=5.
    entities[2].failure_records.append(FailureRecord(failure_time=1, node_id='n_storage', detected=True, detection_time=2, repair_start_time=2, repair_end_time=4, fault_clear_time=4, repaired=True))
    # Detection exactly at t=5 is outside the half-open snapshot.
    entities[3].failure_records.append(FailureRecord(failure_time=1, node_id='n_storage', detected=True, detection_time=5, repaired=False))
    result = make_result(process, reliability, entities, [], simulation_end=horizon)
    return process, reliability, result


def test_equipment_availability_uses_storage_plus_duty_snapshot():
    process, reliability, result = _fixture()
    evaluation = evaluate_simulation(process, reliability, result, targets=EvaluationTargets(end_availability_min=0.8))
    overall = evaluation.overall
    assert overall.end_availability_time == 5.0
    assert overall.end_availability_basis == 'storage_duty_snapshot'
    assert overall.end_available_count == 3
    assert overall.end_unavailable_count == 1
    assert overall.end_repairing_count == 1
    assert overall.end_availability == 0.75
    assert next(t for t in evaluation.targets if t.metric == 'end_availability').status == 'not_achieved'
    assert [e.end_available for e in evaluation.entities] == [False, True, True, True]
    assert overall.overall_reliability == 0.0
    assert result.simulation_end == 10.0


def test_cutoff_outside_simulation_is_not_fabricated():
    process, reliability, result = _fixture(horizon=4.0)
    evaluation = evaluate_simulation(process, reliability, result, targets=EvaluationTargets(end_availability_min=0.8))
    assert evaluation.overall.end_availability_time == 5.0
    assert evaluation.overall.end_availability is None
    assert all(e.end_available is None for e in evaluation.entities)
    assert next(t for t in evaluation.targets if t.metric == 'end_availability').status == 'unevaluable'


def test_cutoff_includes_nonzero_simulation_start():
    process, reliability, result = _fixture()
    result.simulation_start = 1.0
    evaluation = evaluate_simulation(process, reliability, result)
    assert evaluation.overall.end_availability_time == 6.0
    assert result.simulation_end == 10.0


def test_clearance_exactly_at_cutoff_is_not_processed_yet():
    process, reliability, result = _fixture()
    record = result.entities[0].failure_records[0]
    record.repair_end_time = 5.0
    record.fault_clear_time = 5.0
    evaluation = evaluate_simulation(process, reliability, result)
    assert evaluation.entities[0].end_available is False
    assert evaluation.overall.end_repairing_count == 1


def test_missing_duty_duration_is_unevaluable():
    process, reliability, result = _fixture()
    next(n for n in process.nodes if n.id == 'n_duty').subflow.total_duration = None
    evaluation = evaluate_simulation(process, reliability, result)
    assert evaluation.overall.end_availability is None
    assert evaluation.overall.end_availability_time is None
    assert any(w.code == 'availability_period_missing' for w in evaluation.warnings)
