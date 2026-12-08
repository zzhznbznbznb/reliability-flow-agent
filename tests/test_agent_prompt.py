from __future__ import annotations

from pathlib import Path

from app.agent.requirements import (
    RequirementAnalysis,
    validate_requirement_analysis,
)
from app.agent.rpc_client import AGENT_APPEND_SYSTEM_PROMPT

ROOT = Path(__file__).resolve().parents[1]
SKILL = (
    ROOT
    / ".pi"
    / "skills"
    / "reliability-flow-modeling"
    / "SKILL.md"
).read_text(encoding="utf-8")
EXTENSION = (
    ROOT / ".pi" / "extensions" / "get-project-capabilities.ts"
).read_text(encoding="utf-8")


def _normalized(text: str) -> str:
    return " ".join(text.split())


def test_system_prompt_accepts_free_form_and_defers_unknowns() -> None:
    prompt = _normalized(AGENT_APPEND_SYSTEM_PROMPT)

    assert "free-form everyday language" in prompt
    assert "do not require a fixed template" in prompt
    assert "Infer the start, ordered tasks, decision branches" in prompt
    assert "Do not invent missing business logic or parameters" in prompt
    assert "Missing durations and other non-structural details may stay pending" in prompt
    assert "ask only the most important structural clarification" in prompt
    assert "never make the user restate a full template" in prompt


def test_skill_accepts_free_form_and_partial_requirements() -> None:
    skill = _normalized(SKILL)

    assert "## Free-form requirement intake" in skill
    assert "former eight-part structure" in skill
    assert "Accept complete paragraphs, bullet points" in skill
    assert "Missing durations, reliability parameters" in skill
    assert "Ask a blocking clarification only when the missing fact changes the graph structure" in skill
    assert "ask only the most important missing fact first" in skill


def test_skill_does_not_invent_business_relationships() -> None:
    skill = _normalized(SKILL)

    assert "If the user does not state how a fault is handled, do not add repair" in skill
    assert "If the user does not state where repair returns, do not choose a return target" in skill
    assert "If the user does not state a loop exit condition, do not invent one" in skill
    assert "do not classify it as a subprocess from its name alone" in skill
    assert "Never use `0` or `1` as a placeholder" in skill
    assert "Do not require the former eight-part template" in skill
    assert "Do not repeat the entire template" in skill


def test_actual_agent_prompt_sources_describe_free_form_intake() -> None:
    extension = _normalized(EXTENSION)

    assert "Do not require every duration before structural analysis" in extension
    assert "record it as a non-blocking ambiguity" in extension
    assert "never ask the user to restate the whole business description" in extension


def test_partial_linear_description_is_structurally_acceptable() -> None:
    analysis = RequirementAnalysis.model_validate(
        {
            "summary": "用户只描述了开始、准备工作和结束，没有提供持续时间。",
            "steps": [
                {"id": "start", "name": "开始", "kind": "start"},
                {"id": "prepare", "name": "准备", "kind": "task"},
                {"id": "end", "name": "结束", "kind": "end"},
            ],
            "branches": [
                {
                    "id": "start_prepare",
                    "from_step": "start",
                    "to_step": "prepare",
                    "kind": "normal",
                },
                {
                    "id": "prepare_end",
                    "from_step": "prepare",
                    "to_step": "end",
                    "kind": "normal",
                },
            ],
            "ambiguities": [
                {
                    "id": "missing_prepare_duration",
                    "question": "准备工作需要持续多久？",
                    "blocks_generation": False,
                }
            ],
        }
    )

    result = validate_requirement_analysis(analysis)

    assert result.valid is True
    assert analysis.blocking_ambiguities == []
    assert "requirement_task_missing_duration" not in {
        issue.code for issue in result.issues
    }


def test_skill_and_prompt_cover_weibull_and_repair_question() -> None:
    skill = _normalized(SKILL)
    prompt = _normalized(AGENT_APPEND_SYSTEM_PROMPT)
    extension = _normalized(EXTENSION)

    assert "Stage subprocess nodes are configurable" in skill
    assert "distribution=\"weibull\"" in skill
    assert "beta" in skill and "eta_unit" in skill
    assert "Do not invent `beta`, `eta`, `eta_unit`" in skill
    assert "Storage and duty stages share one cumulative failure exposure clock" in skill
    assert "Repair completion clarification" in skill
    assert "维修完成后重新检测" in skill
    assert "维修完成后不再检测" in skill
    assert "Do not call `validate_process_model`" in skill
    assert "If the user selects Weibull but omits beta, eta, or eta_unit, ask" in skill
    assert "If the answer is A" in skill
    assert "If the answer is B" in skill
    assert "If the user already stated the post-repair behavior, do not ask again" in skill

    assert "post-repair route" in prompt
    assert "Weibull" in prompt
    assert "never attach lambda to a Weibull stage" in prompt

    assert "current reliability-ir semantics" in extension
    assert "Weibull" in extension


def test_agent_contract_mentions_nested_time_and_real_condition_fields() -> None:
    skill = _normalized(SKILL)
    prompt = _normalized(AGENT_APPEND_SYSTEM_PROMPT)

    assert "process-ir/1.1" in skill
    assert "subflow.total_duration" in skill
    assert "test_detected" in skill
    assert "elapsed_days" in skill
    assert "repair -> stage activity" in skill
    assert "repair -> test" in skill
    assert "get_project_capabilities" in prompt
    assert "subflow.total_duration" in prompt
    assert "coverage" in prompt
    assert "elapsed_days" in prompt


def test_requirement_analysis_can_record_subflow_total_duration() -> None:
    analysis = RequirementAnalysis.model_validate(
        {
            "summary": "阶段总时长。",
            "steps": [
                {"id": "start", "name": "开始", "kind": "start"},
                {
                    "id": "sub",
                    "name": "贮存",
                    "kind": "subprocess",
                    "total_duration": 35,
                },
                {
                    "id": "s_start",
                    "name": "子开始",
                    "kind": "start",
                    "parent_id": "sub",
                },
                {
                    "id": "s_task",
                    "name": "贮存",
                    "kind": "task",
                    "parent_id": "sub",
                    "duration": 10,
                },
                {
                    "id": "s_end",
                    "name": "子结束",
                    "kind": "end",
                    "parent_id": "sub",
                },
                {"id": "end", "name": "结束", "kind": "end"},
            ],
            "branches": [
                {"id": "start_sub", "from_step": "start", "to_step": "sub", "kind": "normal"},
                {
                    "id": "sub_end",
                    "from_step": "sub",
                    "to_step": "end",
                    "kind": "normal",
                    "exit_step_id": "s_end",
                },
                {"id": "s_start_task", "from_step": "s_start", "to_step": "s_task", "kind": "normal"},
                {"id": "s_task_end", "from_step": "s_task", "to_step": "s_end", "kind": "normal"},
            ],
        }
    )
    parsed = analysis.steps[1]
    assert parsed.kind == "subprocess"
    assert parsed.total_duration == 35
    assert validate_requirement_analysis(analysis).valid is True
