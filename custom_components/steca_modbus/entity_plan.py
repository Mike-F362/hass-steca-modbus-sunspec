"""Single enumeration of every entity this integration could create.

Platforms used to each carry their own "which entities exist" logic, which
made the entity scope (see entity_scope.py) impossible to reason about and
impossible to count. Now there is one plan: `plan(runtime)` walks the
discovered sources and yields a `PlannedEntity` per prospective entity, and
the platforms just filter it by `platform`.

That also gives the scope counts for free - `scope_report.py` runs the same
plan against every scope without instantiating a single entity.

Availability beats scope: an entity whose source the device does not provide
is never planned, not even in ``verbose``. ``verbose`` means "show every
register the device really has", not "invent entities".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import entity_scope
from .api_sensors import ApiSensorDef
from .combined_sensors import (
    COMBINED_SENSORS,
    COVERED_SUNSPEC_FIELDS,
    CombinedSensorDef,
)
from .entity_scope import ScopeCandidate
from .sunspec_models import SUNSPEC_MODELS, SunSpecPoint

PLATFORM_SENSOR = "sensor"
PLATFORM_NUMBER = "number"
PLATFORM_SWITCH = "switch"
PLATFORM_BUTTON = "button"

KIND_COMBINED = "combined"
KIND_API = "api"
KIND_SUNSPEC = "sunspec"
KIND_SUNSPEC_MPPT = "sunspec_mppt"
KIND_CONTROL = "control"


@dataclass(frozen=True)
class PlannedEntity:
    """One prospective entity plus everything a platform needs to build it."""

    platform: str
    kind: str
    candidate: ScopeCandidate
    definition: Any = None
    diagnostic: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        """Shorthand for the underlying candidate key."""
        return self.candidate.key


# ── Control entities (regulation, diagnostics, rediscovery) ─────────────────
#
# `needs` says which runtime pieces must exist. Entities that could never
# work are not planned at all instead of showing up as "unavailable".
_CONTROL_ENTITIES: tuple[dict[str, Any], ...] = (
    {
        "id": "modbus_setpoint",
        "platform": PLATFORM_SENSOR,
        "needs": ("control",),
        "curated_default": True,
    },
    {
        "id": "target_export_w",
        "platform": PLATFORM_SENSOR,
        "needs": ("controller",),
        "curated_default": True,
    },
    {
        "id": "regulation_status",
        "platform": PLATFORM_SENSOR,
        "needs": ("controller",),
        "curated_default": True,
    },
    {
        "id": "available_ids",
        "platform": PLATFORM_SENSOR,
        "needs": ("web_api",),
        "curated_default": False,
        "diagnostic": True,
    },
    {
        "id": "feedin_limit",
        "platform": PLATFORM_NUMBER,
        "needs": ("controller",),
        "curated_default": True,
    },
    {
        "id": "manual_setpoint",
        "platform": PLATFORM_NUMBER,
        "needs": ("control",),
        "curated_default": True,
    },
    {
        "id": "regulation_switch",
        "platform": PLATFORM_SWITCH,
        "needs": ("control",),
        "curated_default": True,
    },
    {
        "id": "rediscover",
        "platform": PLATFORM_BUTTON,
        "needs": (),
        "curated_default": True,
        "diagnostic": True,
    },
)


def _runtime_has(runtime: Any, requirement: str) -> bool:
    if requirement == "control":
        return getattr(runtime, "control", None) is not None
    if requirement == "controller":
        return getattr(runtime, "controller", None) is not None
    if requirement == "web_api":
        return getattr(runtime, "coordinator", None) is not None
    if requirement == "modbus":
        return getattr(runtime, "sunspec_coordinator", None) is not None
    raise ValueError(f"unknown runtime requirement: {requirement}")


def available_api_definitions(runtime: Any) -> list[ApiSensorDef]:
    """Web API sensor definitions the device actually reports."""
    coordinator = getattr(runtime, "coordinator", None)
    if coordinator is None:
        return []
    return list(getattr(coordinator.api, "sensor_defs", []) or [])


def available_api_keys(runtime: Any) -> set[str]:
    """Return the keys of every web API sensor the device actually reports."""
    return {d.key for d in available_api_definitions(runtime)}


def available_sunspec_models(runtime: Any) -> set[int]:
    """Return the SunSpec model ids found on the device."""
    coordinator = getattr(runtime, "sunspec_coordinator", None)
    if coordinator is None:
        return set()
    return set(coordinator.reader.models)


def mppt_module_count(runtime: Any) -> int:
    """Return the number of MPP trackers the device reported in model 160."""
    coordinator = getattr(runtime, "sunspec_coordinator", None)
    if coordinator is None:
        return 0
    modules = (coordinator.data or {}).get(160, {}).get("_modules", [])
    return len(modules)


# ── Candidate construction per source ───────────────────────────────────────


def _combined_candidate(definition: CombinedSensorDef) -> ScopeCandidate:
    return ScopeCandidate(
        key=f"{KIND_COMBINED}/{definition.key}",
        curated_default=definition.enabled_default,
    )


def _api_candidate(definition: ApiSensorDef) -> ScopeCandidate:
    return ScopeCandidate(
        key=f"{KIND_API}/{definition.key}",
        curated_default=definition.enabled_default,
        official_disabled=definition.key in entity_scope.OFFICIALLY_DISABLED_API_KEYS,
        noise=definition.key in entity_scope.NOISE_API_KEYS,
    )


def _sunspec_point_is_noise(model_id: int, point: SunSpecPoint) -> bool:
    if point.type in entity_scope.NOISE_POINT_TYPES:
        return True
    if point.key in entity_scope.NOISE_SUNSPEC_POINTS.get(model_id, frozenset()):
        return True
    # Points without a display name are register-layout artefacts by
    # construction (scale factors, padding); they only exist so the decoder
    # can apply them.
    return not point.name


def _sunspec_candidate(
    model_id: int, point: SunSpecPoint, curated: bool
) -> ScopeCandidate:
    return ScopeCandidate(
        key=entity_scope.sunspec_candidate_key(model_id, point.key),
        curated_default=curated,
        noise=_sunspec_point_is_noise(model_id, point),
        speculative=model_id in entity_scope.SPECULATIVE_SUNSPEC_MODELS,
    )


def _mppt_candidate(module_index: int, point: SunSpecPoint) -> ScopeCandidate:
    return ScopeCandidate(
        key=entity_scope.sunspec_mppt_candidate_key(module_index, point.key),
        curated_default=point.enabled_default,
        noise=_sunspec_point_is_noise(160, point),
    )


# ── The plan ────────────────────────────────────────────────────────────────


def plan(runtime: Any) -> list[PlannedEntity]:
    """Every entity this runtime could produce, before the scope filter."""
    planned: list[PlannedEntity] = []
    api_keys = available_api_keys(runtime)
    models = available_sunspec_models(runtime)

    # 1. Combined sensors - one entity fed by whichever source exists.
    covered_api_keys: set[str] = set()
    for definition in COMBINED_SENSORS:
        has_sunspec = definition.sunspec_model in models
        has_api = definition.api_key in api_keys
        if not has_sunspec and not has_api:
            continue
        planned.append(
            PlannedEntity(
                platform=PLATFORM_SENSOR,
                kind=KIND_COMBINED,
                candidate=_combined_candidate(definition),
                definition=definition,
                diagnostic=definition.diagnostic,
                extra={"has_sunspec": has_sunspec, "has_api": has_api},
            )
        )
        if definition.api_key:
            covered_api_keys.add(definition.api_key)

    # 2. Web API sensors that no combined sensor already covers.
    for api_definition in available_api_definitions(runtime):
        if api_definition.key in covered_api_keys:
            continue
        planned.append(
            PlannedEntity(
                platform=PLATFORM_SENSOR,
                kind=KIND_API,
                candidate=_api_candidate(api_definition),
                definition=api_definition,
                diagnostic=api_definition.diagnostic,
            )
        )

    # 3. SunSpec register points.
    for model_id, model in SUNSPEC_MODELS.items():
        if model_id not in models:
            continue
        covered = COVERED_SUNSPEC_FIELDS.get(model_id, frozenset())

        if model_id == 160:
            for index in range(mppt_module_count(runtime)):
                for point in model.repeating_points:
                    if point.key in covered:
                        continue
                    planned.append(
                        PlannedEntity(
                            platform=PLATFORM_SENSOR,
                            kind=KIND_SUNSPEC_MPPT,
                            candidate=_mppt_candidate(index, point),
                            definition=point,
                            diagnostic=point.diagnostic,
                            extra={"module_index": index},
                        )
                    )
            # Model 160 also has a fixed block (N, Evt, the scale factors).
        for point in model.points:
            if point.key in covered:
                continue
            curated = (
                model.enabled_default and point.enabled_default and bool(point.name)
            )
            planned.append(
                PlannedEntity(
                    platform=PLATFORM_SENSOR,
                    kind=KIND_SUNSPEC,
                    candidate=_sunspec_candidate(model_id, point, curated),
                    definition=point,
                    diagnostic=model.diagnostic or point.diagnostic,
                    extra={"model_id": model_id},
                )
            )

    # 4. Regulation, diagnostics and rediscovery.
    for spec in _CONTROL_ENTITIES:
        if not all(_runtime_has(runtime, need) for need in spec["needs"]):
            continue
        planned.append(
            PlannedEntity(
                platform=spec["platform"],
                kind=KIND_CONTROL,
                candidate=ScopeCandidate(
                    key=f"{KIND_CONTROL}/{spec['id']}",
                    curated_default=spec["curated_default"],
                ),
                definition=spec["id"],
                diagnostic=spec.get("diagnostic", False),
            )
        )

    return planned


def for_platform(runtime: Any, platform: str) -> list[tuple[PlannedEntity, bool]]:
    """Planned entities for one platform, scope-filtered.

    Returns `(planned, enabled_by_default)` pairs for everything the current
    scope wants created.
    """
    scope = entity_scope.normalize(getattr(runtime, "scope", None))
    result: list[tuple[PlannedEntity, bool]] = []
    for item in plan(runtime):
        if item.platform != platform:
            continue
        create, enabled = entity_scope.resolve(scope, item.candidate)
        if create:
            result.append((item, enabled))
    return result
