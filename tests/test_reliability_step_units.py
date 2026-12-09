from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from app.domain.process_ir import ProcessSpec
from app.simulation.config import (
    SimulationConfig,
    convert_time,
    time_unit_factor,
)
from app.simulation.engine import run_simulation
from app.simulation.models import SimulationResult
from tests.evaluation.helpers import (
    completed_entity,
    make_process,
    make_reliability,
    make_result,
)
from tests.helpers import (
    document_from_spec,
    equipment_reliability_nodes,
    reliability_document_from_process,
)

ROOT = Path(__file__).resolve().parents[1]
CASE_PATH = ROOT / "examples" / "equipment_support_reliability_flow.json"


def _process():
    spec = ProcessSpec.model_validate(
        json.loads(CASE_PATH.read_text(encoding="utf-8"))
    )
    return document_from_spec(spec)


def _run(
    *,
    unit: str = "day",
    lam: float = 0.002,
    step: float = 1.0,
    step_unit: str | None = "day",
    entities: int = 120,
    horizon: float = 60.0,
    seed: int = 7,
):
    process = _process()
    reliability = reliability_document_from_process(
        process,
        equipment_reliability_nodes(
            process,
            lambda1=lam,
            lambda2=0.0,
            detection_rate=0.0,
            simulation_unit=unit,
        ),
    )
    return run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=entities,
            simulation_end=horizon,
            random_seed=seed,
            simulation_unit=unit,
            reliability_step=step,
            reliability_step_unit=step_unit,
        ),
    )


def test_fixed_time_unit_conversion_contract() -> None:
    assert time_unit_factor("day", "hour") == 24.0
    assert time_unit_factor("month", "day") == 30.0
    assert time_unit_factor("year", "day") == 365.0
    assert convert_time(1.0, "day", "year") == pytest.approx(1 / 365)
    assert convert_time(1.0, "year", "month") == pytest.approx(365 / 30)
    assert convert_time(12.0, "hour", "day") == pytest.approx(0.5)


@pytest.mark.parametrize(
    ("unit", "expected"),
    [("year", 1 / 365), ("month", 1 / 30), ("day", 1.0)],
)
def test_new_config_defaults_to_one_day_step(
    unit: str, expected: float
) -> None:
    config = SimulationConfig(
        entity_count=1,
        simulation_end=10,
        simulation_unit=unit,
    )
    assert config.reliability_step == 1
    assert config.reliability_step_unit == "day"
    assert config.reliability_step_unit_is_legacy is False
    assert config.reliability_step_effective == pytest.approx(expected)


@pytest.mark.parametrize(
    ("unit", "horizon", "expected"),
    [("year", 2.0, 1 / 365), ("month", 24.0, 1 / 30), ("day", 60.0, 1.0)],
)
def test_runtime_default_step_is_one_day_for_each_unit(
    unit: str, horizon: float, expected: float
) -> None:
    process = _process()
    reliability = reliability_document_from_process(
        process,
        equipment_reliability_nodes(
            process,
            lambda1=0.002,
            lambda2=0.0,
            detection_rate=0.0,
            simulation_unit=unit,
        ),
    )
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=2,
            simulation_end=horizon,
            random_seed=5,
            simulation_unit=unit,
        ),
    )
    assert result.reliability_step == 1
    assert result.reliability_step_unit == "day"
    assert result.reliability_step_unit_source == "explicit"
    assert result.reliability_step_effective == pytest.approx(expected)
    assert not any(
        warning.code == "reliability_step_unit_legacy"
        for warning in result.warnings
    )


def test_stepwise_sampling_semantics_are_preserved() -> None:
    result = _run(unit="day", step=1.0, step_unit="day", entities=1)
    assert result.reliability_sampling_mode == "stepwise"
    assert result.runtime_semantic_version == "stepwise-exponential-conditional/3.0"
    stage_samples = [
        sample
        for sample in result.reliability_samples
        if sample.sampling_mode == "stepwise"
    ]
    assert stage_samples
    for sample in stage_samples[:5]:
        assert sample.cumulative_exposure is not None
        assert sample.reliability_probability == pytest.approx(
            math.exp(-0.002 * sample.cumulative_exposure)
        )


def test_different_step_in_same_unit_can_change_failure_results() -> None:
    fine = _run(
        unit="day",
        step=1.0,
        step_unit="day",
        entities=200,
        horizon=120.0,
        seed=7,
    )
    coarse = _run(
        unit="day",
        step=7.0,
        step_unit="day",
        entities=200,
        horizon=120.0,
        seed=7,
    )
    assert fine.reliability_sampling_mode == "stepwise"
    assert coarse.reliability_sampling_mode == "stepwise"
    assert fine.reliability_step_effective == pytest.approx(1.0)
    assert coarse.reliability_step_effective == pytest.approx(7.0)
    assert fine.total_failure_count != coarse.total_failure_count


def test_day_step_unit_is_equivalent_to_converted_year_step() -> None:
    by_day_unit = _run(
        unit="year",
        lam=0.5,
        step=1.0,
        step_unit="day",
        entities=80,
        horizon=2.0,
        seed=11,
    )
    by_year_unit = _run(
        unit="year",
        lam=0.5,
        step=1 / 365,
        step_unit="year",
        entities=80,
        horizon=2.0,
        seed=11,
    )
    assert by_day_unit.reliability_step_effective == pytest.approx(1 / 365)
    assert by_year_unit.reliability_step_effective == pytest.approx(1 / 365)
    assert by_day_unit.reliability_samples == by_year_unit.reliability_samples
    assert by_day_unit.event_count == by_year_unit.event_count
    assert by_day_unit.total_failure_count == by_year_unit.total_failure_count


def test_legacy_null_step_unit_uses_simulation_unit_and_warns() -> None:
    legacy = _run(
        unit="year",
        lam=0.5,
        step=1.0,
        step_unit=None,
        entities=40,
        horizon=2.0,
        seed=3,
    )
    explicit = _run(
        unit="year",
        lam=0.5,
        step=1.0,
        step_unit="year",
        entities=40,
        horizon=2.0,
        seed=3,
    )
    assert legacy.reliability_step_unit == "year"
    assert legacy.reliability_step_unit_source == "legacy_simulation_unit"
    assert legacy.reliability_step_effective == pytest.approx(1.0)
    assert any(
        warning.code == "reliability_step_unit_legacy"
        for warning in legacy.warnings
    )

    assert explicit.reliability_step_unit_source == "explicit"
    assert explicit.reliability_step_effective == pytest.approx(1.0)
    assert not any(
        warning.code == "reliability_step_unit_legacy"
        for warning in explicit.warnings
    )
    assert legacy.reliability_samples == explicit.reliability_samples
    assert legacy.total_failure_count == explicit.total_failure_count

    as_day = _run(
        unit="year",
        lam=0.5,
        step=1.0,
        step_unit="day",
        entities=40,
        horizon=2.0,
        seed=3,
    )
    assert as_day.reliability_step_effective == pytest.approx(1 / 365)
    assert (
        as_day.reliability_sample_count
        > legacy.reliability_sample_count
    )


def test_simulation_result_without_step_trace_fields_still_loads() -> None:
    process = make_process()
    reliability = make_reliability(process, lam=0.1)
    result = make_result(
        process,
        reliability,
        [completed_entity("e1")],
        [],
    )
    payload = result.model_dump(mode="json")
    for key in (
        "reliability_step",
        "reliability_step_unit",
        "reliability_step_unit_source",
        "reliability_step_effective",
        "warnings",
    ):
        payload.pop(key, None)

    restored = SimulationResult.model_validate(payload)
    assert restored.reliability_step is None
    assert restored.reliability_step_unit is None
    assert restored.reliability_step_unit_source is None
    assert restored.reliability_step_effective is None
    assert restored.warnings == []

