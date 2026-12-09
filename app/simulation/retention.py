"""Compact persisted run artifacts to aggregate metrics and run metadata."""

from app.evaluation.models import EvaluationResult
from app.simulation.models import SimulationResult


def compact_simulation_result(result: SimulationResult) -> SimulationResult:
    """Drop event histories and per-entity detail from a persisted result."""

    return result.model_copy(
        update={"entities": [], "reliability_samples": [], "events": []}
    )


def compact_evaluation_result(result: EvaluationResult) -> EvaluationResult:
    """Keep aggregate indicators while dropping per-entity metric detail."""

    return result.model_copy(
        update={
            "entities": [],
            "nodes": [
                node.model_copy(update={"per_entity_metrics": []})
                for node in result.nodes
            ],
        }
    )
