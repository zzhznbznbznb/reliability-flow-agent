"""Reproducible read-only verification of stage reliability sampling."""
import math
from app.evaluation.evaluator import evaluate_simulation
from app.simulation.config import SimulationConfig
from app.simulation.engine import run_simulation
from tests.test_stage_reliability_runtime import _process, _reliability

N = 1000
T = 100
SEED = 2026
process = _process()
for node in process.nodes:
    if node.id == 'n_storage':
        node.subflow.total_duration = T
        for child in node.subflow.nodes:
            if child.id == 's_store':
                child.duration = T
    if node.id == 'n_duty':
        node.subflow.total_duration = T

for target in (1.0, 0.9, 0.7):
    lam = -math.log(target) / T
    reliability = _reliability(process, lambda1=lam, lambda2=0, ft=0)
    result = run_simulation(process, reliability, SimulationConfig(entity_count=N, simulation_end=T, random_seed=SEED, simulation_unit='day'))
    evaluation = evaluate_simulation(process, reliability, result)
    samples = [s for s in result.reliability_samples if s.host_node_id == 'n_storage']
    overall = evaluation.overall
    expected = math.exp(-lam*T)
    stderr = math.sqrt(expected*(1-expected)/N)
    print(f'GROUP target={target} lambda={lam:.12g} entities={N} horizon={T} seed={SEED} samples={len(samples)} failed={overall.ever_failed_entity_count} reliability={overall.overall_reliability:.8f} readiness={overall.readiness:.8f} repairs={overall.total_repair_count} expected={expected:.8f} normal_95_halfwidth={1.96*stderr:.8f} old_cumulative_model={math.exp(-lam*T*(T+1)/2):.8f}')
    if target == 0.9:
        entity = result.entities[0]
        print('ENTITY', entity.entity_id, 'ever_failed=',entity.ever_failed, 'failure_count=', entity.failure_count)
        for s in [s for s in samples if s.entity_id == entity.entity_id][:5]:
            print(f'SAMPLE time={s.time:g} elapsed={s.cumulative_exposure:g} p={s.step_failure_probability:.10f} u={s.random_value:.10f} failed={s.failure_occurred}')
        fail = next((s for s in samples if s.failure_occurred), None)
        if fail:
            print(f'FAIL_SAMPLE entity={fail.entity_id} time={fail.time:g} elapsed={fail.cumulative_exposure:g} p={fail.step_failure_probability:.10f} u={fail.random_value:.10f} failed={fail.failure_occurred}')
