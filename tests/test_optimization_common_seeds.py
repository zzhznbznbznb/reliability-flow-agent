from __future__ import annotations

from app.optimization.jobs import _derived_seed


def test_seed_sequence_is_repeatable_and_depends_on_base_seed() -> None:
    seeds = [_derived_seed(2026, index) for index in range(1, 21)]
    assert len(set(seeds)) == 20
    assert seeds == [_derived_seed(2026, index) for index in range(1, 21)]
    assert seeds != [_derived_seed(2027, index) for index in range(1, 21)]
