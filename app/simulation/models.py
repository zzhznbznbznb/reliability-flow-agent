"""Serializable simulation inputs, events and results."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import ConfigDict, Field

from app.domain.process_ir import StrictModel
from app.simulation.config import (
    FailureSampling,
    ProjectParameters,
    SimulationUnit,
)

# Exponential stages use conditional interval risk; Weibull retains cumulative
# exposure sampling. This matches the saved 3.0 runtime semantics.
RUNTIME_SEMANTIC_VERSION = "stepwise-exponential-conditional/3.0"


class SimulationIssue(StrictModel):
    severity: Literal["error", "warning"] = "error"
    code: str
    message: str
    node_id: str | None = None
    edge_id: str | None = None
    field: str | None = None


class SimulationEvent(StrictModel):
    seq: int = Field(ge=0)
    time: float
    event_type: str
    entity_id: str | None = None
    node_id: str | None = None
    scope: list[str] = Field(default_factory=list)
    depth: int = Field(default=0, ge=0)
    data: dict[str, Any] = Field(default_factory=dict)


class ReliabilitySample(StrictModel):
    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        populate_by_name=True,
    )

    entity_id: str
    node_id: str
    time: float
    lambda_per_day: float | None = Field(default=None, alias="lambda")
    distribution: Literal["exponential", "weibull"] = "exponential"
    beta: float | None = Field(default=None, gt=0)
    eta: float | None = Field(default=None, gt=0)
    eta_unit: SimulationUnit | None = None
    step_failure_probability: float | None = Field(default=None, ge=0, le=1)
    probability_semantics: Literal[
        "cumulative_threshold",
        "conditional_hazard",
        "cumulative_exposure",
    ] = "cumulative_threshold"
    exposure_time: float
    reliability_probability: float
    random_value: float
    failure_occurred: bool
    partial: bool
    failure_time: float | None = None
    scope_path: list[str] = Field(default_factory=list)
    module_type: Literal["activity", "stage", "test"] = "activity"
    sampling_mode: Literal[
        "time_to_failure", "interval_end", "stepwise"
    ] = "interval_end"
    stage_task_id: str | None = None
    host_node_id: str | None = None
    cumulative_exposure: float | None = None
    step_index: int | None = None


class FailureRecord(StrictModel):
    failure_time: float
    node_id: str
    stage_task_id: str | None = None
    failure_lambda: float | None = None
    distribution: Literal["exponential", "weibull"] = "exponential"
    beta: float | None = Field(default=None, gt=0)
    eta: float | None = Field(default=None, gt=0)
    eta_unit: SimulationUnit | None = None
    step_failure_probability: float | None = Field(default=None, ge=0, le=1)
    detected: bool = False
    detection_time: float | None = None
    detection_node_id: str | None = None
    detection_random: float | None = None
    detection_rate: float | None = None
    repair_start_time: float | None = None
    repair_end_time: float | None = None
    fault_clear_time: float | None = None
    repair_count: int = Field(default=0, ge=0)
    repaired: bool = False
    unavailable_time: float = Field(default=0.0, ge=0)
    open_at_end: bool = False


class TestRecord(StrictModel):
    node_id: str
    time: float
    detection_rate: float = Field(ge=0, le=1)
    random_value: float = Field(ge=0, le=1)
    had_fault: bool
    detected: bool
    failure_time: float | None = None
    test_time: float | None = None


class EntitySimulationResult(StrictModel):
    entity_id: str
    final_node_id: str
    current_status: str | None = None
    node_enter_time: float
    node_elapsed_time: float
    failure_count: int = Field(ge=0)
    repair_count: int = Field(ge=0)
    ever_failed: bool
    currently_failed: bool
    attributes: dict[str, Any] = Field(default_factory=dict)
    node_visits: dict[str, int] = Field(default_factory=dict)
    scope_path: list[str] = Field(default_factory=list)
    completed: bool
    stopped: bool
    stopped_reason: str | None = None
    history: list[SimulationEvent] = Field(default_factory=list)
    available_time: float = Field(default=0.0, ge=0)
    unavailable_time: float = Field(default=0.0, ge=0)
    failure_records: list[FailureRecord] = Field(default_factory=list)
    test_records: list[TestRecord] = Field(default_factory=list)


class SimulationResult(StrictModel):
    process_id: str
    process_version: int = Field(ge=1)
    process_hash: str
    reliability_id: str
    reliability_revision: int = Field(ge=1)
    runtime_semantic_version: str = "interval-end/1.0"
    failure_sampling: FailureSampling = "interval_end"
    reliability_sampling_mode: Literal[
        "legacy", "stepwise"
    ] = "legacy"
    random_seed: int
    entity_count: int = Field(ge=1)
    simulation_start: float = 0.0
    simulation_end: float = Field(gt=0)
    simulation_duration: float | None = None
    simulation_unit: SimulationUnit = "day"
    reliability_step: float | None = None
    reliability_step_unit: SimulationUnit | None = None
    reliability_step_unit_source: Literal[
        "explicit", "legacy_simulation_unit"
    ] | None = None
    reliability_step_effective: float | None = None
    project: ProjectParameters | None = None
    warnings: list[SimulationIssue] = Field(default_factory=list)
    event_count: int = Field(ge=0)
    reliability_sample_count: int = Field(ge=0)
    total_failure_count: int = Field(ge=0)
    completed_count: int = Field(ge=0)
    stopped_count: int = Field(ge=0)
    entities: list[EntitySimulationResult] = Field(default_factory=list)
    reliability_samples: list[ReliabilitySample] = Field(default_factory=list)
    events: list[SimulationEvent] = Field(default_factory=list)


__all__ = [
    "EntitySimulationResult",
    "FailureRecord",
    "RUNTIME_SEMANTIC_VERSION",
    "ReliabilitySample",
    "SimulationEvent",
    "SimulationIssue",
    "SimulationResult",
    "TestRecord",
]
