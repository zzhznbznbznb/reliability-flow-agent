from types import SimpleNamespace

import pytest

from app.optimization.jobs import _availability_for_target
from app.optimization.models import OptimizationTargets
from app.optimization.search import score_metrics, targets_met


def test_new_target_uses_cutoff_value_not_time_average():
    targets = OptimizationTargets(end_availability_min=0.9)
    overall = SimpleNamespace(readiness=0.99, end_availability=0.8)
    value = _availability_for_target(targets, overall)
    assert value == 0.8
    assert not targets_met(overall_reliability=1.0, readiness=value, targets=targets)
    assert score_metrics(overall_reliability=1.0, readiness=value, targets=targets).max_gap == pytest.approx(0.1)
    assert targets.to_evaluation_targets().end_availability_min == 0.9
    assert targets.to_evaluation_targets().readiness_min is None


def test_legacy_target_keeps_time_average_semantics():
    targets = OptimizationTargets(readiness_min=0.9)
    overall = SimpleNamespace(readiness=0.99, end_availability=0.8)
    value = _availability_for_target(targets, overall)
    assert value == 0.99
    assert targets_met(overall_reliability=1.0, readiness=value, targets=targets)
    assert targets.to_evaluation_targets().readiness_min == 0.9


def test_usage_and_battle_targets_can_be_combined():
    targets = OptimizationTargets(readiness_min=0.9, end_availability_min=0.8)
    assert targets.readiness_min == 0.9
    assert targets.end_availability_min == 0.8
