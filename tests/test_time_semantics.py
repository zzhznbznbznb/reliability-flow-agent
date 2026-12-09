from __future__ import annotations

from app.domain.process_ir import ProcessSpec
from app.domain.time_semantics import build_node_time_semantics, is_test_name
from app.domain.validation import validate_process
from app.optimization.parameters import validate_candidate
from app.simulation.config import SimulationConfig
from app.simulation.engine import run_simulation
from app.simulation.readiness import check_simulation_readiness
from app.simulation.time_plan import TimePlanError, build_time_plan
from tests.helpers import document_from_spec, reliability_document_from_process


def test_test_names_include_qualified_and_synonym_names() -> None:
    for name in ("测试（贮存阶段）", "值班检测", "设备检验", "故障检查", "功能试验"):
        assert is_test_name(name)
    assert not is_test_name("贮存活动")
    assert not is_test_name("维修（装舰后测试）")


def test_nested_qualified_test_names_do_not_require_duration() -> None:
    spec = _equipment_support_spec()
    storage = spec["nodes"][1]["subflow"]["nodes"][2]
    storage["name"] = "测试（贮存阶段）"
    semantics = build_node_time_semantics(document_from_spec(ProcessSpec.model_validate(spec)), None)
    assert semantics.is_test("storage_test")
    assert not semantics.requires_duration("storage_test")


def _task(
    node_id: str,
    name: str,
    duration: float | None = None,
) -> dict:
    node = {"id": node_id, "type": "task", "name": name}
    if duration is not None:
        node["duration"] = duration
    return node


def _equipment_support_spec() -> dict:
    return {
        "schema_version": "process-ir/1.1",
        "name": "贮存运输装舰值班保障流程",
        "description": "普通任务和测试节点不配置时间。",
        "status_catalog": [],
        "start_node_id": "start",
        "end_node_ids": ["end"],
        "nodes": [
            {"id": "start", "type": "start", "name": "开始"},
            {
                "id": "sub_storage",
                "type": "subprocess",
                "name": "贮存阶段",
                "subflow": {
                    "start_node_id": "s_start",
                    "end_node_ids": ["s_end"],
                    "total_duration": 30,
                    "nodes": [
                        {"id": "s_start", "type": "start", "name": "贮存开始"},
                        _task("storage", "贮存", 10),
                        _task("storage_test", "贮存阶段测试"),
                        {
                            "id": "storage_dec",
                            "type": "decision",
                            "name": "是否故障（贮存）",
                        },
                        _task("storage_repair", "维修（贮存）", 1),
                        {"id": "s_end", "type": "end", "name": "贮存结束"},
                    ],
                    "edges": [
                        {
                            "id": "s_start_storage",
                            "from": "s_start",
                            "to": "storage",
                            "kind": "normal",
                        },
                        {
                            "id": "s_storage_test",
                            "from": "storage",
                            "to": "storage_test",
                            "kind": "normal",
                        },
                        {
                            "id": "s_test_dec",
                            "from": "storage_test",
                            "to": "storage_dec",
                            "kind": "normal",
                        },
                        {
                            "id": "s_dec_repair",
                            "from": "storage_dec",
                            "to": "storage_repair",
                            "kind": "conditional",
                            "condition": {
                                "op": "eq",
                                "field": "test_detected",
                                "value": True,
                            },
                        },
                        {
                            "id": "s_repair_storage",
                            "from": "storage_repair",
                            "to": "storage",
                            "kind": "normal",
                        },
                        {
                            "id": "s_dec_end",
                            "from": "storage_dec",
                            "to": "s_end",
                            "kind": "default",
                        },
                    ],
                },
            },
            _task("transport", "运输"),
            _task("transport_test", "运输测试"),
            {
                "id": "transport_dec",
                "type": "decision",
                "name": "是否故障（运输测试）",
            },
            _task("transport_repair", "维修（运输）", 1),
            _task("transport_2", "继续完成运输"),
            _task("onboard", "装舰"),
            _task("onboard_test", "装舰后测试"),
            {
                "id": "onboard_dec",
                "type": "decision",
                "name": "是否故障（装舰后测试）",
            },
            _task("offboard", "下舰"),
            _task("onboard_repair", "维修（装舰后测试）", 1),
            {
                "id": "sub_duty",
                "type": "subprocess",
                "name": "值班阶段",
                "subflow": {
                    "start_node_id": "d_start",
                    "end_node_ids": ["d_end"],
                    "total_duration": 30,
                    "nodes": [
                        {"id": "d_start", "type": "start", "name": "值班开始"},
                        _task("duty", "值班", 10),
                        _task("duty_test", "值班阶段测试"),
                        {
                            "id": "duty_dec",
                            "type": "decision",
                            "name": "是否故障（值班）",
                        },
                        _task("duty_repair", "维修（值班）", 1),
                        {"id": "d_end", "type": "end", "name": "值班结束"},
                    ],
                    "edges": [
                        {
                            "id": "d_start_duty",
                            "from": "d_start",
                            "to": "duty",
                            "kind": "normal",
                        },
                        {
                            "id": "d_duty_test",
                            "from": "duty",
                            "to": "duty_test",
                            "kind": "normal",
                        },
                        {
                            "id": "d_test_dec",
                            "from": "duty_test",
                            "to": "duty_dec",
                            "kind": "normal",
                        },
                        {
                            "id": "d_dec_repair",
                            "from": "duty_dec",
                            "to": "duty_repair",
                            "kind": "conditional",
                            "condition": {
                                "op": "eq",
                                "field": "test_detected",
                                "value": True,
                            },
                        },
                        {
                            "id": "d_repair_duty",
                            "from": "duty_repair",
                            "to": "duty",
                            "kind": "normal",
                        },
                        {
                            "id": "d_dec_end",
                            "from": "duty_dec",
                            "to": "d_end",
                            "kind": "default",
                        },
                    ],
                },
            },
            {"id": "end", "type": "end", "name": "结束"},
        ],
        "edges": [
            {
                "id": "e_start_storage",
                "from": "start",
                "to": "sub_storage",
                "kind": "normal",
            },
            {
                "id": "e_storage_transport",
                "from": "sub_storage",
                "to": "transport",
                "kind": "normal",
                "subflow_exit": "s_end",
            },
            {
                "id": "e_transport_test",
                "from": "transport",
                "to": "transport_test",
                "kind": "normal",
            },
            {
                "id": "e_transport_test_dec",
                "from": "transport_test",
                "to": "transport_dec",
                "kind": "normal",
            },
            {
                "id": "e_transport_dec_repair",
                "from": "transport_dec",
                "to": "transport_repair",
                "kind": "conditional",
                "condition": {
                    "op": "eq",
                    "field": "test_detected",
                    "value": True,
                },
            },
            {
                "id": "e_transport_repair_test",
                "from": "transport_repair",
                "to": "transport_test",
                "kind": "normal",
            },
            {
                "id": "e_transport_dec_continue",
                "from": "transport_dec",
                "to": "transport_2",
                "kind": "default",
            },
            {
                "id": "e_transport_2_onboard",
                "from": "transport_2",
                "to": "onboard",
                "kind": "normal",
            },
            {
                "id": "e_onboard_test",
                "from": "onboard",
                "to": "onboard_test",
                "kind": "normal",
            },
            {
                "id": "e_onboard_test_dec",
                "from": "onboard_test",
                "to": "onboard_dec",
                "kind": "normal",
            },
            {
                "id": "e_onboard_dec_offboard",
                "from": "onboard_dec",
                "to": "offboard",
                "kind": "conditional",
                "condition": {
                    "op": "eq",
                    "field": "test_detected",
                    "value": True,
                },
            },
            {
                "id": "e_offboard_repair",
                "from": "offboard",
                "to": "onboard_repair",
                "kind": "normal",
            },
            {
                "id": "e_onboard_repair_test",
                "from": "onboard_repair",
                "to": "onboard_test",
                "kind": "normal",
            },
            {
                "id": "e_onboard_dec_duty",
                "from": "onboard_dec",
                "to": "sub_duty",
                "kind": "default",
            },
            {
                "id": "e_duty_end",
                "from": "sub_duty",
                "to": "end",
                "kind": "normal",
                "subflow_exit": "d_end",
            },
        ],
        "guards": {"max_node_visits": 10000},
    }


def _equipment_reliability(process, *, lambda_value: float = 0.01):
    test_ids = {
        "storage_test",
        "transport_test",
        "onboard_test",
        "duty_test",
    }
    nodes = []
    for node in _iter_nodes(process.nodes):
        if node.type != "task":
            continue
        if node.id in test_ids:
            nodes.append(
                {
                    "node_id": node.id,
                    "module_type": "test",
                    "participates": False,
                    "detection_rate": 1.0,
                    "lambda_unit": "per_day",
                }
            )
        else:
            nodes.append(
                {
                    "node_id": node.id,
                    "module_type": "activity",
                    "participates": False,
                    "lambda_unit": "per_day",
                }
            )
    nodes.extend(
        [
            {
                "node_id": "sub_storage",
                "module_type": "stage",
                "participates": True,
                "lambda": lambda_value,
                "lambda_unit": "per_day",
                "stage_task_id": "storage",
            },
            {
                "node_id": "sub_duty",
                "module_type": "stage",
                "participates": True,
                "lambda": lambda_value,
                "lambda_unit": "per_day",
                "stage_task_id": "duty",
            },
        ]
    )
    return reliability_document_from_process(process, nodes)


def _iter_nodes(nodes):
    for node in nodes:
        yield node
        if node.subflow is not None:
            yield from _iter_nodes(node.subflow.nodes)


def _docs():
    process = document_from_spec(
        ProcessSpec.model_validate(_equipment_support_spec())
    )
    return process, _equipment_reliability(process)


def test_time_semantics_classifies_ordinary_test_repair_and_stage_activity() -> None:
    process, reliability = _docs()
    semantics = build_node_time_semantics(process, reliability)

    assert semantics.is_ordinary_task("transport")
    assert semantics.is_ordinary_task("transport_2")
    assert semantics.is_ordinary_task("onboard")
    assert semantics.is_ordinary_task("offboard")
    assert semantics.is_test("transport_test")
    assert semantics.is_test("storage_test")
    assert semantics.is_repair("transport_repair")
    assert semantics.is_repair("storage_repair")
    assert semantics.is_stage_activity("storage")
    assert semantics.is_stage_activity("duty")
    assert semantics.is_stage_subprocess("sub_storage")
    assert semantics.is_stage_subprocess("sub_duty")
    assert semantics.requires_duration("storage_repair")
    assert semantics.requires_duration("storage")
    assert not semantics.requires_duration("transport")
    assert not semantics.requires_duration("transport_test")


def test_full_equipment_flow_is_ready_without_ordinary_task_durations() -> None:
    process, reliability = _docs()
    result = validate_process(process, reliability=reliability)
    assert result.valid is True
    assert result.config_pending is False
    assert result.simulation_ready is True
    assert check_simulation_readiness(process, reliability, "day") == []


def test_time_plan_treats_ordinary_tasks_as_zero() -> None:
    process, reliability = _docs()
    plan = build_time_plan(process, reliability)
    assert plan.status == "ok"
    contributions = {item.node_id: item for item in plan.contributions}
    for node_id in ("transport", "transport_2", "onboard", "offboard"):
        assert contributions[node_id].duration == 0.0
        assert contributions[node_id].source == "ordinary_task.default_zero"
    # The two stage totals drive the window, not the ordinary tasks.
    assert any(
        item.node_id == "sub_storage"
        and item.source == "subflow.total_duration"
        for item in plan.contributions
    )
    assert any(
        item.node_id == "sub_duty"
        and item.source == "subflow.total_duration"
        for item in plan.contributions
    )


def test_optimization_candidate_validation_accepts_ordinary_null_durations() -> None:
    process, reliability = _docs()
    validate_candidate(process, reliability, simulation_unit="day")
    plan = build_time_plan(process, reliability)
    assert plan.total_duration > 0


def test_engine_runs_with_zero_time_ordinary_tasks() -> None:
    spec = {
        "schema_version": "process-ir/1.0",
        "name": "普通任务零耗时流程",
        "status_catalog": [],
        "start_node_id": "start",
        "end_node_ids": ["end"],
        "nodes": [
            {"id": "start", "type": "start", "name": "开始"},
            _task("transport", "运输"),
            _task("onboard", "装舰"),
            _task("offboard", "下舰"),
            {"id": "end", "type": "end", "name": "结束"},
        ],
        "edges": [
            {"id": "e1", "from": "start", "to": "transport", "kind": "normal"},
            {"id": "e2", "from": "transport", "to": "onboard", "kind": "normal"},
            {"id": "e3", "from": "onboard", "to": "offboard", "kind": "normal"},
            {"id": "e4", "from": "offboard", "to": "end", "kind": "normal"},
        ],
        "guards": {"max_node_visits": 10000},
    }
    process = document_from_spec(ProcessSpec.model_validate(spec))
    reliability = reliability_document_from_process(
        process,
        [
            {
                "node_id": node.id,
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            }
            for node in process.nodes
            if node.type == "task"
        ],
    )
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=1,
            simulation_end=10,
            random_seed=1,
            simulation_unit="day",
        ),
    )
    entity = result.entities[0]
    assert entity.completed is True
    completed_events = {
        event.node_id: event
        for event in entity.history
        if event.event_type == "node_completed"
    }
    assert completed_events["transport"].time == 0.0
    assert completed_events["onboard"].time == 0.0
    assert completed_events["offboard"].time == 0.0


def test_readiness_rejects_missing_repair_and_stage_activity_durations() -> None:
    process, _ = _docs()
    spec = _equipment_support_spec()
    nodes = {node["id"]: node for node in spec["nodes"]}
    nodes["transport_repair"]["duration"] = None
    nodes["sub_storage"]["subflow"]["nodes"][1]["duration"] = None
    process = document_from_spec(ProcessSpec.model_validate(spec))
    reliability = _equipment_reliability(process)
    issues = check_simulation_readiness(process, reliability, "day")
    codes = {issue.code for issue in issues}
    assert "missing_duration" in codes
    messages = "；".join(issue.message for issue in issues)
    assert "维修节点「维修（运输）」缺少持续时间" in messages
    assert "阶段内部活动「贮存」缺少持续时间" in messages


def test_readiness_rejects_missing_stage_total_duration() -> None:
    spec = _equipment_support_spec()
    spec["nodes"][1]["subflow"]["total_duration"] = None
    process = document_from_spec(ProcessSpec.model_validate(spec))
    reliability = _equipment_reliability(process)
    issues = check_simulation_readiness(process, reliability, "day")
    codes = {issue.code for issue in issues}
    assert "missing_stage_total_duration" in codes


def test_generic_readiness_still_requires_repair_duration() -> None:
    spec = {
        "schema_version": "process-ir/1.0",
        "name": "通用维修流程",
        "status_catalog": [],
        "start_node_id": "start",
        "end_node_ids": ["end"],
        "nodes": [
            {"id": "start", "type": "start", "name": "开始"},
            _task("repair", "维修"),
            {"id": "end", "type": "end", "name": "结束"},
        ],
        "edges": [
            {"id": "e1", "from": "start", "to": "repair", "kind": "normal"},
            {"id": "e2", "from": "repair", "to": "end", "kind": "normal"},
        ],
        "guards": {"max_node_visits": 10000},
    }
    process = document_from_spec(ProcessSpec.model_validate(spec))
    reliability = reliability_document_from_process(
        process,
        [{"node_id": "repair", "module_type": "activity", "participates": False}],
    )
    issues = check_simulation_readiness(process, reliability, "day")
    assert any(issue.code == "missing_duration" for issue in issues)


def test_generic_readiness_does_not_require_test_duration() -> None:
    spec = {
        "schema_version": "process-ir/1.0",
        "name": "通用测试流程",
        "status_catalog": [],
        "start_node_id": "start",
        "end_node_ids": ["end"],
        "nodes": [
            {"id": "start", "type": "start", "name": "开始"},
            _task("test", "状态测试"),
            {"id": "end", "type": "end", "name": "结束"},
        ],
        "edges": [
            {"id": "e1", "from": "start", "to": "test", "kind": "normal"},
            {"id": "e2", "from": "test", "to": "end", "kind": "normal"},
        ],
        "guards": {"max_node_visits": 10000},
    }
    process = document_from_spec(ProcessSpec.model_validate(spec))
    reliability = reliability_document_from_process(
        process,
        [{"node_id": "test", "module_type": "activity", "participates": False}],
    )
    issues = check_simulation_readiness(process, reliability, "day")
    assert issues == []


def test_time_plan_still_rejects_missing_repair_duration() -> None:
    spec = _equipment_support_spec()
    for node in spec["nodes"]:
        if node["id"] == "transport_repair":
            node["duration"] = None
    process = document_from_spec(ProcessSpec.model_validate(spec))
    reliability = _equipment_reliability(process)
    try:
        build_time_plan(process, reliability)
    except TimePlanError as error:
        assert error.code == "time_plan_missing_duration"
        assert error.node_id == "transport_repair"
    else:
        raise AssertionError("missing repair duration must fail time planning")
