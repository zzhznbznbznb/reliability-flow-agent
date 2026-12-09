"""Web Agent HTTP API and Server-Sent Events bridge."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import Field

from app.agent.process_candidate import apply_coverage, validate_candidate
from app.agent.requirements import (
    RequirementAnalysis,
    validate_requirement_analysis,
)
from app.agent.rpc_client import PiRpcError, PiRpcUnavailable
from app.agent.session import (
    AgentAttachmentNotFound,
    AgentError,
    AgentSessionBusy,
    AgentSessionNotFound,
    AgentUnavailable,
)
from app.api.deps import get_agent_manager, get_experiment_store
from app.domain.process_ir import StrictModel
from app.experiments.store import ExperimentNotFound, ExperimentStore

router = APIRouter(prefix="/api/agent", tags=["agent"])
logger = logging.getLogger(__name__)


class AgentMessageRequest(StrictModel):
    message: str = Field(min_length=1, max_length=100000)
    context: dict[str, Any] | None = None
    attachment_ids: list[str] = Field(default_factory=list, max_length=1)


class SimulationResultRequest(StrictModel):
    result_id: str = Field(min_length=1, max_length=64)


class ProcessProposalValidationRequest(StrictModel):
    spec: Any
    analysis: dict[str, Any] | None = None


_MERMAID_SUFFIXES = (".mmd", ".mermaid", ".txt")
_MAX_MERMAID_BYTES = 128 * 1024
_MAX_MERMAID_CHARACTERS = 60_000


@router.post("/requirements/analyze")
def analyze_requirements(
    analysis: RequirementAnalysis,
) -> dict[str, Any]:
    result = validate_requirement_analysis(analysis)
    payload = analysis.model_dump(mode="json")
    return {
        "valid": result.valid,
        "issues": [issue.model_dump(mode="json") for issue in result.issues],
        "analysis": payload,
        "step_count": len(analysis.steps),
        "branch_count": len(analysis.branches),
        "ambiguity_count": len(analysis.ambiguities),
        "blocking_count": len(analysis.blocking_ambiguities),
    }


@router.post("/processes/validate")
def validate_process_proposal(
    body: ProcessProposalValidationRequest,
) -> dict[str, Any]:
    """Validate a Process IR proposal and return requirement coverage.

    The extension uses this endpoint instead of the public process validation
    endpoint so the Agent sees missing steps/branches and total_duration
    mismatches, not only structural errors.
    """

    validation, parsed = validate_candidate(body.spec)
    analysis = None
    analysis_result = None
    if body.analysis is not None:
        try:
            analysis = RequirementAnalysis.model_validate(body.analysis)
        except Exception as error:
            issues = list(validation.get("issues") or [])
            issues.append(
                {
                    "severity": "error",
                    "code": "requirement_analysis_invalid",
                    "message": f"需求分析结构不合法: {error}",
                    "node_id": None,
                    "edge_id": None,
                    "field": "requirement_analysis",
                }
            )
            validation = dict(validation)
            validation["issues"] = issues
            validation["valid"] = False
            validation["coverage"] = None
        else:
            analysis_result = validate_requirement_analysis(analysis)
            if not analysis_result.valid:
                issues = list(validation.get("issues") or [])
                issues.extend(
                    {
                        "severity": issue.severity,
                        "code": issue.code,
                        "message": issue.message,
                        "node_id": None,
                        "edge_id": None,
                        "step_id": issue.step_id,
                        "branch_id": issue.branch_id,
                        "field": "requirement_analysis",
                    }
                    for issue in analysis_result.issues
                )
                validation = dict(validation)
                validation["issues"] = issues
                validation["valid"] = False
                validation["coverage"] = None
            else:
                validation, _coverage = apply_coverage(
                    validation, analysis, parsed
                )

    payload = dict(validation)
    payload["analysis_valid"] = (
        analysis_result.valid if analysis_result is not None else None
    )
    return payload


def _simulation_event_summary(record) -> dict[str, Any]:
    simulation = record.simulation
    evaluation = record.evaluation
    overall = evaluation.overall
    return {
        "result_id": record.result_id,
        "process_id": record.process_id,
        "process_version": record.process_version,
        "process_hash": record.process_hash,
        "reliability_revision": record.reliability_revision,
        "reliability_hash": record.reliability_hash,
        "simulation": {
            "entity_count": simulation.entity_count,
            "simulation_end": simulation.simulation_end,
            "random_seed": simulation.random_seed,
            "total_failure_count": simulation.total_failure_count,
            "completed_count": simulation.completed_count,
            "stopped_count": simulation.stopped_count,
            "reliability_sample_count": simulation.reliability_sample_count,
        },
        "evaluation": {
            "target_status": evaluation.target_status,
            "overall_reliability": overall.overall_reliability,
            "usage_availability": overall.mean_entity_availability,
            "end_availability": overall.end_availability,
            "total_failure_count": overall.total_failure_count,
            "total_repair_count": overall.total_repair_count,
            "completed_entity_count": overall.completed_entity_count,
            "unfinished_entity_count": overall.unfinished_entity_count,
            "warning_count": len(evaluation.warnings),
        },
    }


def _sse(event: dict[str, Any]) -> str:
    payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
    return (
        f"id: {event.get('seq', 0)}\n"
        f"event: {event.get('type', 'message')}\n"
        f"data: {payload}\n\n"
    )


def _agent_error(exc: Exception) -> HTTPException:
    if isinstance(exc, AgentSessionNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, AgentSessionBusy):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, AgentAttachmentNotFound):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, (PiRpcUnavailable, AgentUnavailable)):
        return HTTPException(status_code=503, detail=str(exc))
    if isinstance(exc, (PiRpcError, AgentError)):
        return HTTPException(status_code=502, detail=str(exc))
    logger.exception("Unexpected Agent API error", exc_info=exc)
    return HTTPException(
        status_code=500,
        detail=f"Agent 服务初始化失败（{type(exc).__name__}）: {exc}",
    )


@router.get("/health")
def agent_health(manager=Depends(get_agent_manager)) -> dict[str, Any]:
    return manager.health()


@router.get("/sessions")
def list_agent_sessions(manager=Depends(get_agent_manager)) -> dict[str, Any]:
    sessions = [
        {
            "session_id": item["session_id"],
            "status": item["status"],
            "created_at": item["created_at"],
            "last_activity": item["last_activity"],
            "current_task_id": item["current_task_id"],
        }
        for item in manager.list_sessions()
    ]
    return {"sessions": sessions}


@router.post("/sessions")
async def create_agent_session(
    manager=Depends(get_agent_manager),
) -> dict[str, Any]:
    try:
        session = await manager.create_session()
    except Exception as exc:
        raise _agent_error(exc) from exc
    return session.snapshot()


@router.get("/sessions/{session_id}")
def get_agent_session(
    session_id: str,
    manager=Depends(get_agent_manager),
) -> dict[str, Any]:
    try:
        return manager.get_session(session_id).snapshot()
    except Exception as exc:
        raise _agent_error(exc) from exc


@router.post("/sessions/{session_id}/messages", status_code=202)
async def send_agent_message(
    session_id: str,
    body: AgentMessageRequest,
    manager=Depends(get_agent_manager),
) -> dict[str, Any]:
    try:
        task = await manager.send_message(
            session_id, body.message, body.context, body.attachment_ids
        )
    except Exception as exc:
        raise _agent_error(exc) from exc
    return {
        "session_id": session_id,
        "task_id": task.task_id,
        "status": task.status,
    }


@router.post("/sessions/{session_id}/attachments", status_code=201)
async def upload_agent_mermaid_attachment(
    session_id: str,
    file: UploadFile = File(...),
    manager=Depends(get_agent_manager),
) -> dict[str, Any]:
    """Accept one UTF-8 Mermaid file for the next message in this session."""
    filename = file.filename or "workflow.mmd"
    if not filename.lower().endswith(_MERMAID_SUFFIXES):
        raise HTTPException(
            status_code=415,
            detail="仅支持 Mermaid 纯文本文件：.mmd、.mermaid 或 .txt。",
        )
    try:
        raw = await file.read(_MAX_MERMAID_BYTES + 1)
        if len(raw) > _MAX_MERMAID_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"Mermaid 文件不能超过 {_MAX_MERMAID_BYTES} 字节。",
            )
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=422,
            detail="Mermaid 文件必须使用 UTF-8 编码。",
        ) from exc
    finally:
        await file.close()
    if not content.strip():
        raise HTTPException(status_code=422, detail="Mermaid 文件不能为空。")
    if len(content) > _MAX_MERMAID_CHARACTERS:
        raise HTTPException(
            status_code=413,
            detail=f"Mermaid 文件不能超过 {_MAX_MERMAID_CHARACTERS} 个字符。",
        )
    try:
        attachment = manager.get_session(session_id).add_attachment(
            filename=filename, content=content
        )
    except Exception as exc:
        raise _agent_error(exc) from exc
    return {
        "attachment_id": attachment.attachment_id,
        "filename": attachment.filename,
        "char_count": len(content),
    }


@router.post("/sessions/{session_id}/simulation-results")
def record_simulation_result(
    session_id: str,
    body: SimulationResultRequest,
    manager=Depends(get_agent_manager),
    experiment_store: ExperimentStore = Depends(get_experiment_store),
) -> dict[str, Any]:
    """Publish a real persisted experiment result to the Agent event stream.

    The browser references an already stored experiment. The backend loads the
    record itself, so a client cannot inject fabricated metrics.
    """

    try:
        session = manager.get_session(session_id)
        record = experiment_store.get(body.result_id)
    except ExperimentNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise _agent_error(exc) from exc

    summary = _simulation_event_summary(record)
    event = session.emit(
        "simulation_result",
        summary,
        task_id=session.current_task_id,
    )
    session.last_simulation_result = summary
    return {"recorded": True, "result_id": record.result_id, "event": event}


@router.post("/sessions/{session_id}/cancel")
async def cancel_agent_task(
    session_id: str,
    manager=Depends(get_agent_manager),
) -> dict[str, Any]:
    try:
        return await manager.cancel(session_id)
    except Exception as exc:
        raise _agent_error(exc) from exc


@router.delete("/sessions/{session_id}")
async def delete_agent_session(
    session_id: str,
    manager=Depends(get_agent_manager),
) -> dict[str, Any]:
    try:
        await manager.delete_session(session_id)
    except Exception as exc:
        raise _agent_error(exc) from exc
    return {"closed": True, "session_id": session_id}


@router.get("/sessions/{session_id}/events")
async def agent_events(
    session_id: str,
    request: Request,
    last_event_id: int | None = Query(default=None, ge=0),
    manager=Depends(get_agent_manager),
) -> StreamingResponse:
    try:
        session = manager.get_session(session_id)
    except Exception as exc:
        raise _agent_error(exc) from exc

    raw_last_id = request.headers.get("last-event-id")
    if raw_last_id:
        try:
            last_event_id = int(raw_last_id)
        except ValueError:
            pass

    async def event_stream():
        queue = session.subscribe()
        try:
            yield "retry: 2000\n\n"
            for event in session.events_since(last_event_id):
                yield _sse(event)

            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if event is None:
                    break
                yield _sse(event)
        finally:
            session.unsubscribe(queue)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


__all__ = ["router"]
