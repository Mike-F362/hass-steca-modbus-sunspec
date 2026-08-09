"""Entity scope: one table that decides which entities exist and are enabled.

The integration knows far more registers and process data than anyone wants
in their recorder database. Instead of hard-coding that trade-off, the user
picks a scope in the config/options flow. This module is the *only* place
where the levels are defined - platforms just build a `ScopeCandidate` per
entity and ask `include()` / `enabled()`.

The four levels
---------------
``minimal``  Only what is needed to see and control the plant: AC/DC power,
             yield, inverter state, and the regulation entities. Everything
             else is not created at all.
``default``  The curated catalogue, i.e. the behaviour of v1.7.0: every known
             entity is created, a core set is enabled, the rest is created
             disabled and can be switched on with one click.
``all``      Everything the device really delivers is enabled. Two exceptions
             stay disabled (but are still created, so they remain one click
             away):
               * entities the official `kostal_plenticore` integration
                 deliberately disables - currently only
                 `scb:event/Event:ActiveErrorCnt`, which carries
                 `entity_registry_enabled_default=False` upstream;
               * register blocks for hardware that is not fitted (SunSpec
                 model 802 - this inverter reports the model but has no
                 battery, so every value is a constant or "not implemented").
             Pure noise (scale factors, padding, heartbeats, timestamps) is
             not created at all.
``verbose``  Literally everything, no filter: noise registers, `*_SF` scale
             factors, padding, model 802, update timestamps. Meant for
             diagnosis and reverse engineering, not for permanent operation.

Why "noise" is a category at all
--------------------------------
SunSpec scale factors (`*_SF`) and padding words are implementation details
of the register encoding - their value is already applied to the point they
belong to, so a separate entity carries no information. Heartbeat counters
and timestamps change on every poll and would write a state to the database
every few seconds without ever telling the user anything. They are therefore
excluded everywhere except in ``verbose``.
"""

from __future__ import annotations

from dataclasses import dataclass

from .const import (
    DEFAULT_ENTITY_SCOPE,
    ENTITY_SCOPES,
    SCOPE_ALL,
    SCOPE_MINIMAL,
    SCOPE_VERBOSE,
)

# SunSpec point types that are encoding artefacts rather than measurements.
NOISE_POINT_TYPES: frozenset[str] = frozenset({"sunssf", "pad"})

# SunSpec points that change on every poll without carrying information.
# Keyed by model id; the values are point keys (fixed block or repeating
# block - the keys are unique enough within a model).
NOISE_SUNSPEC_POINTS: dict[int, frozenset[str]] = {
    # MPPT: per-tracker timestamp plus the global timestamp period.
    160: frozenset({"Tms", "TmsPer"}),
    # Battery: the two heartbeat counters and the alarm reset register.
    802: frozenset({"Hb", "CtrlHb", "AlmRst"}),
}

# SunSpec models that describe hardware this inverter does not have. The
# model is present in the register chain, but every value is meaningless.
SPECULATIVE_SUNSPEC_MODELS: frozenset[int] = frozenset({802})

# Web API process data that is pure noise: a timestamp that moves on every
# firmware check and says nothing about the plant.
NOISE_API_KEYS: frozenset[str] = frozenset({"scb:update/Update:StatusTime"})

# Process data the official Home Assistant integration `kostal_plenticore`
# creates but deliberately leaves disabled (`entity_registry_enabled_default
# =False` in homeassistant/components/kostal_plenticore/sensor.py). Verified
# against the `dev` branch on 2026-08-03; it is the only such entry there.
OFFICIALLY_DISABLED_API_KEYS: frozenset[str] = frozenset(
    {"scb:event/Event:ActiveErrorCnt"}
)

# The minimal set, expressed as stable candidate keys. Combined sensors use
# their catalogue key, web API sensors their "module/id", SunSpec points
# "model/point", and the regulation entities their control key.
MINIMAL_KEYS: frozenset[str] = frozenset(
    {
        # Power flow - what a PV plant is actually about.
        "combined/ac_power",
        "combined/dc_power",
        "combined/dc1_power",
        "combined/dc2_power",
        "combined/yield_total",
        "api/devices:local/Home_P",
        "api/devices:local/Grid_P",
        # Feed-in regulation: switch, both numbers and the status readback.
        "control/regulation_switch",
        "control/feedin_limit",
        "control/manual_setpoint",
        "control/modbus_setpoint",
        "control/target_export_w",
        "control/regulation_status",
        # Rediscovery must stay reachable in every scope.
        "control/rediscover",
    }
)


@dataclass(frozen=True)
class ScopeCandidate:
    """One prospective entity, described in scope-relevant terms only.

    Platforms build this from their own catalogue entry; the scope rules
    never need to know what kind of entity it is.
    """

    key: str
    """Stable identifier, e.g. "api/devices:local:ac/P" or "sunspec/103/St"."""

    curated_default: bool = False
    """Enabled in the ``default`` scope (the v1.7.0 `enabled_default`)."""

    official_disabled: bool = False
    """`kostal_plenticore` disables this on purpose - stay disabled in ``all``."""

    noise: bool = False
    """Scale factor, padding, heartbeat or timestamp - only in ``verbose``."""

    speculative: bool = False
    """Register block for hardware that is not fitted (SunSpec model 802)."""

    @property
    def core(self) -> bool:
        """Part of the ``minimal`` set."""
        return self.key in MINIMAL_KEYS


def include(scope: str, candidate: ScopeCandidate) -> bool:
    """Whether the entity is created at all.

    Not creating beats creating-and-disabling for the minimal scope: the user
    picked it to keep the entity list short, and a disabled entity still shows
    up in the entity list.
    """
    if scope == SCOPE_VERBOSE:
        return True
    if scope == SCOPE_MINIMAL:
        return candidate.core
    # default and all: everything from the catalogue except pure noise.
    return not candidate.noise


def enabled(scope: str, candidate: ScopeCandidate) -> bool:
    """Whether the entity is enabled in the entity registry by default."""
    if scope == SCOPE_VERBOSE:
        return True
    if scope == SCOPE_MINIMAL:
        # Everything that survived `include()` is wanted, so enable it.
        return candidate.core
    if scope == SCOPE_ALL:
        return not (candidate.official_disabled or candidate.speculative)
    # SCOPE_DEFAULT - reproduce the curated v1.7.0 behaviour verbatim.
    return candidate.curated_default


def resolve(scope: str, candidate: ScopeCandidate) -> tuple[bool, bool]:
    """Return ``(create_it, enable_it)`` for one candidate in one go."""
    return include(scope, candidate), enabled(scope, candidate)


def normalize(scope: str | None) -> str:
    """Map an unknown/missing scope onto the default instead of failing."""
    return scope if scope in ENTITY_SCOPES else DEFAULT_ENTITY_SCOPE


def sunspec_candidate_key(model_id: int, point_key: str) -> str:
    """Candidate key for a SunSpec fixed-block point."""
    return f"sunspec/{model_id}/{point_key}"


def sunspec_mppt_candidate_key(module_index: int, point_key: str) -> str:
    """Candidate key for a point inside a model 160 repeating block."""
    return f"sunspec/160/{module_index}/{point_key}"
