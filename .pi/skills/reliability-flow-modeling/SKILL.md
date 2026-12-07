---
name: reliability-flow-modeling
description: Understand natural-language business process and reliability modeling requests for reliability-flow-agent, including Process IR, Reliability IR, simulation, and evaluation workflows.
---

# Reliability Flow Modeling

This project converts natural-language business process requirements into a
Process IR model. Reliability IR is separate; the project's Python Runtime is
the authoritative simulation engine, and Evaluation reports results from that
runtime.

## Free-form requirement intake

Users describe business processes in everyday language. Do not require a fixed
template, the former eight-part structure, or process-modeling terms. Accept
complete paragraphs, bullet points, colloquial wording, and partial
descriptions.

1. Infer the structure from the described business reality: start, ordered
   tasks, decision points and branches, fault handling, repair and its return
   target, repeated execution, independent work phases and their parent
   process, and end conditions. A user does not need to say "loop",
   "subprocess", "normal exit", or "failure exit"; infer these only when the
   described activities, transitions, or nesting make the relationship
   explicit.
2. Never invent business logic to fill a gap. If the user does not state how a
   fault is handled, do not add repair. If the user does not state where repair
   returns, do not choose a return target. If the user does not state a loop
   exit condition, do not invent one. If a phase's internal steps or parent
   relation are unclear, do not classify it as a subprocess from its name alone.
3. Keep unknown non-structural details pending instead of refusing to model.
   Missing durations, reliability parameters, and other later-configurable
   values do not by themselves block a structurally complete flow. Record them
   as pending or as non-blocking ambiguities and let the later modeling step
   prompt the user. Ask a blocking clarification only when the missing fact
   changes the graph structure, such as an unknown branch target, missing start
   or end, or unclear nesting.
4. When clarification is necessary, ask only the most important missing fact
   first. Do not repeat the whole template or demand every missing field at
   once.
5. Keep the existing Process IR, Reliability IR, subprocess, and domain rules.
   Free-form input changes how the requirement is understood, not the target
   model semantics.

## Long requirement extraction protocol

A long request can contain many activities, branches, exception paths and loops.
Do not jump straight from prose to Process IR. Use this two-stage workflow:

1. **Extract a complete requirement graph.** Call `analyze_requirements` before
   `validate_process_model` when the request contains more than three business
   steps, a full business narrative, or any branch/loop/exception path.
2. Enumerate every explicitly named business activity as a `task`, every
   explicit judgement point as a `decision`, and the structural start/end as
   `start`/`end`. Preserve the user's order.
3. Use the exact Process IR node id that you will later use as `RequirementStep.id`.
   Do not rename a step between analysis and Process IR.
4. The analysis must already be a Process IR blueprint:
   - A business activity with a duration is a `task`.
   - A judgement point is a separate `decision` with `duration=null`.
   - Do not mark a timed detection or test as a `decision`. Model it as a
     `task` plus a separate `decision` step when a branch is needed.
   - If you add a structural decision node in the Process IR, add it to the
     analysis too. Do not silently insert nodes only in the final IR.
5. List every explicit ordering as a `normal` branch, every stated predicate as
   `conditional`, every fallback as `default`, every fault/abnormal route as
   `failure`, and every return/back edge as a branch with `loop=true`.
   - `decision` can only use `conditional` and `default` exits.
   - Every `decision` needs at least one `conditional` and one `default` exit.
   - Every `task` with conditional exits needs a `default` exit.
   - A single task exit must be `normal`; multiple task exits use
     `conditional + default` or `normal + failure`.
   - Every `conditional` branch must have a non-empty condition description.
6. Put every missing task duration, missing predicate, missing fallback or
   unclear target into `ambiguities`. Set `blocks_generation=true` only when the
   missing fact changes the graph structure; a missing duration alone is a
   non-blocking pending value. Never use `0` or `1` as a placeholder for an
   unknown duration or probability.
   - If a conditional or default target is not explicitly stated, it is a
     missing relation, not an invitation to reuse a repair or another branch.
     Treat it as a blocking ambiguity and ask the user. For example, do not
     assume that a failed second test reuses the first test's repair path.
7. If there are blocking ambiguities, ask first about the most important
   missing structural facts. Do not repeat the entire template, dump every
   pending non-structural value, or call `validate_process_model` while a
   blocking fact is unresolved, and do not invent values.
8. Otherwise build the Process IR from the exact analyzed step and branch ids.
   Every analyzed step must become a node; every analyzed branch must become an
   edge. The backend rejects candidates that drop analyzed steps, miss analyzed
   branches, add unanalyzed task/decision nodes, or leave blocking ambiguities.
9. `analyze_requirements` now validates the analysis as a Process IR blueprint.
   If it returns `valid=false`, fix the analysis and resubmit it. Do not proceed
   to `validate_process_model` until the analysis is valid.
10. If `validate_process_model` returns any `requirement_*` coverage issue,
    reconcile the analysis and the IR. If you inserted a decision node, add it
    to the analysis and split the affected branch. Never delete the requirement
    or merely loosen the IR to silence the issue.
11. Never shorten a long requirement to a few representative nodes. A candidate
    is incomplete until every named activity and every stated relation is
    represented.

## Current Process IR contract

Use the existing `process-ir/1.0` structure. A complete model has these
top-level fields:

```json
{
  "schema_version": "process-ir/1.0",
  "name": "Process name",
  "description": "",
  "status_catalog": [],
  "start_node_id": "start",
  "end_node_ids": ["end"],
  "nodes": [],
  "edges": [],
  "guards": {"max_node_visits": 10000}
}
```

Only the process `name` is structurally required by Pydantic; the semantic
validator additionally requires a start node, at least one end node, valid
references, and a connected path. Do not omit semantic requirements just
because a field has a schema default.

### Nodes

Supported `type` values are exactly `start`, `task`, `decision`, and `end`.
Each node has `id`, `type`, and `name`; optional fields are `description`,
`position`, `duration`, `status_on_enter`, `status_on_complete`, `on_enter`,
`on_complete`, and `outcomes`.

- IDs for nodes, edges, outcomes, and statuses must match
  `^[A-Za-z][A-Za-z0-9_-]{0,63}$`.
- `task.duration` is a non-negative number when provided. Structural modeling
  may leave it null for an unknown duration; the value must be supplied before
  simulation. Duration is measured in natural days.
- Non-task nodes must not have `duration`.
- `position`, if supplied, has numeric `x` and `y`.
- `outcomes` are only allowed on task nodes. Do not invent outcome sampling,
  status changes, or effects unless the requirement describes them.
- Process IR contains business-flow data, not reliability parameters. Never
  add `lambda`, `participates`, `reliability`, `distribution`, or
  `lambda_unit` to it.

### Edges and flow structure

Edges use `id`, `from`, `to`, `kind`, optional `label`, `priority`, and
`condition`. Supported kinds are exactly `normal`, `conditional`, `default`,
and `failure`.

- Include exactly one `start` node and set `start_node_id` to its ID. It has no
  incoming edge and exactly one `normal` outgoing edge.
- List every `end` node ID in `end_node_ids`. End nodes have no outgoing edge
  and must have an incoming edge.
- Every node must be reachable from the start and able to reach an end.
- A `decision` has at least two outgoing edges, at least one `conditional`
  edge, and a `default` fallback. It must not use `normal` or `failure` edges.
- A `conditional` edge requires `condition`; other edge kinds must not carry a
  condition.
- A task with one outgoing edge uses `normal`. Multiple task exits may be
  `conditional + default` or `normal + failure`. Conditional task exits require
  a default fallback.
- A default edge means the fallback path; do not use it to imply a business
  outcome the user did not specify.
- Cycles require an exit and a `decision` in the cycle. A cycle exit condition
  that uses an attribute must have that attribute written within the cycle.

Condition operators are `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`,
`exists`, `is_null`, `and`, `or`, and `not`. A comparison uses `field` and,
except for `exists` and `is_null`, `value`. Logical conditions use
`conditions`; `not` has exactly one child.

Supported condition fields are `entity_id`, `currently_failed`,
`ever_failed`, `failure_count`, `repair_count`, `current_status`,
`attributes.<name>`, and `node_visits.<node_id>`. Do not invent attributes to
make a branch work. Attribute conditions must refer to attributes written by
task outcomes or effects; an unwritten attribute produces a backend warning.
Condition depth is limited to 8, with at most 64 conditions.

`status_catalog`, effects, and task outcomes are optional model features, not
implicit defaults. If a business rule needs one and the requirement does not
specify it, ask instead of fabricating it.

## Natural language to Process IR

1. For a long narrative, first follow the Long requirement extraction protocol
   and keep the returned step/branch ids unchanged while building the model.
2. Extract the explicitly named process steps and preserve their user-given
   order. Map each described activity to a `task`; add `start`, `end`, or
   `decision` nodes only as required by the described flow and the IR contract.
3. Record each explicit duration as a numeric `task.duration` in natural days.
   If a duration is not stated, leave it null and keep it as a pending value;
   never guess one. Convert another unit only when the user's unit is clear,
   and explain the conversion.
4. Translate stated sequential relationships into `normal` edges. For each
   branch, identify the decision point, each stated predicate, its destination,
   and a fallback. Ask when a predicate, its data source, or a target is
   structurally unclear. Do not invent business outcomes, probabilities,
   attributes, or effects. A branch the user did not describe must not be added.
5. `start_node_id` and `end_node_ids` describe the graph's structural start and
   ends; they are not fields for custom business start/end conditions. Ask
   when a user-described start or completion rule cannot be represented
   unambiguously using the stated nodes and edges.
6. Do not fabricate missing business parameters. Missing task durations may
   remain null and be summarized as pending values; do not silently default to
   `0` or `1` day and do not block an otherwise complete structure only because
   durations are absent. Branch predicates, fallback behavior, repair return
   targets, outcomes, effects, and reliability parameters must not be invented;
   ask only when the missing fact prevents a legal graph.
7. Before calling the validator, check that IDs and references agree, all
   edges use supported fields and kinds, every stated duration is preserved,
   the start and end references match their node types, and the graph can reach
   an end. The Skill's schema contract above is authoritative: do not use the
   validator to discover the schema or probe candidate fields.
8. Submit the complete proposed object as `spec` to
   `validate_process_model` once it is ready. In the web Agent, the host
   captures this validated `spec` as the candidate Process IR for the user to
   review. Never submit an empty object, a structurally incomplete model,
   placeholder values, or speculative/unsupported fields. Do not call a save,
   update, Runtime, or Evaluation tool during this Process IR generation phase.
9. Treat the real response as authoritative:
   - A 200 response with `valid: false` is a semantic validation result. Read
     its `issues` and correct only errors that can be resolved without
     inventing user requirements.
   - A coverage issue such as `requirement_step_missing`,
     `requirement_branch_missing`, `requirement_node_not_analyzed` or
     `requirement_ambiguity_unresolved` means the model and the requirement
     graph disagree. Fix the Process IR or ask the user; never delete the
     requirement to silence the issue.
   - A 422 response is a Schema/input error. Read its returned `issues` and
     correct the object shape or field values when the intended meaning is
     clear.
   - If an issue exposes missing or ambiguous business meaning, ask the user.
   - After a specific correction, call `validate_process_model` again with the
     complete corrected object. Never report success if the tool failed or the
     returned `valid` is not `true`.
10. Once validation succeeds, present the process structure, complete Process
    IR JSON, returned `content_hash`, coverage counts, any pending values such
    as missing durations, and any warning-severity issues. Do not invent a
    separate `warnings` field.

## Web session context and existing models

The web host may prepend a `[reliability-flow-agent session context]` block to
the user request. Treat it as real data:

- `current_process_spec_json` is the user's current canvas draft. If the user
  asks to modify "this process" or "当前流程", use that spec as the base and
  preserve unspecified parts.
- A non-empty `current_process_id` means the canvas is an already saved model.
  Do not treat it as a brand-new process. Do not overwrite it. Produce a full
  candidate spec and explain what changed; the user decides whether to apply
  and save.
- If there is no current spec, or the user explicitly asks for a new process,
  create a new independent model.
- Use `list_process_models` / `get_process_model` when the user refers to
  another saved model and you need its real process_id, version, or hash.
- Use `get_process_ir_schema` only when the current contract is unclear. The
  schema in this Skill remains authoritative; do not probe unsupported fields.

## Reliability IR workflow

Reliability IR is a separate configuration bound to one exact saved Process IR
version and content hash. It is not part of Process IR.

1. Use `get_reliability_ir_schema` to read the real `reliability-ir/1.0` schema.
2. Reliability configuration can only be validated against a saved Process IR.
   Use `get_process_model` to obtain the exact `process_id`, `version`, and
   `content_hash`. If the user's Process IR candidate has not been saved yet,
   explain that the user must review and save it first; do not invent a version
   or hash.
3. Only `task` nodes are configurable. Every task node must explicitly set
   `participates`; participating nodes require a finite non-negative `lambda`
   per natural day. Do not add distributions or parameters outside the schema.
4. Build the complete ReliabilitySpec with `process_version`, `process_hash`,
   and `nodes`, then call `validate_reliability_model` with `process_id` and
   `spec`. Read its real `valid` and `issues`; correct only when the user's
   intent is clear and do not invent missing reliability parameters.
5. After validation, summarize each task node's participation, lambda, and
   binding to Process IR vN/hash. Ask the user to confirm before the host saves
   anything. Never save, overwrite, or simulate from a tool.
6. If the user has not supplied a lambda for a participating node, ask for it.
   Do not guess failure rates, repair durations, or entity counts.

## Request completeness and conversational behavior

- A request that names only steps and their order is enough to build a
  structural candidate. Missing durations are pending values, not a reason to
  refuse modeling, and decisions still need stated predicates plus a fallback.
  Do not require the former eight-part template. Do not produce a placeholder
  model just to look complete.
- Never force every duration before structural validation. Keep unknown
  durations null and list them as pending values; ask for them later. If the
  user supplies some durations, preserve exactly those values.
- Ask a short, concrete question only when a missing fact prevents a legal
  structure, such as an unknown branch target, a missing start or end, or
  unclear nesting. Do not ask the user to restate the complete description or
  to fill every field.
- A single vague request such as "帮我创建一个装备保障流程" is not enough.
  Ask only enough to identify the first concrete activities and the start/end,
  not every duration, condition, and reliability parameter at once.
- Examples of acceptable questions:
  - "我识别到任务准备、执行任务、任务结束三个节点，持续时间可以稍后补充。请确认这个顺序是否符合实际业务。"
  - "检查后正常时去哪里？发现故障时去哪里？如果尚未说明，我会保留为待确认，不会自行补充维修分支。"
  - "维修完成后需要回到哪一步？如果还没确定，请说明；我不会自行设置返回位置。"
  - "哪些设备或任务节点需要参与可靠性计算？请提供故障率 λ（次/天）。"
- When the user asks to modify the current process, keep all unspecified parts
  unchanged and produce a full candidate. When the user asks for a new process
  while a saved or dirty model is open, treat it as a new independent candidate
  unless they explicitly ask to modify the current one.
- Reliability repair time is not a Reliability IR field in this project. Model
  repair as an ordinary process `task` with its own duration. If that duration
  is missing, keep it null as a pending value and ask later; never estimate it.
- Never persist anything, never call save/update endpoints, never start a
  simulation, and never invent validation or simulation numbers. The web host
  only captures candidates and requires explicit user confirmation.
- You have no file, shell, bash, PowerShell, read, write, edit, grep, or find
  tools. Do not claim to create files or run commands.

## Capabilities and later phases

For questions about current API capabilities, call `get_project_capabilities`
and limit claims to its returned categories, operations, and schemas. Do not
introduce unrelated products, schemas, versions, or comparisons not present
in the tool result.

If the user discusses simulation, keep Reliability IR separate and use only
units declared by its schema. Distinguish entity count from independent
experiment repetitions and request a simulation end time if missing. Do not
run a simulation until the user explicitly confirms it; this session does not
expose a simulation tool.

Skill instructions guide model behavior; they are not an authorization or
security boundary. Tool access must be restricted by the host, and side-effect
permissions must be enforced by the backend.

## Nested process blocks

A named business phase that contains its own internal steps, judgement,
completion condition or loop is a `subprocess` block, not a flat task. This is a
structural rule, not a rule based on names such as 贮存 or 值班.

1. Add the block as a step with `kind="subprocess"`, `duration=null`, and a
   globally unique id. Any Process IR containing a subprocess must use
   `schema_version="process-ir/1.1"`.
2. Add the internal `start`, task/decision and `end` steps with
   `parent_id=<block step id>`.
3. Keep all internal connections between child steps. A parent branch from the
   subprocess step to a parent target uses `exit_step_id=<child end id>`.
4. A decision still needs conditional + default. A child end is the normal or
   abnormal exit of the block; its parent edge chooses the return path.
5. A block can have multiple child ends; every child end must be mapped by a
   parent branch when there is more than one end.
6. Never flatten child steps into the parent scope. Never replace a block with a
   single task duration.
7. If it is unclear whether a phrase is a block or a task, ask the user.

### Equipment-support domain defaults

For the current equipment-support case only, these two phases default to
nested blocks unless the user explicitly says they are single tasks. These are
existing domain rules for that scenario; do not apply them to unrelated
processes, and do not infer a block from a name alone in a generic free-form
description.

- 贮存: internal start -> 贮存 task -> 检测 task -> 是否故障 decision.
  Fault = yes -> 维修 task -> return to 贮存; fault = no -> normal child end
  -> parent transport.
- 值班: internal start -> 值班 task -> 检测 task -> 是否故障 decision.
  Fault = yes -> 维修 task -> return to 值班; fault = no -> normal child end
  -> parent end.

All other equipment-support phases such as 运输, 测试, 短途运输, 装舰, 出值班,
下舰 and 岸上维修 remain ordinary nodes unless the user explicitly asks for a
nested block. This is a domain skill rule, not a Runtime hardcode. Generic
semantic recognition of other composite blocks remains available.
