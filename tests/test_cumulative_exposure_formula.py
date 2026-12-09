from __future__ import annotations

import math

import pytest

from app.evaluation.evaluator import _stage_cumulative_visit_survival
from app.simulation.engine import (
    _exponential_cumulative_failure_probability,
    _weibull_cumulative_failure_probability,
)
from app.simulation.models import RUNTIME_SEMANTIC_VERSION, ReliabilitySample


def test_exponential_cumulative_probability_matches_user_table() -> None:
    lam = 0.0015
    expected = {
        1: 0.0014988755622891148,
        10: 0.014888060396937353,
        20: 0.029554466451491845,
        30: 0.04400251816690004,
        40: 0.05823546641575128,
        70: 0.09967547741373439,
    }
    for days, probability in expected.items():
        actual = _exponential_cumulative_failure_probability(lam, days)
        assert actual == pytest.approx(probability, abs=1e-12)
        assert actual == pytest.approx(1 - math.exp(-lam * days))


def test_exponential_cumulative_probability_is_monotonic() -> None:
    lam = 0.0015
    values = [
        _exponential_cumulative_failure_probability(lam, day)
        for day in (1, 10, 20, 30, 40, 70)
    ]
    assert values == sorted(values)
    assert all(0.0 <= value <= 1.0 for value in values)


def test_weibull_cumulative_probability_matches_cdf() -> None:
    beta = 2.0
    eta = 100.0
    for elapsed in (1.0, 10.0, 30.0, 70.0):
        expected = 1 - math.exp(-((elapsed / eta) ** beta))
        assert _weibull_cumulative_failure_probability(
            elapsed, beta, eta
        ) == pytest.approx(expected)


def test_visit_survival_multiplies_cumulative_step_survival() -> None:
    lam = 0.0015
    samples = []
    for step in range(1, 6):
        t = float(step)
        samples.append(
            ReliabilitySample(
                entity_id="e1",
                node_id="sub_storage",
                time=t,
                lambda_per_day=lam,
                exposure_time=1.0,
                cumulative_exposure=t,
                step_failure_probability=(
                    _exponential_cumulative_failure_probability(lam, t)
                ),
                probability_semantics="cumulative_exposure",
                reliability_probability=math.exp(-lam * t),
                random_value=0.5,
                failure_occurred=False,
                partial=False,
            )
        )
    survival = _stage_cumulative_visit_survival(samples, lam)
    expected = math.prod(math.exp(-lam * step) for step in range(1, 6))
    assert survival == pytest.approx(expected)
    # This is deliberately not the single standard survival exp(-lambda*T).
    assert survival != pytest.approx(math.exp(-lam * 5.0))


def test_runtime_semantic_version_identifies_conditional_exponential_rule() -> None:
    assert RUNTIME_SEMANTIC_VERSION == "stepwise-exponential-conditional/3.0"
