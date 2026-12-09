"""Background job orchestration for automatic parameter optimization."""

from __future__ import annotations

import logging
import hashlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.analysis.service import simulate_and_evaluate
from app.domain.process_ir import ProcessDocument, ProcessSpec
from app.evaluation.evaluator import compute_reliability_hash
from app.domain.reliability_ir import ReliabilityDocument, ReliabilitySpec
from app.domain.reliability_validation import validate_reliability
from app.optimization.models import (
    METRIC_SEMANTICS_VERSION,
    OptimizationApplyRequest,
    OptimizationApplyResult,
    OptimizationIterationRecord,
    OptimizationIterationSummary,
    OptimizationJobManifest,
    OptimizationParameterSnapshot,
    OptimizationSampleRecord,
    OptimizationRequest,
    OptimizationStatus,
)
from app.optimization.parameters import (
    OptimizationParameterError,
    apply_parameters,
    build_parameter_catalog,
    resolve_selected_parameters,
    validate_candidate,
)
from app.optimization.search import (
    AdaptiveNeighborhoodSearch,
    STOP_NO_FEASIBLE_SOLUTION,
    STOP_NO_IMPROVEMENT,
    STOP_SEARCH_BUDGET_EXHAUSTED,
    STOP_TARGETS_MET_SEARCH_COMPLETE,
    STOP_USER_CANCELLED,
    order_parameter_definitions,
)
from app.optimization.store import OptimizationNotFound, OptimizationStore
from app.processes.store import ProcessStore
from app.reliability.store import ReliabilityStore
from app.simulation.config import SimulationConfig
from app.simulation.errors import SimulationRuntimeError, SimulationValidationError
from app.simulation.time_plan import TimePlanError, build_time_plan

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _availability_for_target(targets, overall) -> float | None:
    """Keep historical time targets distinct from new cutoff targets."""
    return overall.end_availability if targets.end_availability_min is not None else overall.readiness


def _simulation_config(
    request: OptimizationRequest,
    manifest: OptimizationJobManifest,
) -> SimulationConfig:
    return SimulationConfig(
        entity_count=request.entity_count,
        simulation_start=manifest.simulation_start,
        simulation_end=manifest.simulation_end,
        random_seed=request.base_seed,
        failure_policy=request.failure_policy,
        failure_sampling=request.failure_sampling,
        reliability_step=request.reliability_step,
        reliability_step_unit=request.reliability_step_unit,
        simulation_unit=request.simulation_unit,
    )


def _derived_seed(base_seed: int, sample_index: int) -> int:
    """Use the same deterministic sample seeds for every candidate."""

    payload = f"rfa-optimization-sample/2|{base_seed}|{sample_index}"
    return int.from_bytes(
        hashlib.blake2b(payload.encode("utf-8"), digest_size=8).digest(), "big"
    ) & ((1 << 63) - 1)


def _process_spec(process: ProcessDocument) -> ProcessSpec:
    payload = process.model_dump(mode="python", by_alias=True)
    for key in ("process_id", "version", "content_hash", "created_at"):
        payload.pop(key, None)
    return ProcessSpec.model_validate(payload)


def _reliability_spec(
    reliability: ReliabilityDocument,
    *,
    process_version: int,
    process_hash: str,
) -> ReliabilitySpec:
    payload = reliability.model_dump(mode="python", by_alias=True)
    for key in (
        "process_id",
        "reliability_id",
        "revision",
        "created_at",
    ):
        payload.pop(key, None)
    payload["process_version"] = process_version
    payload["process_hash"] = process_hash
    return ReliabilitySpec.model_validate(payload)


def _summary_from_record(
    record: OptimizationIterationRecord, *, best: bool
) -> OptimizationIterationSummary:
    return OptimizationIterationSummary(
        iteration_index=record.iteration_index,
        parameters=record.parameters,
        overall_reliability=record.overall_reliability,
        readiness=record.readiness,
        end_availability=record.end_availability,
        end_availability_time=record.evaluation.overall.end_availability_time,
        end_availability_basis=record.evaluation.overall.end_availability_basis,
        met=record.met,
        score=record.score,
        best=best,
        window_truncated=record.window_truncated,
        pending_entity_count=record.pending_entity_count,
        open_repair_count=record.open_repair_count,
        sample_count=record.sample_count,
    )


def _cutoff_state(simulation) -> dict[str, Any]:
    """Summarize work still open when the frozen window ends."""

    pending_entities = [
        entity
        for entity in simulation.entities
        if not entity.completed and not entity.stopped
    ]
    open_repairs = [
        record
        for entity in simulation.entities
        for record in entity.failure_records
        if not record.repaired
        and (
            record.detection_time is not None
            or record.repair_start_time is not None
        )
    ]
    pending_entity_count = len(pending_entities)
    open_repair_count = len(open_repairs)
    return {
        "window_truncated": bool(
            pending_entity_count or open_repair_count
        ),
        "pending_entity_count": pending_entity_count,
        "open_repair_count": open_repair_count,
        "pending_entity_ids": [
            entity.entity_id for entity in pending_entities
        ],
        "note": (
            "仿真在冻结窗口结束时仍有未完成任务或未完成维修；"
            "结果按现有硬截止语义保留截止时刻状态。"
            if pending_entity_count or open_repair_count
            else ""
        ),
    }


class OptimizationJobManager:
    def __init__(
        self,
        *,
        process_store: ProcessStore,
        reliability_store: ReliabilityStore,
        store: OptimizationStore,
        max_workers: int = 1,
    ) -> None:
        self.process_store = process_store
        self.reliability_store = reliability_store
        self.store = store
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="rfa-optimization"
        )
        self._cancel_requests: set[str] = set()

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=False)

    def mark_interrupted(self) -> int:
        return self.store.mark_interrupted()

    def create_job(
        self, process_id: str, request: OptimizationRequest
    ) -> OptimizationJobManifest:
        process = self.process_store.get(process_id, request.process_version)
        reliability = self.reliability_store.get(
            process_id, process.version, process.content_hash
        )
        if reliability is None:
            raise OptimizationParameterError(
                "reliability_not_bound",
                "当前 Process IR 版本没有绑定的 Reliability IR。",
            )

        catalog = build_parameter_catalog(
            process, reliability, request.simulation_unit
        )
        selected = resolve_selected_parameters(
            request.parameters,
            catalog,
            simulation_unit=request.simulation_unit,
        )
        selected_by_id = {item.parameter_id: item for item in catalog}
        selected_definitions = order_parameter_definitions(
            [selected_by_id[item.parameter_id] for item in selected]
        )
        initial_values = {item.parameter_id: item.value for item in selected}
        initial_snapshots = self._snapshots(
            selected_definitions, initial_values
        )

        candidate_process, candidate_reliability, _ = apply_parameters(
            process, reliability, selected
        )
        validate_candidate(
            candidate_process,
            candidate_reliability,
            simulation_unit=request.simulation_unit,
        )
        time_plan = build_time_plan(
            process,
            reliability,
            simulation_start=request.simulation_start,
            simulation_unit=request.simulation_unit,
        )

        job_id = f"opt_{uuid.uuid4().hex[:12]}"
        now = _utc_now()
        manifest = OptimizationJobManifest(
            job_id=job_id,
            status="pending",
            created_at=now,
            updated_at=now,
            process_id=process.process_id,
            process_version=process.version,
            process_hash=process.content_hash,
            reliability_id=reliability.reliability_id,
            reliability_revision=reliability.revision,
            reliability_hash=compute_reliability_hash(reliability),
            base_seed=request.base_seed,
            seed_strategy="common_samples_v2",
            simulation_unit=request.simulation_unit,
            entity_count=request.entity_count,
            simulation_start=time_plan.simulation_start,
            simulation_end=time_plan.simulation_end,
            simulation_total_time=time_plan.total_duration,
            time_plan=time_plan.as_dict(),
            targets=request.targets,
            metric_semantics_version=METRIC_SEMANTICS_VERSION,
            selected_parameters=selected_definitions,
            initial_parameters=initial_snapshots,
            max_iterations=request.max_iterations,
            samples_per_candidate=request.samples_per_candidate,
        )
        self.store.create_job(manifest)
        self._executor.submit(
            self._run_job,
            job_id,
            request,
            process,
            reliability,
            selected_definitions,
            initial_values,
            time_plan,
        )
        return manifest

    def get_manifest(self, job_id: str) -> OptimizationJobManifest:
        return self.store.get_manifest(job_id)

    def list_manifests(self) -> list[OptimizationJobManifest]:
        return self.store.list_manifests()

    def cancel(self, job_id: str) -> OptimizationJobManifest:
        manifest = self.store.get_manifest(job_id)
        if manifest.status in {
            "completed",
            "cancelled",
            "interrupted",
            "failed",
        }:
            return manifest
        self._cancel_requests.add(job_id)
        manifest.cancel_requested = True
        self.store.save_manifest(manifest)
        return manifest

    def _run_job(
        self,
        job_id: str,
        request: OptimizationRequest,
        process: ProcessDocument,
        reliability: ReliabilityDocument,
        selected_definitions: list,
        initial_values: dict[str, float],
        time_plan: Any,
    ) -> None:
        manifest = self.store.get_manifest(job_id)
        try:
            manifest.status = "running"
            manifest.started_at = _utc_now()
            self.store.save_manifest(manifest)
            config = _simulation_config(request, manifest)
            search = AdaptiveNeighborhoodSearch(
                definitions=selected_definitions,
                initial_values=initial_values,
                targets=request.targets,
                max_iterations=request.max_iterations or 0,
            )
            current_values = dict(initial_values)
            stop_reason: str | None = None

            iteration = 0
            while True:
                iteration += 1
                if request.max_iterations is not None and iteration > request.max_iterations:
                    stop_reason = STOP_SEARCH_BUDGET_EXHAUSTED
                    manifest.status = "completed"
                    break
                if (
                    job_id in self._cancel_requests
                    or self.store.get_manifest(job_id).cancel_requested
                ):
                    stop_reason = STOP_USER_CANCELLED
                    manifest.status = "cancelled"
                    break

                if iteration > 1:
                    proposed = search.propose()
                    if proposed is None:
                        stop_reason = (
                            search.stop_reason
                            or (
                                STOP_TARGETS_MET_SEARCH_COMPLETE
                                if search.feasible
                                else STOP_NO_FEASIBLE_SOLUTION
                            )
                        )
                        manifest.status = "completed"
                        break
                    current_values = proposed

                snapshots = self._snapshots(
                    selected_definitions, current_values
                )
                candidate_process, candidate_reliability, _ = apply_parameters(
                    process, reliability, snapshots
                )
                validate_candidate(
                    candidate_process,
                    candidate_reliability,
                    simulation_unit=request.simulation_unit,
                )
                samples: list[OptimizationSampleRecord] = []
                explanation = ""
                manifest.current_iteration = iteration
                manifest.current_sample = 0
                manifest.current_sample_target = request.samples_per_candidate
                self.store.save_manifest(manifest)
                for sample_index in range(1, request.samples_per_candidate + 1):
                    if (
                        job_id in self._cancel_requests
                        or self.store.get_manifest(job_id).cancel_requested
                    ):
                        stop_reason = STOP_USER_CANCELLED
                        manifest.status = "cancelled"
                        break
                    sample_config = config.model_copy(
                        update={
                            "random_seed": _derived_seed(
                                request.base_seed, sample_index
                            )
                        }
                    )
                    simulation, evaluation, explanation = simulate_and_evaluate(
                        candidate_process,
                        candidate_reliability,
                        sample_config,
                        evaluation_targets=request.targets.to_evaluation_targets()
                        if hasattr(request.targets, "to_evaluation_targets")
                        else self._evaluation_targets(request),
                    )
                    overall = evaluation.overall
                    samples.append(
                        OptimizationSampleRecord(
                            sample_index=sample_index,
                            random_seed=sample_config.random_seed,
                            overall_reliability=overall.overall_reliability,
                            readiness=overall.readiness,
                            end_availability=overall.end_availability,
                            simulation=simulation,
                            evaluation=evaluation,
                        )
                    )
                    manifest.current_sample = sample_index
                    manifest.completed_simulations += 1
                    self.store.save_manifest(manifest)
                if manifest.status == "cancelled":
                    break
                # The record retains the last full sample for compatibility;
                # candidate metrics below are means across every saved sample.
                simulation = samples[-1].simulation
                evaluation = samples[-1].evaluation
                cutoff = _cutoff_state(simulation)
                if manifest.runtime_semantic_version is None:
                    manifest.runtime_semantic_version = (
                        simulation.runtime_semantic_version
                    )
                overall_reliability = sum(item.overall_reliability for item in samples) / len(samples)
                readiness_values = [item.readiness for item in samples if item.readiness is not None]
                end_availability_values = [item.end_availability for item in samples if item.end_availability is not None]
                readiness = sum(readiness_values) / len(readiness_values) if readiness_values else None
                end_availability = sum(end_availability_values) / len(end_availability_values) if end_availability_values else None
                improved, score, met = search.observe(
                    values=current_values,
                    overall_reliability=overall_reliability,
                    readiness=readiness,
                    end_availability=end_availability,
                )
                best = bool(search.last_was_best)
                record = OptimizationIterationRecord(
                    iteration_index=iteration,
                    metric_semantics_version=manifest.metric_semantics_version,
                    parameters=snapshots,
                    random_seed=samples[-1].random_seed,
                    simulation_config=sample_config.model_dump(
                        mode="json", by_alias=True
                    ),
                    simulation_start=config.simulation_start,
                    simulation_end=float(config.simulation_end or 0.0),
                    simulation_total_time=time_plan.total_duration,
                    simulation=simulation,
                    evaluation=evaluation,
                    explanation=explanation,
                    overall_reliability=overall_reliability,
                    readiness=readiness,
                    end_availability=end_availability,
                    target_results=evaluation.targets,
                    met=met,
                    score=score.as_list(),
                    best=best,
                    decision={
                        "changed_parameters": [
                            item.parameter_id for item in snapshots
                        ],
                        "improved": improved,
                        "accepted_as_best": best,
                        "phase": search.phase,
                        "current_parameter_id": search.current_parameter_id,
                        "parameter_priority": [
                            item.parameter_id for item in search.definitions
                        ],
                    },
                    cutoff_pending=cutoff,
                    window_truncated=bool(cutoff["window_truncated"]),
                    pending_entity_count=int(cutoff["pending_entity_count"]),
                    open_repair_count=int(cutoff["open_repair_count"]),
                    sample_count=len(samples),
                    samples=samples,
                )
                summary = _summary_from_record(record, best=best)
                manifest.current_iteration = iteration
                manifest.completed_iterations = iteration
                manifest.iterations.append(summary)
                if best:
                    manifest.best_iteration = iteration
                    manifest.best_parameters = snapshots
                    manifest.best_overall_reliability = (
                        overall_reliability
                    )
                    manifest.best_readiness = readiness
                    manifest.best_end_availability = end_availability
                manifest.current_sample = 0
                manifest.current_sample_target = 0
                manifest.status = "running"
                self.store.save_manifest(manifest)

                if met:
                    stop_reason = "targets_met"
                    manifest.status = "completed"
                    break

                if search.finished:
                    stop_reason = search.stop_reason
                    manifest.status = "completed"
                    break

            if manifest.status == "running":
                manifest.status = "completed"
                if stop_reason is None:
                    if not search.feasible:
                        stop_reason = STOP_NO_FEASIBLE_SOLUTION
                    elif search.consecutive_no_improvement >= max(
                        3, 2 * len(selected_definitions)
                    ):
                        stop_reason = STOP_NO_IMPROVEMENT
                    else:
                        stop_reason = STOP_SEARCH_BUDGET_EXHAUSTED
            manifest.stop_reason = stop_reason
            manifest.search_phase = search.phase
            manifest.search_completed = bool(
                search.finished
                and search.stop_reason == STOP_TARGETS_MET_SEARCH_COMPLETE
            )
            manifest.targets_met = bool(
                search.feasible and search.best_targets_met
            )
            manifest.final_parameters = list(
                manifest.best_parameters or manifest.initial_parameters
            )
            manifest.finished_at = _utc_now()
            manifest.cancel_requested = False
            self.store.save_manifest(manifest)
        except (OptimizationParameterError, TimePlanError) as error:
            manifest.status = "failed"
            manifest.stop_reason = error.code
            manifest.error = error.message
            manifest.finished_at = _utc_now()
            self.store.save_manifest(manifest)
        except (SimulationValidationError, SimulationRuntimeError) as error:
            manifest.status = "failed"
            manifest.stop_reason = getattr(error, "code", "simulation_error")
            manifest.error = getattr(error, "message", str(error))
            manifest.finished_at = _utc_now()
            self.store.save_manifest(manifest)
        except Exception as error:  # pragma: no cover - defensive boundary
            logger.exception("Optimization job %s failed", job_id)
            manifest.status = "failed"
            manifest.stop_reason = "internal_error"
            manifest.error = str(error)
            manifest.finished_at = _utc_now()
            self.store.save_manifest(manifest)
        finally:
            self._cancel_requests.discard(job_id)

    @staticmethod
    def _snapshots(
        definitions: list, values: dict[str, float]
    ) -> list[OptimizationParameterSnapshot]:
        return [
            OptimizationParameterSnapshot(
                parameter_id=item.parameter_id,
                node_id=item.node_id,
                node_name=item.node_name,
                parameter_type=item.parameter_type,
                value=float(values[item.parameter_id]),
                unit=item.unit,
            )
            for item in definitions
        ]

    @staticmethod
    def _evaluation_targets(request: OptimizationRequest):
        from app.evaluation.models import EvaluationTargets

        return EvaluationTargets(
            overall_reliability_min=request.targets.overall_reliability_min,
            readiness_min=request.targets.readiness_min,
            end_availability_min=request.targets.end_availability_min,
        )

    def apply(
        self,
        job_id: str,
        request: OptimizationApplyRequest,
    ) -> OptimizationApplyResult:
        manifest = self.store.get_manifest(job_id)
        if manifest.status in {"pending", "running"}:
            raise OptimizationParameterError(
                "optimization_running",
                "优化任务尚未结束，不能应用参数。",
            )
        index = request.iteration_index or manifest.best_iteration
        if index is None:
            raise OptimizationNotFound(f"{job_id}#iteration")
        iteration = next(
            (
                item
                for item in manifest.iterations
                if item.iteration_index == index
            ),
            None,
        )
        if iteration is None:
            raise OptimizationNotFound(f"{job_id}#iteration")
        process = self.process_store.get(
            manifest.process_id, manifest.process_version
        )
        reliability = self.reliability_store.get(
            manifest.process_id,
            manifest.process_version,
            manifest.process_hash,
        )
        if reliability is None:
            raise OptimizationParameterError(
                "reliability_not_bound",
                "优化任务的原始 Reliability IR 已不存在。",
            )

        candidate_process, candidate_reliability, process_changed = (
            apply_parameters(process, reliability, iteration.parameters)
        )
        validate_candidate(
            candidate_process,
            candidate_reliability,
            simulation_unit=manifest.simulation_unit,
        )

        process_created = False
        if process_changed:
            updated_process, process_created = self.process_store.update(
                manifest.process_id,
                _process_spec(candidate_process),
                manifest.process_version,
            )
        else:
            updated_process = process

        spec = _reliability_spec(
            candidate_reliability,
            process_version=updated_process.version,
            process_hash=updated_process.content_hash,
        )
        validation = validate_reliability(updated_process, spec)
        if not validation.valid:
            raise OptimizationParameterError(
                "invalid_applied_reliability",
                "应用后的 Reliability IR 校验失败: "
                + "；".join(item.message for item in validation.errors),
            )
        updated_reliability, reliability_created = (
            self.reliability_store.save(updated_process, spec)
        )
        return OptimizationApplyResult(
            process_id=updated_process.process_id,
            process_version=updated_process.version,
            process_hash=updated_process.content_hash,
            reliability_id=updated_reliability.reliability_id,
            reliability_revision=updated_reliability.revision,
            reliability_hash=compute_reliability_hash(updated_reliability),
            applied_iteration=index,
            applied_parameters=iteration.parameters,
            process_created=process_created,
            reliability_created=reliability_created,
        )


__all__ = [
    "OptimizationJobManager",
    "OptimizationNotFound",
    "OptimizationStore",
]
