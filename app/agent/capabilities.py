"""Machine-readable runtime and modeling contract for the Agent.

This module is the single backend-owned source of truth exposed to the Pi
extension. Prompt/Skill text is guidance; this contract is what the Agent must
read before proposing a Process IR.
"""

from __future__ import annotations

from typing import Any, get_args

from app.domain.process_ir import (
    SCHEMA_VERSION,
    ConditionOp,
    EdgeKind,
    EffectOp,
    NodeType,
)
from app.domain.reliability_ir import ModuleType
from app.domain.validation import BUILTIN_CONDITION_FIELDS

PROCESS_IR_VERSIONS = ["process-ir/1.0", "process-ir/1.1"]
UNSUPPORTED_CONDITION_FIELDS = [
    "elapsed_days",
    "stage_elapsed",
    "elapsed_time",
    "sim_time",
    "round",
    "node_visits",
]


def runtime_contract() -> dict[str, Any]:
    """Return the current, actual Agent-visible Process IR/Runtime contract."""

    return {
        "process_ir": {
            "default_schema_version": SCHEMA_VERSION,
            "schema_versions": PROCESS_IR_VERSIONS,
            "nested_requires": "process-ir/1.1",
            "node_types": list(get_args(NodeType)),
            "edge_kinds": list(get_args(EdgeKind)),
            "condition_operators": list(get_args(ConditionOp)),
            "effect_operators": list(get_args(EffectOp)),
            "condition_fields": sorted(BUILTIN_CONDITION_FIELDS),
            "additional_condition_fields": {
                "attributes.<name>": (
                    "Custom attributes. They must be written by task outcomes; "
                    "static set_attribute effects alone are not a detection result."
                ),
                "node_visits.<node_id>": (
                    "Visit count for a specific node. This is not a time or "
                    "round-based business condition."
                ),
            },
            "task_time_rules": {
                "ordinary_task": (
                    "No duration required; empty duration means zero time."
                ),
                "test": (
                    "No duration or test_time required; empty test_time means "
                    "zero time."
                ),
                "repair": "duration required at top level or nested.",
                "stage_activity": (
                    "duration required for activities inside a storage/duty "
                    "stage subprocess."
                ),
                "stage_subprocess": (
                    "subflow.total_duration required for storage/duty stages; "
                    "it is independent of child activity durations."
                ),
            },
            "unsupported_condition_fields": UNSUPPORTED_CONDITION_FIELDS,
            "condition_notes": {
                "node_visits": "Must include a concrete node id. Never use bare node_visits.",
                "unavailable_time": "Cumulative downtime from actual failure through repair, including time before detection.",
                "test_detected": "Runtime detection result written by a configured test module.",
                "last_test_detected": "Latest Runtime detection result.",
            },
            "subprocess": {
                "type": "subprocess",
                "requires_schema_version": "process-ir/1.1",
                "must_have_subflow": True,
                "must_not_have_duration": True,
                "must_not_have_outcomes": True,
                "subflow_fields": [
                    "start_node_id",
                    "end_node_ids",
                    "nodes",
                    "edges",
                    "guards",
                    "total_duration",
                ],
                "total_duration": {
                    "meaning": (
                        "Wall-clock time from subprocess entry to mandatory exit; "
                        "not the sum of child task durations and not a fixed "
                        "number of rounds. Required for storage/duty stages."
                    ),
                    "optional": False,
                    "required_for_stage": True,
                    "must_be_positive": True,
                    "requires_reliability_stage": True,
                    "requires_exactly_one_test_and_repair": True,
                    "exit_checkpoints": [
                        "test completion decision",
                        "repair completion",
                    ],
                    "repair_in_progress": (
                        "Wait for repair completion, then exit if the deadline "
                        "has been reached."
                    ),
                },
            },
        },
        "runtime": {
            "stage_lifecycle": {
                "applies_to": "subprocess configured as Reliability IR stage",
                "requires": {
                    "exactly_one_test_module": True,
                    "exactly_one_repair_node": True,
                    "test_connects_to_decision": True,
                },
                "no_fault": (
                    "Return to the configured stage task until total_duration "
                    "is reached; then exit the subprocess through its mapped end."
                ),
                "fault": (
                    "After detection, enter the configured repair node. When "
                    "repair completes, follow the repair task's explicit "
                    "Process IR outgoing edge: repair->test means retest; "
                    "repair->stage activity means resume that activity."
                ),
                "total_duration": (
                    "Checked at test/repair completion checkpoints. A stage or "
                    "test task may be capped at the remaining stage time; repair "
                    "is allowed to finish before the exit."
                ),
                "exposure_reset": (
                    "Every completed repair task clears the shared cumulative "
                    "failure exposure for all stages, for exponential and "
                    "Weibull alike, without clearing historical counters."
                ),
            },
            "non_stage_subprocess": (
                "Executes as a normal nested process. total_duration has no "
                "runtime effect unless the subprocess is a Reliability IR stage."
            ),
            "hard_limits": {
                "max_node_visits": "guards.max_node_visits, capped by Runtime limits",
                "simulation_end": "the simulation window is still a hard cutoff",
            },
        },
        "reliability_ir": {
            "binding": (
                "A ReliabilityDocument is bound to an exact process_id, "
                "process_version, and process_hash. A new Process IR version "
                "does not automatically inherit an old Reliability revision."
            ),
            "module_types": list(get_args(ModuleType)),
            "distributions": ["exponential", "weibull"],
            "notes": [
                "lambda belongs to exponential stage modules and is expressed "
                "in lambda_unit.",
                "Weibull stages use beta/eta/eta_unit and never lambda.",
                "test modules carry detection_rate (Ft), never lambda.",
                "Storage and duty stage modules share one cumulative exposure "
                "clock; repair completion resets it.",
                "Exponential stage sampling draws independently at each step "
                "against conditional interval risk 1-exp(-lambda*step_duration). "
                "Weibull stages retain cumulative exposure sampling.",
                "Runtime semantic version stepwise-exponential-conditional/3.0 "
                "identifies this mixed sampling rule.",
            ],
        },
        "agent_rules": {
            "must_read_before_modeling": [
                "get_project_capabilities",
                "get_process_ir_schema",
            ],
            "long_requirement_requires_analysis": True,
            "coverage_required": True,
            "structure_valid_does_not_imply_business_coverage": True,
            "do_not_invent_fault_results": True,
            "do_not_convert_total_duration_to_rounds": True,
            "repair_return_requires_user_confirmation": True,
        },
    }


__all__ = [
    "PROCESS_IR_VERSIONS",
    "UNSUPPORTED_CONDITION_FIELDS",
    "runtime_contract",
]
