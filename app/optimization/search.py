"""Deterministic hierarchical parameter search.

The optimizer treats reliability/readiness targets as hard constraints.  Only
feasible candidates can become the accepted result.  Among feasible candidates
the selected parameters are compared one by one in a stable lexicographic order:

1. every selected failure-rate parameter (lambda), maximizing each one;
2. every selected Weibull scale parameter (eta), minimizing each one because a
   smaller eta raises failure risk at the same cumulative exposure;
3. every selected Weibull shape parameter (beta).  beta is non-monotone, so it
   is never ranked by numeric magnitude; it is accepted only when it keeps all
   targets satisfied and moves the simulated metrics closer to the configured
   target boundary (see :meth:`AdaptiveNeighborhoodSearch.observe`);
4. every selected repair-duration parameter, maximizing each one;
5. every selected detection-rate parameter (Ft), minimizing each one.

Within each parameter type the order is deterministic and based on the project
parameter identifier.  Parameters are never aggregated into a same-type sum.

Each :meth:`propose` call returns exactly one complete parameter vector.
Evaluation remains the caller's responsibility; this module only uses the
observed single-simulation metrics to adapt subsequent proposals.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable

from app.optimization.models import (
    OptimizationParameterDefinition,
    OptimizationTargets,
)

PHASE_FEASIBILITY = "feasibility"
PHASE_LAMBDA = "stage_lambda"
PHASE_WEIBULL_ETA = "stage_weibull_eta"
PHASE_WEIBULL_BETA = "stage_weibull_beta"
PHASE_REPAIR = "repair_duration"
PHASE_DETECTION = "detection_rate"
PHASE_COMPLETE = "complete"

PARAMETER_PHASE_ORDER = (
    PHASE_LAMBDA,
    PHASE_WEIBULL_ETA,
    PHASE_WEIBULL_BETA,
    PHASE_REPAIR,
    PHASE_DETECTION,
)
PARAMETER_TYPE_PRIORITY = {
    PHASE_LAMBDA: 0,
    # eta is the monotone risk lever for a Weibull stage (smaller eta means
    # higher failure risk at the same cumulative exposure), so it is optimized
    # before the non-monotone shape parameter beta.
    PHASE_WEIBULL_ETA: 1,
    PHASE_WEIBULL_BETA: 2,
    PHASE_REPAIR: 3,
    PHASE_DETECTION: 4,
}

STOP_TARGETS_MET_SEARCH_COMPLETE = "targets_met_search_complete"
STOP_SEARCH_BUDGET_EXHAUSTED = "search_budget_exhausted"
STOP_NO_IMPROVEMENT = "no_improvement"
STOP_NO_FEASIBLE_SOLUTION = "no_feasible_solution"
STOP_USER_CANCELLED = "user_cancelled"

MIN_LAMBDA = 0.0
MIN_WEIBULL_PARAMETER = 1e-12
MIN_PHASE_SCALE = 1e-4
FEASIBILITY_LAMBDA_GRID_STEPS = 8
STOP_FEASIBLE_GRID_CANDIDATE = "feasible_grid_candidate_found"
PARAMETER_TOLERANCE = 1e-9
INITIAL_PHASE_SCALES = {
    PHASE_LAMBDA: 0.5,
    PHASE_WEIBULL_ETA: 0.5,
    PHASE_WEIBULL_BETA: 0.5,
    PHASE_REPAIR: 0.5,
    PHASE_DETECTION: 0.2,
}


@dataclass(frozen=True)
class TargetScore:
    unmet_count: int
    max_gap: float
    sum_gap: float

    def as_list(self) -> list[float]:
        return [
            float(self.unmet_count),
            float(self.max_gap),
            float(self.sum_gap),
        ]

    def key(self) -> tuple[int, float, float]:
        return (self.unmet_count, self.max_gap, self.sum_gap)


@dataclass(frozen=True)
class ParameterObjectiveEntry:
    parameter_id: str
    parameter_type: str
    value: float


@dataclass(frozen=True)
class ParameterObjective:
    """A stable, per-parameter vector used for lexicographic comparison."""

    entries: tuple[ParameterObjectiveEntry, ...]

    def as_dict(self) -> dict[str, float]:
        return {
            entry.parameter_id: entry.value for entry in self.entries
        }


def order_parameter_definitions(
    definitions: Iterable[OptimizationParameterDefinition],
) -> list[OptimizationParameterDefinition]:
    """Return a deterministic priority order.

    Type priority is lambda, repair duration, detection rate.  Within one type,
    the project catalog order (``order_index``) is preserved; the parameter id
    is the deterministic tie-breaker when no catalog order is available.  This
    deliberately avoids set or dictionary iteration order.
    """

    return sorted(
        definitions,
        key=lambda item: (
            PARAMETER_TYPE_PRIORITY.get(item.parameter_type, 99),
            (
                item.order_index
                if item.order_index is not None
                else 10**9
            ),
            item.parameter_id,
        ),
    )


def score_metrics(
    *,
    overall_reliability: float,
    readiness: float | None,
    end_availability: float | None = None,
    targets: OptimizationTargets,
) -> TargetScore:
    current = {
        "overall_reliability": overall_reliability,
        "readiness": readiness,
    }
    configured: list[tuple[str, float, float]] = []
    if targets.overall_reliability_min is not None:
        actual = current["overall_reliability"]
        configured.append(
            (
                "overall_reliability",
                float(targets.overall_reliability_min),
                float(actual),
            )
        )
    if targets.readiness_min is not None:
        actual = current["readiness"]
        if actual is None:
            # An unavailable metric cannot silently satisfy a configured
            # target.  It is treated as the largest possible gap.
            configured.append(
                ("readiness", float(targets.readiness_min), float("-inf"))
            )
        else:
            configured.append(
                ("readiness", float(targets.readiness_min), float(actual))
            )
    if targets.end_availability_min is not None:
        actual = end_availability if end_availability is not None else readiness
        if actual is None:
            configured.append(
                ("end_availability", float(targets.end_availability_min), float("-inf"))
            )
        else:
            configured.append(
                ("end_availability", float(targets.end_availability_min), float(actual))
            )
    if not configured:
        raise ValueError("no configured optimization targets")
    gaps = [
        max(0.0, target - actual)
        if math.isfinite(actual)
        else 1.0
        for _, target, actual in configured
    ]
    return TargetScore(
        unmet_count=sum(1 for gap in gaps if gap > 1e-12),
        max_gap=max(gaps),
        sum_gap=sum(gaps),
    )


def targets_met(
    *,
    overall_reliability: float,
    readiness: float | None,
    end_availability: float | None = None,
    targets: OptimizationTargets,
) -> bool:
    if (
        targets.overall_reliability_min is not None
        and overall_reliability < targets.overall_reliability_min - 1e-12
    ):
        return False
    if targets.readiness_min is not None:
        if readiness is None:
            return False
        if readiness < targets.readiness_min - 1e-12:
            return False
    if targets.end_availability_min is not None:
        actual = end_availability if end_availability is not None else readiness
        if actual is None:
            return False
        if actual < targets.end_availability_min - 1e-12:
            return False
    return True


def parameter_objective(
    values: dict[str, float],
    definitions: Iterable[OptimizationParameterDefinition],
) -> ParameterObjective:
    """Return one ordered entry per selected parameter."""

    entries = tuple(
        ParameterObjectiveEntry(
            parameter_id=definition.parameter_id,
            parameter_type=definition.parameter_type,
            value=float(values.get(definition.parameter_id, 0.0)),
        )
        for definition in order_parameter_definitions(definitions)
    )
    return ParameterObjective(entries=entries)


def compare_parameter_objective(
    candidate: ParameterObjective,
    incumbent: ParameterObjective,
    *,
    tolerance: float = PARAMETER_TOLERANCE,
) -> int:
    """Lexicographically compare two per-parameter objective vectors.

    Returns ``1`` when the candidate is better, ``-1`` when worse, and ``0``
    when every parameter is equal within the comparison tolerance.

    Detection rate and Weibull ``eta`` are minimized because both directions
    increase the failure/risk exposure.  Weibull ``beta`` is deliberately
    skipped: it is a non-monotone shape parameter and must not be ranked by
    numeric magnitude.  Its own phase uses metric-proximity acceptance instead
    (see :meth:`AdaptiveNeighborhoodSearch.observe`).
    """

    for candidate_entry, incumbent_entry in zip(
        candidate.entries, incumbent.entries
    ):
        if candidate_entry.parameter_type == PHASE_WEIBULL_BETA:
            continue
        if candidate_entry.parameter_type in {
            PHASE_DETECTION,
            PHASE_WEIBULL_ETA,
        }:
            if candidate_entry.value < incumbent_entry.value - tolerance:
                return 1
            if candidate_entry.value > incumbent_entry.value + tolerance:
                return -1
        else:
            if candidate_entry.value > incumbent_entry.value + tolerance:
                return 1
            if candidate_entry.value < incumbent_entry.value - tolerance:
                return -1
    return 0


def clamp_parameter_value(value: float, parameter_type: str) -> float:
    """Apply the internal technical bounds for an optimization parameter."""

    if parameter_type == PHASE_DETECTION:
        return min(1.0, max(0.0, value))
    if parameter_type == PHASE_LAMBDA:
        return max(MIN_LAMBDA, float(value))
    if parameter_type in {PHASE_WEIBULL_BETA, PHASE_WEIBULL_ETA}:
        return max(MIN_WEIBULL_PARAMETER, float(value))
    if parameter_type == PHASE_REPAIR:
        return max(0.0, float(value))
    return float(value)


def _clamp(value: float, parameter_type: str) -> float:
    return clamp_parameter_value(value, parameter_type)


def _canonical(values: dict[str, float]) -> tuple[tuple[str, str], ...]:
    return tuple(
        (key, format(float(value), ".12g"))
        for key, value in sorted(values.items())
    )


class AdaptiveNeighborhoodSearch:
    """A single-candidate hierarchical coordinate search.

    The search state machine has four stages: find any feasible candidate,
    maximize every lambda independently, maximize every repair duration
    independently, then minimize every detection rate independently.
    Every accepted candidate must satisfy all configured metric targets.
    """

    def __init__(
        self,
        *,
        definitions: list[OptimizationParameterDefinition],
        initial_values: dict[str, float],
        targets: OptimizationTargets,
        max_iterations: int,
    ) -> None:
        self.definitions = order_parameter_definitions(definitions)
        self.targets = targets
        self.max_iterations = max_iterations
        self.initial_values = dict(initial_values)
        self.current_values = dict(initial_values)
        self.best_values = dict(initial_values)
        self.best_score: TargetScore | None = None
        self.best_metrics: dict[str, float | None] | None = None
        self.best_targets_met = False
        self.feasible = False
        self.phase = PHASE_FEASIBILITY
        self.finished = False
        self.stop_reason: str | None = None
        self.parameter_index = -1
        self.current_parameter_id: str | None = None
        self.step_scales: dict[str, float] = {
            item.parameter_id: INITIAL_PHASE_SCALES.get(
                item.parameter_type, 0.5
            )
            for item in self.definitions
        }
        self.visited: set[tuple[tuple[str, str], ...]] = {
            _canonical(self.current_values)
        }
        self.pending: list[dict[str, float]] = []
        self._built = False
        self.sweep_had_accept = False
        self._initial_observed = False
        self._progress_values = dict(initial_values)
        self._progress_score: TargetScore | None = None
        self._progress_metrics: dict[str, float | None] | None = None
        self._consecutive_no_improvement = 0
        self.last_was_best = False
        self.last_met = False
        self.last_accepted = False
        self.proposal_count = 0
        self._feasibility_grid: list[dict[str, float]] | None = None
        self._has_feasibility_lambda_grid = False

    @property
    def best_parameter_values(self) -> dict[str, float]:
        if self.feasible:
            return dict(self.best_values)
        return dict(self._progress_values)

    @property
    def best_metric_values(self) -> dict[str, float | None] | None:
        if self.feasible:
            return dict(self.best_metrics or {})
        return dict(self._progress_metrics or {}) or None

    @property
    def objective(self) -> ParameterObjective:
        return parameter_objective(self.best_values, self.definitions)

    @property
    def consecutive_no_improvement(self) -> int:
        return self._consecutive_no_improvement

    def observe(
        self,
        *,
        values: dict[str, float],
        overall_reliability: float,
        readiness: float | None,
        end_availability: float | None = None,
    ) -> tuple[bool, TargetScore, bool]:
        score = score_metrics(
            overall_reliability=overall_reliability,
            readiness=readiness,
            end_availability=end_availability,
            targets=self.targets,
        )
        metrics = {
            "overall_reliability": overall_reliability,
            "readiness": readiness,
            "end_availability": end_availability,
        }
        met = targets_met(
            overall_reliability=overall_reliability,
            readiness=readiness,
            end_availability=end_availability,
            targets=self.targets,
        )
        self.last_met = met
        self.last_was_best = False
        accepted = False

        if not self._initial_observed:
            self._initial_observed = True
            if met:
                self._accept_feasible(values, score, metrics)
                accepted = True
                self.last_was_best = True
                self._consecutive_no_improvement = 0
                self._enter_first_optimization_phase()
            else:
                self._progress_values = dict(values)
                self._progress_score = score
                self._progress_metrics = metrics
                self.current_values = dict(values)
                self.phase = PHASE_FEASIBILITY
                self._reset_sweep(accepted=False)
                self._consecutive_no_improvement = 1
            self.last_accepted = accepted
            return accepted, score, met

        if not self.feasible:
            if met:
                self._accept_feasible(values, score, metrics)
                accepted = True
                self.last_was_best = True
                self._consecutive_no_improvement = 0
                if self._has_feasibility_lambda_grid:
                    self._finish(STOP_FEASIBLE_GRID_CANDIDATE)
                else:
                    self._enter_first_optimization_phase()
            else:
                previous = self._progress_score
                if previous is None or score.key() < previous.key():
                    self._progress_values = dict(values)
                    self._progress_score = score
                    self._progress_metrics = metrics
                    self.current_values = dict(values)
                    accepted = True
                    self._consecutive_no_improvement = 0
                    self._reset_sweep(accepted=True)
                else:
                    self._consecutive_no_improvement += 1
            self.last_accepted = accepted
            return accepted, score, met

        if not met:
            self._consecutive_no_improvement += 1
            self.last_accepted = False
            return False, score, met

        if self.phase == PHASE_WEIBULL_BETA:
            # beta is non-monotone, so it is not ranked by numeric magnitude.
            # Instead a candidate is accepted only when it keeps every target
            # satisfied and moves the simulated metrics closer to (but not
            # below) the configured targets, i.e. it exposes more fault risk
            # without violating the constraints.  Ties keep the incumbent so
            # the search always terminates.
            candidate_margin = self._risk_margin(
                overall_reliability=overall_reliability,
                readiness=readiness,
                end_availability=end_availability,
            )
            incumbent_margin = self._risk_margin(
                overall_reliability=float(
                    (self.best_metrics or {}).get("overall_reliability", 0.0)
                ),
                readiness=(self.best_metrics or {}).get("readiness"),
                end_availability=(self.best_metrics or {}).get("end_availability"),
            )
            if (
                candidate_margin is not None
                and incumbent_margin is not None
                and self._margin_better(candidate_margin, incumbent_margin)
            ):
                self._accept_feasible(values, score, metrics)
                accepted = True
                self.last_was_best = True
                self._consecutive_no_improvement = 0
                self._reset_sweep(accepted=True)
            else:
                self._consecutive_no_improvement += 1
            self.last_accepted = accepted
            return accepted, score, met

        candidate_objective = parameter_objective(values, self.definitions)
        incumbent_objective = parameter_objective(
            self.best_values, self.definitions
        )
        if compare_parameter_objective(
            candidate_objective, incumbent_objective
        ) > 0:
            self._accept_feasible(values, score, metrics)
            accepted = True
            self.last_was_best = True
            self._consecutive_no_improvement = 0
            self._reset_sweep(accepted=True)
        else:
            self._consecutive_no_improvement += 1
        self.last_accepted = accepted
        return accepted, score, met

    def propose(self) -> dict[str, float] | None:
        if self.finished:
            return None
        while True:
            while self.pending:
                candidate = self.pending.pop(0)
                key = _canonical(candidate)
                if key in self.visited:
                    continue
                if key == _canonical(self.current_values):
                    continue
                self.visited.add(key)
                self.proposal_count += 1
                return candidate

            if not self._built:
                self._built = True
                self.pending = self._build_candidates()
                if self.pending:
                    continue

            if self.sweep_had_accept:
                self.sweep_had_accept = False
                self._built = False
                continue

            if self._shrink_scale():
                self._built = False
                continue

            if not self._advance_phase():
                return None

    def _accept_feasible(
        self,
        values: dict[str, float],
        score: TargetScore,
        metrics: dict[str, float | None],
    ) -> None:
        self.feasible = True
        self.best_values = dict(values)
        self.current_values = dict(values)
        self.best_score = score
        self.best_metrics = dict(metrics)
        self.best_targets_met = True

    def _risk_margin(
        self,
        *,
        overall_reliability: float,
        readiness: float | None,
        end_availability: float | None = None,
    ) -> tuple[float, ...] | None:
        """Return the feasible-side safety margins for configured targets.

        Each entry is ``actual - target`` and is only defined when the metric
        still satisfies its target.  Smaller margins mean the candidate sits
        closer to the target boundary, which corresponds to a higher fault risk
        while remaining feasible.  ``None`` means at least one target is not
        satisfied and therefore the candidate cannot be ranked.
        """

        margins: list[float] = []
        if self.targets.overall_reliability_min is not None:
            margins.append(
                overall_reliability - self.targets.overall_reliability_min
            )
        if self.targets.readiness_min is not None:
            if readiness is None:
                return None
            margins.append(readiness - self.targets.readiness_min)
        if self.targets.end_availability_min is not None:
            actual = end_availability if end_availability is not None else readiness
            if actual is None:
                return None
            margins.append(actual - self.targets.end_availability_min)
        if not margins:
            return None
        if any(margin < -PARAMETER_TOLERANCE for margin in margins):
            return None
        return tuple(max(0.0, margin) for margin in margins)

    @staticmethod
    def _margin_better(
        candidate: tuple[float, ...], incumbent: tuple[float, ...]
    ) -> bool:
        """Lexicographic minimization of margin vectors (smaller is better)."""

        for candidate_value, incumbent_value in zip(candidate, incumbent):
            if candidate_value < incumbent_value - PARAMETER_TOLERANCE:
                return True
            if candidate_value > incumbent_value + PARAMETER_TOLERANCE:
                return False
        return False

    def _reset_sweep(self, *, accepted: bool) -> None:
        self.pending = []
        self._built = False
        self.sweep_had_accept = accepted

    def _current_parameter_ids(self) -> list[str]:
        if self.phase == PHASE_FEASIBILITY:
            return [item.parameter_id for item in self.definitions]
        if self.current_parameter_id is None:
            return []
        return [self.current_parameter_id]

    def _build_candidates(self) -> list[dict[str, float]]:
        candidates: list[dict[str, float]] = []
        base = self.current_values
        if self.phase == PHASE_FEASIBILITY:
            if self._feasibility_grid is None:
                lambda_definitions = [
                    item for item in self.definitions
                    if item.parameter_type == PHASE_LAMBDA
                ]
                self._feasibility_grid = []
                if lambda_definitions:
                    self._has_feasibility_lambda_grid = True
                    fractions = [
                        1.0 - step / FEASIBILITY_LAMBDA_GRID_STEPS
                        for step in range(1, FEASIBILITY_LAMBDA_GRID_STEPS + 1)
                    ]
                    import itertools

                    fraction_vectors = list(
                        itertools.product(
                            fractions, repeat=len(lambda_definitions)
                        )
                    )
                    diagonal = [
                        (fraction,) * len(lambda_definitions)
                        for fraction in fractions
                    ]
                    diagonal_set = set(diagonal)
                    remaining = [
                        vector
                        for vector in fraction_vectors
                        if vector not in diagonal_set
                    ]
                    remaining.sort(
                        key=lambda vector: sum(
                            self.initial_values[item.parameter_id] * fraction
                            for item, fraction in zip(
                                lambda_definitions, vector
                            )
                        ),
                        reverse=True,
                    )
                    for fraction_vector in [*diagonal, *remaining]:
                        candidate = dict(self.current_values)
                        for definition, fraction in zip(
                            lambda_definitions, fraction_vector
                        ):
                            current = float(
                                self.initial_values[definition.parameter_id]
                            )
                            candidate[definition.parameter_id] = max(
                                MIN_LAMBDA, current * fraction
                            )
                        self._feasibility_grid.append(candidate)
            while self._feasibility_grid:
                candidate = self._feasibility_grid.pop(0)
                if _canonical(candidate) not in self.visited:
                    return [candidate]
            for definition in self.definitions:
                parameter_id = definition.parameter_id
                current = float(base.get(parameter_id, 0.0))
                scale = self.step_scales[parameter_id]
                if definition.parameter_type == PHASE_WEIBULL_BETA:
                    # beta has no monotone risk direction, so the feasibility
                    # sweep probes both sides of the shape parameter.
                    for factor in (1.0 + scale, 1.0 - scale):
                        value = _clamp(
                            current * factor, PHASE_WEIBULL_BETA
                        )
                        if abs(value - current) <= PARAMETER_TOLERANCE:
                            continue
                        candidate = dict(base)
                        candidate[parameter_id] = value
                        candidates.append(candidate)
                    continue
                if definition.parameter_type == PHASE_LAMBDA:
                    # Feasibility search lowers risk by decreasing lambda.
                    value = _clamp(current * (1.0 - scale), PHASE_LAMBDA)
                    if value >= current - PARAMETER_TOLERANCE:
                        continue
                elif definition.parameter_type == PHASE_WEIBULL_ETA:
                    # Feasibility search lowers risk by increasing eta.
                    value = _clamp(
                        current * (1.0 + scale), PHASE_WEIBULL_ETA
                    )
                    if value <= current + PARAMETER_TOLERANCE:
                        continue
                elif definition.parameter_type == PHASE_REPAIR:
                    if current <= 0:
                        continue
                    value = _clamp(current * (1.0 - scale), PHASE_REPAIR)
                    if value >= current - PARAMETER_TOLERANCE:
                        continue
                elif definition.parameter_type == PHASE_DETECTION:
                    value = _clamp(current + scale, PHASE_DETECTION)
                    if value <= current + PARAMETER_TOLERANCE:
                        continue
                else:
                    continue
                candidate = dict(base)
                candidate[parameter_id] = value
                candidates.append(candidate)
        else:
            parameter_id = self.current_parameter_id
            if parameter_id is None:
                return []
            definition = next(
                item
                for item in self.definitions
                if item.parameter_id == parameter_id
            )
            if definition.parameter_type != self.phase:
                return []
            current = float(base.get(parameter_id, 0.0))
            scale = self.step_scales[parameter_id]
            if self.phase == PHASE_WEIBULL_BETA:
                # Bidirectional geometric probe.  Acceptance is metric-based,
                # so both sides are offered to the evaluator.
                for factor in (1.0 + scale, 1.0 - scale):
                    value = _clamp(current * factor, PHASE_WEIBULL_BETA)
                    if abs(value - current) <= PARAMETER_TOLERANCE:
                        continue
                    candidate = dict(base)
                    candidate[parameter_id] = value
                    candidates.append(candidate)
                return self._unique_candidates(candidates)
            if self.phase == PHASE_LAMBDA:
                value = _clamp(current * (1.0 + scale), PHASE_LAMBDA)
                if value <= current + PARAMETER_TOLERANCE:
                    return []
            elif self.phase == PHASE_WEIBULL_ETA:
                # Lower eta raises the failure risk at the same exposure.
                value = _clamp(
                    current * (1.0 - scale), PHASE_WEIBULL_ETA
                )
                if value >= current - PARAMETER_TOLERANCE:
                    return []
            elif self.phase == PHASE_REPAIR:
                if current > 0:
                    value = _clamp(
                        current * (1.0 + scale), PHASE_REPAIR
                    )
                else:
                    value = _clamp(
                        current + max(scale, MIN_PHASE_SCALE),
                        PHASE_REPAIR,
                    )
                if value <= current + PARAMETER_TOLERANCE:
                    return []
            elif self.phase == PHASE_DETECTION:
                value = _clamp(current - scale, PHASE_DETECTION)
                if value >= current - PARAMETER_TOLERANCE:
                    return []
            else:
                return []
            candidate = dict(base)
            candidate[parameter_id] = value
            candidates.append(candidate)
        return self._unique_candidates(candidates)

    def _unique_candidates(
        self, candidates: list[dict[str, float]]
    ) -> list[dict[str, float]]:
        unique: list[dict[str, float]] = []
        seen: set[tuple[tuple[str, str], ...]] = set()
        for candidate in candidates:
            key = _canonical(candidate)
            if key in seen or key in self.visited:
                continue
            seen.add(key)
            unique.append(candidate)
        return unique

    def _shrink_scale(self) -> bool:
        ids = self._current_parameter_ids()
        if not ids:
            return False
        changed = False
        for parameter_id in ids:
            current = self.step_scales[parameter_id]
            if current > MIN_PHASE_SCALE:
                self.step_scales[parameter_id] = max(
                    MIN_PHASE_SCALE, current * 0.5
                )
                changed = True
        return changed

    def _enter_parameter(self, index: int) -> bool:
        if index >= len(self.definitions):
            self._finish(STOP_TARGETS_MET_SEARCH_COMPLETE)
            return False
        self.parameter_index = index
        definition = self.definitions[index]
        self.current_parameter_id = definition.parameter_id
        self.phase = definition.parameter_type
        self.step_scales[definition.parameter_id] = (
            INITIAL_PHASE_SCALES.get(definition.parameter_type, 0.5)
        )
        self.pending = []
        self._built = False
        self.sweep_had_accept = False
        return True

    def _enter_first_optimization_phase(self) -> None:
        if not self._enter_parameter(0):
            return

    def _advance_phase(self) -> bool:
        if self.phase == PHASE_FEASIBILITY:
            if not self.feasible:
                self._finish(STOP_NO_FEASIBLE_SOLUTION)
                return False
            return self._enter_parameter(0)
        if self.current_parameter_id is None:
            return self._enter_parameter(0)
        return self._enter_parameter(self.parameter_index + 1)

    def _finish(self, reason: str) -> None:
        if self.finished:
            return
        self.finished = True
        self.stop_reason = reason
        self.phase = PHASE_COMPLETE


__all__ = [
    "AdaptiveNeighborhoodSearch",
    "MIN_LAMBDA",
    "MIN_PHASE_SCALE",
    "MIN_WEIBULL_PARAMETER",
    "PARAMETER_PHASE_ORDER",
    "PARAMETER_TOLERANCE",
    "PARAMETER_TYPE_PRIORITY",
    "PHASE_WEIBULL_BETA",
    "PHASE_WEIBULL_ETA",
    "ParameterObjective",
    "ParameterObjectiveEntry",
    "STOP_NO_FEASIBLE_SOLUTION",
    "STOP_NO_IMPROVEMENT",
    "STOP_SEARCH_BUDGET_EXHAUSTED",
    "STOP_TARGETS_MET_SEARCH_COMPLETE",
    "STOP_USER_CANCELLED",
    "TargetScore",
    "clamp_parameter_value",
    "compare_parameter_objective",
    "order_parameter_definitions",
    "parameter_objective",
    "score_metrics",
    "targets_met",
]
