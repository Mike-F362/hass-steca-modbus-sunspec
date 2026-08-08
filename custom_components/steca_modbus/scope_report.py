"""Counts entities per scope without creating any.

Used for the ``verbose`` warning at setup time and for the table in the
README. Runs the very same plan and the very same rules the platforms use,
so the numbers cannot drift away from reality.
"""

from __future__ import annotations

from typing import Any

from . import entity_scope
from .const import ENTITY_SCOPES
from .entity_plan import PlannedEntity, plan


def count_created(
    runtime: Any, planned: list[PlannedEntity] | None = None
) -> dict[str, int]:
    """How many entities each scope creates (enabled or not)."""
    items = plan(runtime) if planned is None else planned
    return {
        scope: sum(1 for item in items if entity_scope.include(scope, item.candidate))
        for scope in ENTITY_SCOPES
    }


def count_enabled(
    runtime: Any, planned: list[PlannedEntity] | None = None
) -> dict[str, int]:
    """How many entities each scope has enabled after setup."""
    items = plan(runtime) if planned is None else planned
    counts: dict[str, int] = {}
    for scope in ENTITY_SCOPES:
        counts[scope] = sum(
            1
            for item in items
            if entity_scope.include(scope, item.candidate)
            and entity_scope.enabled(scope, item.candidate)
        )
    return counts


def report(runtime: Any) -> dict[str, dict[str, int]]:
    """Both numbers per scope: ``{scope: {"created": n, "enabled": m}}``."""
    items = plan(runtime)
    created = count_created(runtime, items)
    enabled = count_enabled(runtime, items)
    return {
        scope: {"created": created[scope], "enabled": enabled[scope]}
        for scope in ENTITY_SCOPES
    }
