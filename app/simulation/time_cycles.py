"""Pure graph helpers for the automatic simulation-time estimator.

This module deliberately contains no Process IR or simulation knowledge.  It
only provides strongly-connected-component discovery and bounded simple-cycle
enumeration for small loop regions.
"""

from __future__ import annotations

from collections import deque


class CycleEnumerationLimit(Exception):
    """Raised when simple-cycle enumeration exceeds its safety budget."""


def _deduplicated_adjacency(
    node_ids: list[str], adjacency: dict[str, list[str]]
) -> dict[str, list[str]]:
    known = set(node_ids)
    result: dict[str, list[str]] = {node_id: [] for node_id in node_ids}
    for node_id in node_ids:
        seen: set[str] = set()
        for target in adjacency.get(node_id, []):
            if target not in known or target in seen:
                continue
            seen.add(target)
            result[node_id].append(target)
    return result


def strongly_connected_components(
    node_ids: list[str],
    adjacency: dict[str, list[str]],
) -> list[list[str]]:
    """Return SCCs using an iterative Kosaraju implementation.

    Iterative traversal avoids recursion-depth failures on large imported
    processes while keeping the result deterministic for a given input order.
    """

    if not node_ids:
        return []

    graph = _deduplicated_adjacency(node_ids, adjacency)
    reverse: dict[str, list[str]] = {node_id: [] for node_id in node_ids}
    for source in node_ids:
        for target in graph[source]:
            reverse[target].append(source)

    visited: set[str] = set()
    order: list[str] = []

    for root in node_ids:
        if root in visited:
            continue
        visited.add(root)
        stack: list[tuple[str, int]] = [(root, 0)]
        while stack:
            node, index = stack[-1]
            children = graph[node]
            if index < len(children):
                child = children[index]
                stack[-1] = (node, index + 1)
                if child not in visited:
                    visited.add(child)
                    stack.append((child, 0))
            else:
                order.append(node)
                stack.pop()

    assigned: set[str] = set()
    components: list[list[str]] = []
    for root in reversed(order):
        if root in assigned:
            continue
        component: list[str] = []
        stack = [root]
        assigned.add(root)
        while stack:
            node = stack.pop()
            component.append(node)
            for previous in reverse[node]:
                if previous not in assigned:
                    assigned.add(previous)
                    stack.append(previous)
        components.append(component)
    return components


def condensation_topological_order(
    components: list[list[str]],
    adjacency: dict[str, list[str]],
) -> list[int]:
    """Return SCC indices in a deterministic topological order."""

    component_of: dict[str, int] = {}
    for index, component in enumerate(components):
        for node_id in component:
            component_of[node_id] = index

    edges: dict[int, set[int]] = {
        index: set() for index in range(len(components))
    }
    for source, targets in adjacency.items():
        source_component = component_of.get(source)
        if source_component is None:
            continue
        for target in targets:
            target_component = component_of.get(target)
            if (
                target_component is not None
                and target_component != source_component
            ):
                edges[source_component].add(target_component)

    indegree = {index: 0 for index in range(len(components))}
    for targets in edges.values():
        for target in targets:
            indegree[target] += 1

    queue = deque(
        index for index in range(len(components)) if indegree[index] == 0
    )
    order: list[int] = []
    while queue:
        current = queue.popleft()
        order.append(current)
        for target in sorted(edges[current]):
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)

    if len(order) != len(components):
        # A condensation graph must be acyclic.  This is defensive only.
        seen = set(order)
        order.extend(index for index in range(len(components)) if index not in seen)
    return order


def simple_cycles_from(
    entry: str,
    allowed_nodes: set[str],
    adjacency: dict[str, list[str]],
    *,
    expansion_limit: int,
) -> list[tuple[str, ...]]:
    """Enumerate simple cycles that start and end at ``entry``.

    The returned path contains ``entry`` once and never repeats another node.
    ``CycleEnumerationLimit`` is raised when the search budget is exhausted.
    """

    cycles: list[tuple[str, ...]] = []
    path: list[str] = [entry]
    on_path: set[str] = {entry}
    expansions = 0

    def visit(node: str) -> None:
        nonlocal expansions
        for target in adjacency.get(node, []):
            if target not in allowed_nodes:
                continue
            expansions += 1
            if expansions > expansion_limit:
                raise CycleEnumerationLimit
            if target == entry:
                cycles.append(tuple(path))
                continue
            if target in on_path:
                continue
            path.append(target)
            on_path.add(target)
            visit(target)
            on_path.remove(target)
            path.pop()

    visit(entry)
    return cycles


__all__ = [
    "CycleEnumerationLimit",
    "condensation_topological_order",
    "simple_cycles_from",
    "strongly_connected_components",
]
