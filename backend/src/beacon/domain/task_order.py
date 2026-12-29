"""The order linked tasks run in. Plain Python: ids in, ids out.

An *edge* ``(task, waits_for)`` says that ``task`` starts only once
``waits_for`` is done.
"""

from collections import deque
from collections.abc import Iterable, Sequence

Edge = tuple[str, str]


def order_of_work(task_ids: Sequence[str], edges: Iterable[Edge]) -> list[str]:
    """``task_ids`` so that each comes after everything it waits for. Tasks
    that do not wait for each other keep the order they were given in; edges
    to tasks outside the list are ignored.

    Tasks in a circle (the board refuses to make one) come last, in the given
    order: a list for a person must never lose a task."""
    waits: dict[str, set[str]] = {task_id: set() for task_id in task_ids}
    for task_id, waits_for in edges:
        if task_id in waits and waits_for in waits:
            waits[task_id].add(waits_for)
    ordered: list[str] = []
    placed: set[str] = set()
    while len(ordered) < len(waits):
        # Everything that could start now, side by side.
        ready = [t for t in waits if t not in placed and waits[t] <= placed]
        if not ready:
            ready = [t for t in waits if t not in placed]
        ordered += ready
        placed.update(ready)
    return ordered


def through(start: str, edges: Iterable[Edge]) -> dict[str, str | None]:
    """Every task reached from ``start`` along the edges, with the task it is
    reached through: the one a step nearer to ``start``, or None for a direct
    link. The shortest way counts, so a task linked both ways is direct."""
    nexts: dict[str, list[str]] = {}
    for source, target in edges:
        nexts.setdefault(source, []).append(target)
    found: dict[str, str | None] = {}
    queue = deque([start])
    while queue:
        current = queue.popleft()
        for target in nexts.get(current, []):
            if target != start and target not in found:
                found[target] = None if current == start else current
                queue.append(target)
    return found
