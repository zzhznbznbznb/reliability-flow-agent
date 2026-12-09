"""Read-only audit of one saved optimization job and its iteration records."""
import json
import math
from pathlib import Path

ROOT = Path('data/optimizations/opt_8d2cba6d837e')
manifest = json.loads((ROOT / 'manifest.json').read_text(encoding='utf-8'))
for item in manifest['iterations']:
    idx = item['iteration_index']
    data = json.loads((ROOT / 'iterations' / f'{idx:03d}.json').read_text(encoding='utf-8'))
    sim = data['simulation']
    entities = sim['entities']
    overall = data['evaluation']['overall']
    failed = sum(bool(e['ever_failed']) for e in entities)
    failures = sum(e['failure_count'] for e in entities)
    repairs = sum(e['repair_count'] for e in entities)
    unavailable = sum(e['unavailable_time'] for e in entities)
    horizon = sim['simulation_end'] - sim['simulation_start']
    available = sum(e['available_time'] for e in entities)
    known_faults = sum(any(f['detected'] and not f['repaired'] for f in e['failure_records']) for e in entities)
    physical_faults = sum(bool(e['currently_failed']) for e in entities)
    matches = (failed == overall['ever_failed_entity_count'] and failures == overall['total_failure_count'] and repairs == overall['total_repair_count'] and math.isclose(unavailable, overall['total_unavailable_time'], abs_tol=1e-7) and math.isclose(available/(len(entities)*horizon), overall['readiness'], abs_tol=1e-12) and math.isclose(1-failed/len(entities), overall['overall_reliability'], abs_tol=1e-12) and math.isclose(item['overall_reliability'], overall['overall_reliability'], abs_tol=1e-12) and math.isclose(item['readiness'], overall['readiness'], abs_tol=1e-12))
    print(f'{idx:02} failed={failed} failures={failures} repairs={repairs} unavailable={unavailable:g} R={overall["overall_reliability"]:.6f} readiness={overall["readiness"]:.10f} end_known_faults={known_faults} actual_faults={physical_faults} end_avail={overall["end_availability"]:.4f} matches={matches}', flush=True)
    if idx == 1:
        for e in entities:
            for f in e['failure_records']:
                print(f'  {e["entity_id"]} fail={f["failure_time"]} detect={f["detection_time"]} clear={f["fault_clear_time"]} unavailable={f["unavailable_time"]}', flush=True)
values=manifest['iterations']
print(f'MEANS R={sum(x["overall_reliability"] for x in values)/len(values):.10f} readiness={sum(x["readiness"] for x in values)/len(values):.10f}', flush=True)
