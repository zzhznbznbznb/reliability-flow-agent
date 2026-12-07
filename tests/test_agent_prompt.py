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
    assert "requirement_task_missing_duration" in {
        issue.code for issue in result.issues
    }
