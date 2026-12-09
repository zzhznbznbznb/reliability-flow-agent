"""Persistent models for automatic parameter optimization."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from app.domain.process_ir import StrictModel
from app.evaluation.models import (
    EvaluationResult,
    EvaluationTargets,
    TargetResult,
)
from app.simulation.config import (
    FailurePolicy,
    FailureSampling,
    SimulationUnit,
)
from app.simulation.models import SimulationResult

OPTIMIZATION_SCHEMA_VERSION = "optimization/1.0"
METRIC_SEMANTICS_VERSION = "detection-confirmed/1.0"

OptimizationStatus = Literal[
    "pending",
    "running",
    "completed",
    "cancelled",
    "interrupted",
    "failed",
]
OptimizationParameterType = Literal[
    "stage_lambda",
    "stage_weibull_beta",
    "stage_weibull_eta",
    "detection_rate",
    "repair_duration",
]


class OptimizationParameterDefinition(StrictModel):
    parameter_id: str
    parameter_type: OptimizationParameterType
    node_id: str
    node_name: str
    source: Literal["reliability_ir", "process_ir"]
    current_value: float | None = None
    unit: str | None = None
    optimizable: bool = True
    reason: str | None = None
    order_index: int | None = Field(default=None, ge=0)


class OptimizationParameterValue(StrictModel):
    parameter_id: str
    initial_value: float


class OptimizationParameterSnapshot(StrictModel):
    parameter_id: str
    node_id: str
    node_name: str
    parameter_type: OptimizationParameterType
    value: float
    unit: str | None = None


class OptimizationTargets(StrictModel):
    overall_reliability_min: float | None = Field(default=None, ge=0, le=1)
    readiness_min: float | None = Field(default=None, ge=0, le=1)
    end_availability_min: float | None = Field(default=None, ge=0, le=1)

    @model_validator(mode="after")
    def _require_one_target(self) -> "OptimizationTargets":
        if (
            self.overall_reliability_min is None
            and self.readiness_min is None
            and self.end_availability_min is None
        ):
            raise ValueError("至少需要设置一个优化目标")
        if self.readiness_min is not None and self.end_availability_min is not None:
            raise ValueError("时间完好度目标与截止完好率目标不能同时设置")
        return self

    @property
    def availability_target(self) -> float | None:
        return self.end_availability_min if self.end_availability_min is not None else self.readiness_min

    def to_evaluation_targets(self) -> EvaluationTargets:
        return EvaluationTargets(
            overall_reliability_min=self.overall_reliability_min,
            readiness_min=self.readiness_min,
            end_availability_min=self.end_availability_min,
        )


class OptimizationRequest(StrictModel):
    process_version: int | None = Field(default=None, ge=1)
    entity_count: int = Field(ge=1)
    simulation_start: float = Field(default=0.0, ge=0)
    simulation_unit: SimulationUnit = "day"
    base_seed: int = Field(default=2026, ge=0, le=2**63 - 1)
    failure_policy: FailurePolicy = "require_failure_exit"
    failure_sampling: FailureSampling = "time_to_failure"
    reliability_step: float = Field(default=1.0, gt=0)
    reliability_step_unit: SimulationUnit = "day"
    targets: OptimizationTargets
    parameters: list[OptimizationParameterValue] = Field(min_length=1)
    # One candidate parameter vector is evaluated with this many independent
    # simulation replications.  The optimizer uses the sample means, not an
    # individual stochastic result, to decide whether targets are met.
    samples_per_candidate: int = Field(default=1, ge=1, le=10_000)
    # Kept for API compatibility with historical jobs.  New jobs leave this
    # unset and end on a target, exhausted candidate space, or user cancel.
    max_iterations: int | None = Field(default=None, ge=1, le=200)

    @model_validator(mode="after")
    def _unique_parameter_ids(self) -> "OptimizationRequest":
        ids = [item.parameter_id for item in self.parameters]
        if len(ids) != len(set(ids)):
            raise ValueError("优化参数不能重复选择")
        return self


class OptimizationIterationSummary(StrictModel):
    iteration_index: int = Field(ge=1)
    parameters: list[OptimizationParameterSnapshot] = Field(default_factory=list)
    overall_reliability: float = Field(ge=0, le=1)
    readiness: float | None = Field(default=None, ge=0, le=1)
    end_availability: float | None = Field(default=None, ge=0, le=1)
    end_availability_time: float | None = None
    end_availability_basis: Literal["simulation_end_snapshot", "storage_duty_snapshot"] | None = None
    met: bool
    score: list[float] = Field(default_factory=list)
    best: bool = False
    window_truncated: bool = False
    pending_entity_count: int = Field(default=0, ge=0)
    open_repair_count: int = Field(default=0, ge=0)
    sample_count: int = Field(default=1, ge=1)


class OptimizationSampleRecord(StrictModel):
    """One reproducible Monte-Carlo replication of a candidate vector."""

    sample_index: int = Field(ge=1)
    random_seed: int = Field(ge=0)
    overall_reliability: float = Field(ge=0, le=1)
    readiness: float | None = Field(default=None, ge=0, le=1)
    end_availability: float | None = Field(default=None, ge=0, le=1)
    simulation: SimulationResult
    evaluation: EvaluationResult


class OptimizationIterationRecord(StrictModel):
    iteration_index: int = Field(ge=1)
    parameters: list[OptimizationParameterSnapshot] = Field(default_factory=list)
    random_seed: int
    simulation_config: dict[str, Any]
    simulation_start: float
    simulation_end: float
    simulation_total_time: float
    simulation: SimulationResult
    evaluation: EvaluationResult
    explanation: str = ""
    overall_reliability: float = Field(ge=0, le=1)
    readiness: float | None = Field(default=None, ge=0, le=1)
    end_availability: float | None = Field(default=None, ge=0, le=1)
    target_results: list[TargetResult] = Field(default_factory=list)
    met: bool
    score: list[float] = Field(default_factory=list)
    best: bool = False
    decision: dict[str, Any] = Field(default_factory=dict)
    cutoff_pending: dict[str, Any] = Field(default_factory=dict)
    window_truncated: bool = False
    pending_entity_count: int = Field(default=0, ge=0)
    open_repair_count: int = Field(default=0, ge=0)
    metric_semantics_version: str = METRIC_SEMANTICS_VERSION
    sample_count: int = Field(default=1, ge=1)
    samples: list[OptimizationSampleRecord] = Field(default_factory=list)


class OptimizationJobManifest(StrictModel):
    schema_version: Literal["optimization/1.0"] = OPTIMIZATION_SCHEMA_VERSION
    job_id: str
    status: OptimizationStatus = "pending"
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    updated_at: datetime
    process_id: str
    process_version: int = Field(ge=1)
    process_hash: str
    reliability_id: str
    reliability_revision: int = Field(ge=1)
    reliability_hash: str
    base_seed: int
    seed_strategy: Literal["per_iteration_v1", "common_samples_v2"] = "per_iteration_v1"
    simulation_unit: SimulationUnit
    entity_count: int = Field(ge=1)
    simulation_start: float
    simulation_end: float
    simulation_total_time: float = Field(gt=0)
    time_plan: dict[str, Any]
    targets: OptimizationTargets
    runtime_semantic_version: str | None = None
    selected_parameters: list[OptimizationParameterDefinition] = Field(
        default_factory=list
    )
    max_iterations: int | None = Field(default=None, ge=1)
    samples_per_candidate: int = Field(default=1, ge=1)
    current_iteration: int = Field(default=0, ge=0)
    completed_iterations: int = Field(default=0, ge=0)
    completed_simulations: int = Field(default=0, ge=0)
    current_sample: int = Field(default=0, ge=0)
    current_sample_target: int = Field(default=0, ge=0)
    iterations: list[OptimizationIterationSummary] = Field(default_factory=list)
    best_iteration: int | None = Field(default=None, ge=1)
    best_parameters: list[OptimizationParameterSnapshot] = Field(
        default_factory=list
    )
    best_overall_reliability: float | None = Field(default=None, ge=0, le=1)
    best_readiness: float | None = Field(default=None, ge=0, le=1)
    best_end_availability: float | None = Field(default=None, ge=0, le=1)
    initial_parameters: list[OptimizationParameterSnapshot] = Field(
        default_factory=list
    )
    final_parameters: list[OptimizationParameterSnapshot] = Field(
        default_factory=list
    )
    targets_met: bool | None = None
    search_completed: bool = False
    search_phase: str | None = None
    stop_reason: str | None = None
    cancel_requested: bool = False
    error: str | None = None
    metric_semantics_version: str = METRIC_SEMANTICS_VERSION


class OptimizationApplyRequest(StrictModel):
    iteration_index: int | None = Field(default=None, ge=1)
    confirm: bool = False

    @model_validator(mode="after")
    def _require_confirmation(self) -> "OptimizationApplyRequest":
        if not self.confirm:
            raise ValueError("应用优化参数必须明确确认")
        return self


class OptimizationApplyResult(StrictModel):
    process_id: str
    process_version: int
    process_hash: str
    reliability_id: str
    reliability_revision: int
    reliability_hash: str
    applied_iteration: int
    applied_parameters: list[OptimizationParameterSnapshot] = Field(
        default_factory=list
    )
    process_created: bool
    reliability_created: bool


__all__ = [
    "METRIC_SEMANTICS_VERSION",
    "OPTIMIZATION_SCHEMA_VERSION",
    "OptimizationApplyRequest",
    "OptimizationApplyResult",
    "OptimizationIterationRecord",
    "OptimizationIterationSummary",
    "OptimizationJobManifest",
    "OptimizationParameterDefinition",
    "OptimizationParameterSnapshot",
    "OptimizationSampleRecord",
    "OptimizationParameterType",
    "OptimizationParameterValue",
    "OptimizationRequest",
    "OptimizationStatus",
    "OptimizationTargets",
]
