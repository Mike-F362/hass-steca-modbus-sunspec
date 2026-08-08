"""Display names of the entities this integration creates itself.

Two kinds of names exist in this integration:

* **Catalogue names** - one per discovered process datum or SunSpec register.
  Those live next to their definition in `api_sensors.py`, `sunspec_models.py`
  and `combined_sensors.py`, because a name without its unit, device class and
  register offset says very little. Those modules are pure data tables.

* **Control and diagnostic entities** - the handful of entities the
  integration invents rather than discovers: the regulator, its status, the
  manual override. Their names used to sit as literals in the platform files,
  where they were easy to miss when renaming. They are collected here.

All names are English so the repository reads consistently and matches the
SunSpec and Kostal terminology used in the code. Home Assistant prefixes them
with the device name, so "AC output power" shows up as
"Steca Wechselrichter AC output power".
"""

from __future__ import annotations

# ── Sensors ──────────────────────────────────────────────────────────────────

#: Limit last written to the inverter, read back from the web API where
#: possible (register 40217 is write-only).
NAME_APPLIED_LIMIT = "Applied power limit"

#: Calculated feed-in target in watts (plant power x threshold).
NAME_TARGET_EXPORT = "Target feed-in limit"

#: What the controller decided in its last cycle, plus why.
NAME_REGULATION_STATUS = "Regulation status"

#: Diagnostics: every process datum the device reports, module-qualified.
NAME_AVAILABLE_IDS = "Available process data IDs"

# ── Number ───────────────────────────────────────────────────────────────────

#: The curtailment threshold itself, live-adjustable from the dashboard.
NAME_FEEDIN_THRESHOLD = "Feed-in limit threshold"

#: Manual override of the inverter limit, only while the switch is off.
NAME_MANUAL_LIMIT = "Manual power limit"

# ── Switch ───────────────────────────────────────────────────────────────────

#: Turns the dynamic feed-in regulation on and off.
NAME_REGULATION_SWITCH = "Dynamic feed-in regulation"

# ── Button ───────────────────────────────────────────────────────────────────

#: Re-runs discovery without removing and re-adding the config entry.
NAME_REDISCOVER = "Run discovery again"

# ── Composed names ───────────────────────────────────────────────────────────

#: Fallback when a SunSpec point has no name of its own.
FALLBACK_REGISTER = "Register {key}"

#: Per-tracker suffix for the repeating block of SunSpec model 160.
TRACKER_SUFFIX = "{name} tracker {index}"
