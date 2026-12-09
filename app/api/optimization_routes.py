"""HTTP API for automatic parameter optimization."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import (
    get_optimization_manager,
    get_process_store,
    get_reliability_store,
)
from app.optimization.jobs import OptimizationJobManager
from app.optimization.models import (
    OptimizationApplyRequest,
    OptimizationApplyResult,
    OptimizationJobManifest,
    OptimizationRequest,
)
from app.optimization.parameters import (
    OptimizationParameterError,
    build_parameter_catalog,
)
from app.optimization.store import OptimizationNotFound
from app.processes.store import ProcessStore, VersionConflict
from app.reliability.store import ReliabilityStore
from app.simulation.time_plan import TimePlanError

router = APIRouter(tags=["optimization"])


def _error(error: Exception) -> HTTPException:
    if isinstance(error, OptimizationNotFound):
        return HTTPException(status_code=404, detail=str(error))
    if isinstance(error, OptimizationParameterError):
        status = 409 if error.code == "reliability_not_bound" else 400
        return HTTPException(status_code=status, detail=error.as_dict())
    if isinstance(error, TimePlanError):
        return HTTPException(status_code=400, detail=error.as_dict())
    if isinstance(error, VersionConflict):
        return HTTPException(
            status_code=409,
            detail={
                "code": "process_version_conflict",
                "message": "应用优化参数时 Process IR 版本已变化。",
                "expected_version": error.expected,
                "current_version": error.actual,
            },
        )
    return HTTPException(status_code=400, detail={"message": str(error)})


def _manifest_payload(manifest: OptimizationJobManifest) -> dict[str, Any]:
    return {
        "job_id": manifest.job_id,
        "process_id": manifest.process_id,
        "process_version": manifest.process_version,
        "process_hash": manifest.process_hash,
        "status": manifest.status,
        "current_iteration": manifest.current_iteration,
        "max_iterations": manifest.max_iterations,
        "samples_per_candidate": manifest.samples_per_candidate,
        "base_seed": manifest.base_seed,
        "seed_strategy": manifest.seed_strategy,
        "completed_iterations": manifest.completed_iterations,
        "completed_simulations": manifest.completed_simulations,
        "current_sample": manifest.current_sample,
        "current_sample_target": manifest.current_sample_target,
        "iteration_summaries": [
            item.model_dump(mode="json") for item in manifest.iterations
        ],
        "best_iteration": manifest.best_iteration,
        "best_parameters": [
            item.model_dump(mode="json") for item in manifest.best_parameters
        ],
        "best_overall_reliability": manifest.best_overall_reliability,
        "best_readiness": manifest.best_readiness,
        "best_end_availability": manifest.best_end_availability,
        "initial_parameters": [
            item.model_dump(mode="json") for item in manifest.initial_parameters
        ],
        "final_parameters": [
            item.model_dump(mode="json") for item in manifest.final_parameters
        ],
        "targets_met": manifest.targets_met,
        "search_completed": manifest.search_completed,
        "search_phase": manifest.search_phase,
        "stop_reason": manifest.stop_reason,
        "error": manifest.error,
        "targets": manifest.targets.model_dump(mode="json"),
        "runtime_semantic_version": manifest.runtime_semantic_version,
        "selected_parameters": [
            item.model_dump(mode="json")
            for item in manifest.selected_parameters
        ],
        "simulation_start": manifest.simulation_start,
        "simulation_unit": manifest.simulation_unit,
        "simulation_end": manifest.simulation_end,
        "simulation_total_time": manifest.simulation_total_time,
        "time_plan": manifest.time_plan,
        "metric_semantics_version": manifest.metric_semantics_version,
    }


@router.get("/api/processes/{process_id}/optimization-parameters")
def list_optimization_parameters(
    process_id: str,
    version: int | None = Query(default=None, ge=1),
    simulation_unit: str = Query(default="day"),
    process_store: ProcessStore = Depends(get_process_store),
    reliability_store: ReliabilityStore = Depends(get_reliability_store),
) -> dict[str, Any]:
    process = process_store.get(process_id, version)
    reliability = reliability_store.get(
        process_id, process.version, process.content_hash
    )
    if reliability is None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "reliability_not_bound",
                "message": "当前 Process IR 版本没有绑定的 Reliability IR。",
            },
        )
    catalog = build_parameter_catalog(
        process, reliability, simulation_unit
    )
    return {
        "process": {
            "process_id": process.process_id,
            "version": process.version,
            "content_hash": process.content_hash,
        },
        "reliability": {
            "reliability_id": reliability.reliability_id,
            "revision": reliability.revision,
        },
        "parameters": [
            item.model_dump(mode="json") for item in catalog
        ],
    }


@router.post("/api/processes/{process_id}/optimizations", status_code=202)
def create_optimization(
    process_id: str,
    request: OptimizationRequest,
    manager: OptimizationJobManager = Depends(get_optimization_manager),
) -> dict[str, Any]:
    try:
        manifest = manager.create_job(process_id, request)
    except Exception as error:
        raise _error(error) from error
    return _manifest_payload(manifest)


@router.get("/api/optimizations/{job_id}")
def get_optimization(
    job_id: str,
    manager: OptimizationJobManager = Depends(get_optimization_manager),
) -> dict[str, Any]:
    try:
        manifest = manager.get_manifest(job_id)
    except OptimizationNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return _manifest_payload(manifest)


@router.get("/api/optimizations")
def list_optimizations(
    process_id: str | None = Query(default=None),
    process_version: int | None = Query(default=None, ge=1),
    manager: OptimizationJobManager = Depends(get_optimization_manager),
) -> dict[str, Any]:
    manifests = manager.list_manifests()
    if process_id is not None:
        manifests = [
            item for item in manifests if item.process_id == process_id
        ]
    if process_version is not None:
        manifests = [
            item
            for item in manifests
            if item.process_version == process_version
        ]
    return {
        "optimizations": [_manifest_payload(item) for item in manifests]
    }


@router.post("/api/optimizations/{job_id}/cancel")
def cancel_optimization(
    job_id: str,
    manager: OptimizationJobManager = Depends(get_optimization_manager),
) -> dict[str, Any]:
    try:
        manifest = manager.cancel(job_id)
    except OptimizationNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return _manifest_payload(manifest)


@router.post("/api/optimizations/{job_id}/apply")
def apply_optimization(
    job_id: str,
    request: OptimizationApplyRequest,
    manager: OptimizationJobManager = Depends(get_optimization_manager),
) -> OptimizationApplyResult:
    try:
        return manager.apply(job_id, request)
    except Exception as error:
        raise _error(error) from error


__all__ = ["router"]
