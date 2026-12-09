from __future__ import annotations

import math

import pytest

from app.domain.process_ir import ProcessSpec
from app.evaluation.evaluator import (
    _stage_duration_survival,
    compute_reliability_hash,
    evaluate_simulation,
)
from app.optimization.parameters import build_parameter_catalog
from app.simulation.config import SimulationConfig
from app.simulation.engine import SimulationRuntime, _EntityRuntime, run_simulation
from tests.helpers import (
    document_from_spec,
    equipment_reliability_nodes,
    reliability_document_from_process,
)
from tests.test_stage_reliability_runtime import _process, _run
from tests.test_stage_total_duration import _stage_process


def _stage_documents(
    *,
    total_duration: float = 60.0,
    task_duration: float = 10.0,
    distribution: str = "weibull",
    beta: float = 1.0,
    eta: float = 1000.0,
    eta_unit: str = "per_day",
    detection_rate: float = 0.0,
    repair_recovers: bool = True,
):
    spec = ProcessSpec.model_validate(
        _stage_process(
            total_duration=total_duration,
            task_duration=task_duration,
            repair_recovers=repair_recovers,
        )
    )
    process = document_from_spec(spec)
    if distribution == "weibull":
        stage_config = {
            "node_id": "sub_storage",
            "module_type": "stage",
            "participates": True,
            "distribution": "weibull",
            "beta": beta,
            "eta": eta,
            "eta_unit": eta_unit,
            "stage_task_id": "storage",
        }
    else:
        stage_config = {
            "node_id": "sub_storage",
            "module_type": "stage",
            "participates": True,
            "distribution": "exponential",
            "lambda": 0.01,
            "lambda_unit": "per_day",
            "stage_task_id": "storage",
        }
    reliability = reliability_document_from_process(
        process,
        [
            stage_config,
            {
                "node_id": "storage",
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            },
            {
                "node_id": "storage_test",
                "module_type": "test",
                "participates": False,
                "detection_rate": detection_rate,
                "lambda_unit": "per_day",
            },
            {
                "node_id": "storage_repair",
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            },
        ],
    )
    return process, reliability


def _run_stage(
    *,
    beta: float = 1.0,
    eta: float = 1000.0,
    total_duration: float = 5.0,
    task_duration: float = 5.0,
    detection_rate: float = 0.0,
    entity_count: int = 1,
    seed: int = 1,
):
    process, reliability = _stage_documents(
        total_duration=total_duration,
        task_duration=task_duration,
        beta=beta,
        eta=eta,
        detection_rate=detection_rate,
    )
    return run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=entity_count,
            simulation_end=100.0,
            random_seed=seed,
            simulation_unit="day",
        ),
    )


def test_weibull_step_probability_matches_cumulative_exposure_formula() -> None:
    beta = 2.0
    eta = 1000.0
    result = _run_stage(beta=beta, eta=eta, total_duration=5.0, task_duration=5.0)
    samples = [
        sample
        for sample in result.reliability_samples
        if sample.host_node_id == "sub_storage"
    ]
    assert len(samples) == 5
    for index, sample in enumerate(samples, start=1):
        age = float(sample.cumulative_exposure)
        assert age == pytest.approx(index * 1.0)
        assert sample.distribution == "weibull"
        assert sample.beta == pytest.approx(beta)
        assert sample.eta == pytest.approx(eta)
        expected_probability = -math.expm1(-((age / eta) ** beta))
        assert sample.step_failure_probability == pytest.approx(
            expected_probability
        )
        assert sample.reliability_probability == pytest.approx(
            math.exp(-((age / eta) ** beta))
        )
        assert sample.failure_occurred == (
            sample.random_value < sample.step_failure_probability
        )


def test_weibull_beta_one_uses_cumulative_exponential_probability() -> None:
    eta = 1000.0
    result = _run_stage(beta=1.0, eta=eta, total_duration=4.0, task_duration=4.0)
    samples = [
        sample
        for sample in result.reliability_samples
        if sample.host_node_id == "sub_storage"
    ]
    assert samples
    for sample in samples:
        assert sample.step_failure_probability == pytest.approx(
            -math.expm1(-sample.cumulative_exposure / eta)
        )


def test_storage_and_duty_share_cumulative_exposure() -> None:
    _, _, result = _run(
        lambda1=1e-12,
        lambda2=1e-12,
        ft=0.0,
        entities=1,
        horizon=120.0,
        seed=7,
    )
    storage = [
        sample
        for sample in result.reliability_samples
        if sample.host_node_id == "n_storage"
    ]
    duty = [
        sample
        for sample in result.reliability_samples
        if sample.host_node_id == "n_duty"
    ]
    assert storage and duty
    assert duty[0].cumulative_exposure > storage[-1].cumulative_exposure
    assert duty[0].cumulative_exposure == pytest.approx(
        storage[-1].cumulative_exposure + duty[0].exposure_time
    )


def test_mixed_distributions_keep_shared_age() -> None:
    process = _process()
    nodes = equipment_reliability_nodes(
        process,
        lambda1=1e-12,
        lambda2=0.0,
        detection_rate=0.0,
    )
    for node in nodes:
        if node["node_id"] == "n_duty":
            node.pop("lambda", None)
            node.update(
                {
                    "distribution": "weibull",
                    "beta": 1.0,
                    "eta": 1e9,
                    "eta_unit": "per_day",
                }
            )
    reliability = reliability_document_from_process(process, nodes)
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=1,
            simulation_end=120.0,
            random_seed=7,
            simulation_unit="day",
        ),
    )
    duty = [
        sample
        for sample in result.reliability_samples
        if sample.host_node_id == "n_duty"
    ]
    assert duty
    assert duty[0].distribution == "weibull"
    assert duty[0].cumulative_exposure > 0


def test_repair_completion_resets_shared_exposure_for_weibull() -> None:
    process, reliability = _stage_documents(
        total_duration=60.0,
        task_duration=10.0,
        beta=1.0,
        eta=1.0,
        detection_rate=1.0,
    )
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=1,
            simulation_end=100.0,
            random_seed=3,
            simulation_unit="day",
        ),
    )
    entity = result.entities[0]
    reset_events = [
        event
        for event in entity.history
        if event.event_type == "stage_exposure_reset"
    ]
    sampling = [
        event
        for event in entity.history
        if event.event_type == "stage_sampling"
    ]
    assert reset_events
    assert reset_events[0].data["scope"] == "shared"
    assert len(sampling) >= 2
    assert sampling[1].data["exposure_start"] == pytest.approx(0.0)


def test_weibull_stage_is_not_a_lambda_optimization_parameter() -> None:
    process, reliability = _stage_documents(
        total_duration=30.0,
        task_duration=10.0,
        beta=2.0,
        eta=100.0,
    )
    catalog = build_parameter_catalog(process, reliability, "day")
    ids = {item.parameter_id for item in catalog}
    assert "stage_lambda:sub_storage" not in ids
    assert "repair_duration:storage_repair" not in ids
    assert "detection_rate:storage_test" not in ids
    assert "stage_weibull_beta:sub_storage" in ids
    assert "stage_weibull_eta:sub_storage" in ids


def test_weibull_parameters_change_reliability_hash() -> None:
    process, reliability_a = _stage_documents(beta=1.5, eta=100.0)
    _, reliability_b = _stage_documents(beta=2.5, eta=100.0)
    _, reliability_c = _stage_documents(beta=1.5, eta=200.0)
    hashes = {
        compute_reliability_hash(reliability_a),
        compute_reliability_hash(reliability_b),
        compute_reliability_hash(reliability_c),
    }
    assert len(hashes) == 3


def test_extreme_weibull_parameters_do_not_crash_or_produce_invalid_probability() -> None:
    result = _run_stage(
        beta=50.0,
        eta=0.000001,
        total_duration=3.0,
        task_duration=3.0,
        detection_rate=0.0,
    )
    samples = [
        sample
        for sample in result.reliability_samples
        if sample.host_node_id == "sub_storage"
    ]
    assert samples
    assert all(
        0.0 <= sample.step_failure_probability <= 1.0
        for sample in samples
    )
    assert all(
        0.0 <= sample.reliability_probability <= 1.0
        for sample in samples
    )


def test_weibull_theoretical_reliability_uses_distribution_parameters() -> None:
    process, reliability = _stage_documents(
        total_duration=5.0,
        task_duration=5.0,
        beta=2.0,
        eta=1000.0,
    )
    config = SimulationConfig(
        entity_count=1,
        simulation_end=100.0,
        random_seed=5,
        simulation_unit="day",
    )
    result = run_simulation(process, reliability, config)
    evaluation = evaluate_simulation(process, reliability, result)
    node = next(
        item for item in evaluation.nodes if item.node_id == "sub_storage"
    )
    assert node.distribution == "weibull"
    assert node.beta == pytest.approx(2.0)
    assert node.eta == pytest.approx(1000.0)
    assert node.lambda_per_day is None
    # Five daily cumulative-exposure samples at ages 1..5:
    # survival = product(exp(-((k/eta)**beta)), k=1..5)
    expected_survival = math.exp(
        -sum((k / 1000.0) ** 2.0 for k in range(1, 6))
    )
    assert node.mean_entity_theoretical_reliability == pytest.approx(
        expected_survival, abs=1e-9
    )


def test_weibull_eta_unit_is_converted_to_simulation_unit() -> None:
    process, reliability = _stage_documents(
        total_duration=5.0,
        task_duration=5.0,
        beta=1.0,
        eta=2400.0,
        eta_unit="per_hour",
    )
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=1,
            simulation_end=100.0,
            random_seed=11,
            simulation_unit="day",
        ),
    )
    samples = [
        sample
        for sample in result.reliability_samples
        if sample.host_node_id == "sub_storage"
    ]
    assert samples
    assert all(sample.eta == pytest.approx(100.0) for sample in samples)
    assert all(sample.eta_unit == "day" for sample in samples)


def _three_stage_process_documents():
    def block(block_id: str, name: str, task_id: str):
        return {
            "id": block_id,
            "type": "subprocess",
            "name": name,
            "subflow": {
                "start_node_id": f"{block_id}_start",
                "end_node_ids": [f"{block_id}_end"],
                "nodes": [
                    {
                        "id": f"{block_id}_start",
                        "type": "start",
                        "name": "开始",
                    },
                    {
                        "id": task_id,
                        "type": "task",
                        "name": name,
                        "duration": 5,
                    },
                    {
                        "id": f"{block_id}_end",
                        "type": "end",
                        "name": "结束",
                    },
                ],
                "edges": [
                    {
                        "id": f"{block_id}_start_task",
                        "from": f"{block_id}_start",
                        "to": task_id,
                        "kind": "normal",
                    },
                    {
                        "id": f"{block_id}_task_end",
                        "from": task_id,
                        "to": f"{block_id}_end",
                        "kind": "normal",
                    },
                ],
            },
        }

    spec = ProcessSpec.model_validate(
        {
            "schema_version": "process-ir/1.1",
            "name": "共享暴露三阶段流程",
            "description": "",
            "status_catalog": [],
            "start_node_id": "start",
            "end_node_ids": ["end"],
            "nodes": [
                {"id": "start", "type": "start", "name": "开始"},
                block("storage_a", "贮存一", "storage_a_task"),
                block("duty_b", "值班", "duty_b_task"),
                block("storage_c", "贮存二", "storage_c_task"),
                {"id": "end", "type": "end", "name": "结束"},
            ],
            "edges": [
                {
                    "id": "e_start_storage_a",
                    "from": "start",
                    "to": "storage_a",
                    "kind": "normal",
                },
                {
                    "id": "e_storage_a_duty_b",
                    "from": "storage_a",
                    "to": "duty_b",
                    "kind": "normal",
                    "subflow_exit": "storage_a_end",
                },
                {
                    "id": "e_duty_b_storage_c",
                    "from": "duty_b",
                    "to": "storage_c",
                    "kind": "normal",
                    "subflow_exit": "duty_b_end",
                },
                {
                    "id": "e_storage_c_end",
                    "from": "storage_c",
                    "to": "end",
                    "kind": "normal",
                    "subflow_exit": "storage_c_end",
                },
            ],
            "guards": {"max_node_visits": 10000},
        }
    )
    process = document_from_spec(spec)
    nodes = []
    for block_id, task_id in (
        ("storage_a", "storage_a_task"),
        ("duty_b", "duty_b_task"),
        ("storage_c", "storage_c_task"),
    ):
        nodes.append(
            {
                "node_id": block_id,
                "module_type": "stage",
                "participates": True,
                "distribution": "weibull",
                "beta": 1.0,
                "eta": 1e9,
                "eta_unit": "per_day",
                "stage_task_id": task_id,
            }
        )
        nodes.append(
            {
                "node_id": task_id,
                "module_type": "activity",
                "participates": False,
                "lambda_unit": "per_day",
            }
        )
    return process, reliability_document_from_process(process, nodes)


def test_shared_exposure_continues_across_storage_duty_and_return() -> None:
    process, reliability = _three_stage_process_documents()
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=1,
            simulation_end=100.0,
            random_seed=17,
            simulation_unit="day",
        ),
    )
    samples = result.reliability_samples
    assert len(samples) == 15
    assert [sample.cumulative_exposure for sample in samples] == [
        float(index) for index in range(1, 16)
    ]
    assert [sample.node_id for sample in samples[:5]] == [
        "storage_a"
    ] * 5
    assert [sample.node_id for sample in samples[5:10]] == ["duty_b"] * 5
    assert [sample.node_id for sample in samples[10:]] == [
        "storage_c"
    ] * 5


def test_mixed_distribution_theoretical_survival_uses_shared_age() -> None:
    storage = _stage_duration_survival(
        0.001,
        20.0,
        1.0,
        distribution="exponential",
        start_age=0.0,
    )
    duty = _stage_duration_survival(
        0.0,
        30.0,
        1.0,
        distribution="weibull",
        beta=2.0,
        eta=100.0,
        start_age=20.0,
    )
    assert storage == pytest.approx(math.exp(-0.02))
    assert duty == pytest.approx(math.exp(-0.21))
    assert storage * duty == pytest.approx(math.exp(-0.23))

    reverse_storage = _stage_duration_survival(
        0.0,
        20.0,
        1.0,
        distribution="weibull",
        beta=2.0,
        eta=100.0,
        start_age=0.0,
    )
    reverse_duty = _stage_duration_survival(
        0.001,
        30.0,
        1.0,
        distribution="exponential",
        start_age=20.0,
    )
    assert reverse_storage == pytest.approx(math.exp(-0.04))
    assert reverse_duty == pytest.approx(math.exp(-0.03))
    assert reverse_storage * reverse_duty == pytest.approx(math.exp(-0.07))


def test_ordinary_repair_completion_resets_shared_exposure() -> None:
    spec = ProcessSpec.model_validate(
        {
            "schema_version": "process-ir/1.0",
            "name": "普通维修清零测试",
            "description": "",
            "status_catalog": [],
            "start_node_id": "start",
            "end_node_ids": ["end"],
            "nodes": [
                {"id": "start", "type": "start", "name": "开始"},
                {
                    "id": "repair",
                    "type": "task",
                    "name": "维修",
                    "duration": 1,
                },
                {"id": "end", "type": "end", "name": "结束"},
            ],
            "edges": [
                {
                    "id": "e_start_repair",
                    "from": "start",
                    "to": "repair",
                    "kind": "normal",
                },
                {
                    "id": "e_repair_end",
                    "from": "repair",
                    "to": "end",
                    "kind": "normal",
                },
            ],
            "guards": {"max_node_visits": 10000},
        }
    )
    process = document_from_spec(spec)
    runtime = SimulationRuntime(
        process,
        SimulationConfig(entity_count=1, simulation_end=10.0),
        None,
    )
    repair = next(node for node in process.nodes if node.id == "repair")
    entity = _EntityRuntime(
        entity_id="entity_0001",
        current_node_id="repair",
    )
    entity.repair_pending = True
    entity.stage_shared_exposure = 12.5

    runtime._maybe_complete_repair(
        entity,
        repair,
        5.0,
        was_failed=False,
    )

    assert entity.stage_shared_exposure == 0.0
    reset_events = [
        event
        for event in entity.history
        if event.event_type == "stage_exposure_reset"
    ]
    assert len(reset_events) == 1
    assert reset_events[0].data["scope"] == "shared"
    assert reset_events[0].data["block_id"] is None


def test_stage_partial_exposure_at_hard_cutoff_updates_shared_age() -> None:
    process, reliability = _stage_documents(
        total_duration=100.0,
        task_duration=100.0,
        beta=1.0,
        eta=1e9,
    )
    result = run_simulation(
        process,
        reliability,
        SimulationConfig(
            entity_count=1,
            simulation_end=5.0,
            random_seed=19,
            simulation_unit="day",
        ),
    )
    samples = [
        sample
        for sample in result.reliability_samples
        if sample.host_node_id == "sub_storage"
    ]
    assert len(samples) == 5
    assert all(sample.partial is True for sample in samples)
    assert samples[-1].cumulative_exposure == pytest.approx(5.0)


def test_legacy_runtime_semantics_are_not_reinterpreted_as_new_formula() -> None:
    process, reliability = _stage_documents(
        total_duration=5.0,
        task_duration=5.0,
        distribution="exponential",
    )
    config = SimulationConfig(
        entity_count=1,
        simulation_end=100.0,
        random_seed=23,
        simulation_unit="day",
    )
    result = run_simulation(process, reliability, config)
    legacy = result.model_copy(deep=True)
    legacy.runtime_semantic_version = "stepwise-detection/1.0"
    for sample in legacy.reliability_samples:
        if sample.host_node_id == "sub_storage":
            sample.step_failure_probability = None
            sample.probability_semantics = "cumulative_threshold"
    evaluation = evaluate_simulation(process, reliability, legacy)
    node = next(
        item for item in evaluation.nodes if item.node_id == "sub_storage"
    )
    assert node.mean_entity_theoretical_reliability == pytest.approx(
        math.exp(-0.01 * 15.0)
    )


def test_repair_task_without_pending_failure_resets_shared_exposure() -> None:
    spec = ProcessSpec.model_validate(
        {
            "schema_version": "process-ir/1.0",
            "name": "普通维修清零",
            "start_node_id": "start",
            "end_node_ids": ["end"],
            "nodes": [
                {"id": "start", "type": "start", "name": "开始"},
                {"id": "repair", "type": "task", "name": "维修", "duration": 1},
                {"id": "end", "type": "end", "name": "结束"},
            ],
            "edges": [
                {
                    "id": "e_start_repair",
                    "from": "start",
                    "to": "repair",
                    "kind": "normal",
                },
                {
                    "id": "e_repair_end",
                    "from": "repair",
                    "to": "end",
                    "kind": "normal",
                },
            ],
        }
    )
    process = document_from_spec(spec)
    runtime = SimulationRuntime(
        process,
        SimulationConfig(entity_count=1, simulation_end=10.0),
        None,
    )
    repair = next(node for node in process.nodes if node.id == "repair")
    entity = _EntityRuntime(entity_id="entity_0001", current_node_id="repair")
    entity.repair_pending = False
    entity.stage_shared_exposure = 7.5
    runtime._maybe_complete_repair(entity, repair, 3.0, was_failed=False)
    assert entity.stage_shared_exposure == 0.0
    assert any(
        event.event_type == "stage_exposure_reset"
        and event.data["source"] == "repair_completed_without_active_failure"
        for event in entity.history
    )
