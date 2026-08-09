"""pykoplenti wrapper for the Steca/Kostal web API.

IMPORTANT - module structure of the process data
========================================
Die Kostal/Steca-Web-API gruppiert Prozessdaten in *Module*. Die AC-Ausgangs-
leistung liegt NICHT im Modul `devices:local`, sondern in `devices:local:ac`.

Evidenced by the diagnostics of the official Kostal Plenticore
integration set up in parallel on the same device
(Diagnosedaten/config_entry-kostal_plenticore-*.json, Feld
`data.client.available_process_data`):

    devices:local     -> Bat2Grid_P, Dc_P, DigitalIn, EM_State, Grid2Bat_P,
                         Grid_L1_I, Grid_L1_P, ..., Grid_P, Grid_Q, Grid_S,
                         HomeBat_P, HomeGrid_P, HomeOwn_P, HomePv_P, Home_P,
                         Inverter:State, Iso_R, LimitEvuAbs, LimitEvuRel,
                         PV2Bat_P, WorkTime
    devices:local:ac  -> CosPhi, Frequency, InvIn_P, InvOut_P, L1_I, L1_P,
                         L1_U, L2_I, L2_P, L2_U, L3_I, L3_P, L3_U, P, Q,
                         ResidualCDc_I, S
    devices:local:pv1 -> I, P, U
    devices:local:pv2 -> I, P, U
    scb:event         -> ErrMc, ErrSFH, Event:ActiveErrorCnt, ...

Earlier versions searched only `devices:local` for `InvOut_P` /
`Inverter:P_AC`. Neither exists there, so detection always failed,
`ac_power` stayed `None` and the sensor
`sensor.*_ac_output_power` was permanently "unknown".

Candidates, discovery and the cyclic fetch are therefore consistently
*module-qualified*. Qualified ids are written as "module/id"
(e.g. "devices:local:ac/P"). The separator is deliberately "/" and not
":", because module names and ids both contain colons themselves
(`devices:local:ac` and `Inverter:State` respectively).
"""

from __future__ import annotations

import contextlib
import logging
from typing import Any

import aiohttp
from pykoplenti import ApiClient

from .api_sensors import ApiSensorDef, matching_definitions

_LOGGER = logging.getLogger(__name__)

MODULE_LOCAL = "devices:local"
MODULE_AC = "devices:local:ac"
MODULE_EVENT = "scb:event"

# Separator for module-qualified ids ("devices:local:ac/P")
QUALIFIER_SEP = "/"

# Process data always fetched from devices:local
IDS_LOCAL = ["LimitEvuAbs", "LimitEvuRel", "Grid_P", "Dc_P"]
IDS_EVENT = ["ErrMc"]

# Candidates for AC active power as (module, id), in priority order.
#
# `devices:local:ac/P` first, because the official Home Assistant
# integration "kostal_plenticore" uses exactly that pair as "AC Power -
# output power of the inverter". `InvOut_P` in the same module is the
# alternative on firmwares without `P`. The `devices:local` entries are
# legacy fallbacks for deviating firmwares.
AC_POWER_CANDIDATES: list[tuple[str, str]] = [
    (MODULE_AC, "P"),
    (MODULE_AC, "InvOut_P"),
    (MODULE_LOCAL, "Inverter:P_AC"),
    (MODULE_LOCAL, "InvOut_P"),
    (MODULE_LOCAL, "AC_P"),
    (MODULE_LOCAL, "P_AC"),
]

# Backwards-compatible alias: the bare id names of the candidates.
IDS_AC_POWER_CANDIDATES = [data_id for _mod, data_id in AC_POWER_CANDIDATES]

# Candidates for the inverter's nominal power (a setting, not process data)
NOMINAL_POWER_CANDIDATES = [
    "Properties:InverterNominalPower",
    "Properties:PowerMax",
    "Inverter:NominalPower",
]


def qualify(module_id: str, data_id: str) -> str:
    """Build a module-qualified id.

    ("devices:local:ac", "P") -> "devices:local:ac/P"
    """
    return f"{module_id}{QUALIFIER_SEP}{data_id}"


def split_qualified(value: str) -> tuple[str | None, str]:
    """Zerlegt "modul/id" in (modul, id). Ohne Trennzeichen: (None, id)."""
    if QUALIFIER_SEP in value:
        module_id, _, data_id = value.rpartition(QUALIFIER_SEP)
        return module_id or None, data_id
    return None, value


def _by_module(qualified: set[str]) -> dict[str, list[str]]:
    """Turn a set of "module/id" strings back into {module: [ids]}."""
    out: dict[str, list[str]] = {}
    for entry in qualified:
        module_id, data_id = split_qualified(entry)
        if module_id:
            out.setdefault(module_id, []).append(data_id)
    return {k: sorted(v) for k, v in out.items()}


def _als_zahl(pd: Any) -> float | None:
    """Wandelt ein Prozessdatum in eine Zahl (oder None).

    Nicht alle Prozessdaten sind numerisch (z. B. `Update:Version`); solche
    values are passed through unchanged as text.
    """
    if pd is None:
        return None
    raw = getattr(pd, "value", pd)
    if raw is None:
        return None
    try:
        return round(float(raw), 2)
    except (TypeError, ValueError):
        return raw


class KostalApiReader:
    """Reads process data from the Kostal web API via pykoplenti."""

    def __init__(
        self,
        host: str,
        password: str,
        ac_power_id_override: str | None = None,
        known_ids: list[str] | None = None,
    ) -> None:
        self._host = host
        self._password = password
        self._session: aiohttp.ClientSession | None = None
        self._client: ApiClient | None = None
        # Erkanntes Modul + ID der AC-Wirkleistung
        self._ac_power_module: str | None = None
        self._ac_power_id: str | None = None
        self._ac_power_id_override = (ac_power_id_override or "").strip() or None
        self.device_info: dict[str, str] = {}
        self.nominal_power_w: float | None = None
        # All available process data, module-qualified ("module/id").
        # Exposed for the diagnostic sensor and the options flow.
        self.available_ids: list[str] = []
        # Raw form: {module: [ids]}
        self.available_by_module: dict[str, list[str]] = {}
        # Sensor definitions this device can actually serve; sensor.py uses
        # them to create only matching entities.
        self.sensor_defs: list[ApiSensorDef] = []
        # Qualified ids seen in EARLIER discovery runs, restored from the
        # config entry. The device does not always advertise every process
        # datum: scb:event/ErrMc for instance only shows up once an error has
        # occurred. Filtering purely on the current run would drop the entity
        # and _prune_stale_entities would then delete it from the registry -
        # so a value that appears occasionally could never keep an entity.
        # Discovery results are therefore cumulative.
        self.known_ids: set[str] = set(known_ids or [])

    # ── Verbindung ────────────────────────────────────────────────────────

    async def _ensure_client(self) -> ApiClient:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        if self._client is None:
            self._client = ApiClient(self._session, self._host)
        try:
            await self._client.get_me()
        except Exception:
            await self._client.login(self._password)
        return self._client

    async def async_connect(self) -> None:
        """Log in, read device info, available ids and the nominal power."""
        client = await self._ensure_client()

        try:
            version = await client.get_version()
            self.device_info = {
                "hostname": getattr(version, "hostname", self._host),
                "sw_version": getattr(version, "sw_version", ""),
                "api_version": getattr(version, "api_version", ""),
            }
        except Exception as err:
            _LOGGER.warning("Device info not readable: %s", err)

        await self._discover_ac_power_id(client)
        await self._discover_nominal_power(client)

    # ── Discovery ─────────────────────────────────────────────────────────

    @property
    def ac_power_source(self) -> str | None:
        """Erkannte Quelle der AC-Leistung als "modul/id" (oder None)."""
        if self._ac_power_module and self._ac_power_id:
            return qualify(self._ac_power_module, self._ac_power_id)
        return None

    async def _discover_ac_power_id(self, client: ApiClient) -> None:
        """Ermittelt Modul + ID, unter denen die AC-Wirkleistung geliefert wird."""
        try:
            # get_process_data() takes NO module argument - it returns a
            # Mapping[module_id, Iterable[process_data_id]] across ALL modules.
            all_data = await client.get_process_data()
        except Exception as err:
            _LOGGER.warning("ID-Discovery fehlgeschlagen: %s", err)
            return

        by_module = {
            str(module_id): sorted(str(i) for i in ids)
            for module_id, ids in dict(all_data).items()
        }
        self.available_by_module = by_module
        self.available_ids = sorted(
            qualify(module_id, data_id)
            for module_id, ids in by_module.items()
            for data_id in ids
        )

        # Union of what the device reports now and what it reported before.
        self.known_ids |= set(self.available_ids)
        remembered = _by_module(self.known_ids)
        self.sensor_defs = matching_definitions(remembered)

        only_remembered = sorted(self.known_ids - set(self.available_ids))
        if only_remembered:
            _LOGGER.debug(
                "Process data not advertised in this run but kept from an "
                "earlier one: %s",
                ", ".join(only_remembered),
            )

        _LOGGER.info(
            "Available process data modules: %s - yielding %d known sensors",
            ", ".join(f"{m} ({len(i)})" for m, i in sorted(by_module.items())),
            len(self.sensor_defs),
        )
        _LOGGER.debug(
            "All available process data ids: %s", ", ".join(self.available_ids)
        )
        unbekannt = sorted(
            set(self.available_ids)
            - {qualify(d.module_id, d.data_id) for d in self.sensor_defs}
        )
        if unbekannt:
            _LOGGER.debug(
                "Prozessdaten ohne Sensordefinition (werden nicht angelegt): %s",
                ", ".join(unbekannt),
            )

        # 1. A manually configured id wins
        if self._ac_power_id_override:
            # Invalid override -> deliberately do NOT fall back to auto
            # detection, or the misconfiguration would go unnoticed.
            self._apply_override(by_module)
            return

        # 2. Try the known (module, id) candidates
        for module_id, data_id in AC_POWER_CANDIDATES:
            if data_id in by_module.get(module_id, []):
                self._ac_power_module = module_id
                self._ac_power_id = data_id
                _LOGGER.info("AC power id found: %s", qualify(module_id, data_id))
                return

        # 3. Heuristic across all modules: anything that looks like AC power
        heuristic = [
            qualify(module_id, data_id)
            for module_id, ids in sorted(by_module.items())
            for data_id in ids
            if ("_P" in data_id or data_id.endswith("P"))
            and "Dc" not in data_id
            and "DC" not in data_id
        ]
        _LOGGER.warning(
            "No AC power id found among %s. Candidates by naming pattern: "
            "%s. Pick the right one under Settings > Devices & Services > "
            "Configure, field 'AC power id'.",
            [qualify(m, d) for m, d in AC_POWER_CANDIDATES],
            ", ".join(heuristic) or "keine",
        )

    def _apply_override(self, by_module: dict[str, list[str]]) -> bool:
        """Apply a manually configured AC id. True on success."""
        override = self._ac_power_id_override
        if not override:
            return False

        module_id, data_id = split_qualified(override)

        # a) Fully qualified ("devices:local:ac/P")
        if module_id is not None:
            if data_id in by_module.get(module_id, []):
                self._ac_power_module = module_id
                self._ac_power_id = data_id
                _LOGGER.info("AC power id (configured manually): %s", override)
                return True
            _LOGGER.warning(
                "Configured AC power id '%s' does not exist. Available: %s",
                override,
                ", ".join(self.available_ids),
            )
            return False

        # b) Bare id -> candidate modules first, then all remaining ones
        preferred: list[str] = []
        for mod, _data_id in AC_POWER_CANDIDATES:
            if mod not in preferred:
                preferred.append(mod)
        search_order = preferred + [m for m in sorted(by_module) if m not in preferred]

        for candidate_module in search_order:
            if data_id in by_module.get(candidate_module, []):
                self._ac_power_module = candidate_module
                self._ac_power_id = data_id
                _LOGGER.info(
                    "AC power id (configured manually, module filled in): %s",
                    qualify(candidate_module, data_id),
                )
                return True

        _LOGGER.warning(
            "Configured AC power id '%s' does not exist in any module. Available: %s",
            override,
            ", ".join(self.available_ids),
        )
        return False

    async def _discover_nominal_power(self, client: ApiClient) -> None:
        """Read the inverter's nominal power (e.g. 7000 W) from the settings."""
        for candidate in NOMINAL_POWER_CANDIDATES:
            try:
                result = await client.get_setting_values(MODULE_LOCAL, [candidate])
            except Exception:
                continue
            raw = result.get(MODULE_LOCAL, {}).get(candidate)
            if raw is None:
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            if value > 0:
                self.nominal_power_w = value
                _LOGGER.info(
                    "Nominal active power read from the device: %.0f W (%s)",
                    value,
                    candidate,
                )
                return

        _LOGGER.debug(
            "Nominal power could not be determined automatically - "
            "set it manually in the integration options."
        )

    # ── Datenabruf ────────────────────────────────────────────────────────

    def _requested_by_module(self) -> dict[str, list[str]]:
        """Build {module: [ids]} for the cyclic fetch.

        Everything with a sensor definition that the device also reports is
        fetched, plus the base values the regulation needs even when the
        corresponding sensor is disabled.
        """
        requested: dict[str, list[str]] = {}

        def add(module_id: str, data_id: str) -> None:
            ids = requested.setdefault(module_id, [])
            if data_id not in ids:
                ids.append(data_id)

        # Base values for the regulation - always, regardless of the catalogue
        for data_id in IDS_LOCAL:
            add(MODULE_LOCAL, data_id)
        for data_id in IDS_EVENT:
            add(MODULE_EVENT, data_id)

        # Detected AC power source
        if self._ac_power_module and self._ac_power_id:
            add(self._ac_power_module, self._ac_power_id)

        # Everything that has a sensor
        for definition in self.sensor_defs:
            add(definition.module_id, definition.data_id)

        return requested

    async def async_get_data(self) -> dict[str, Any]:
        """Fetch one round of process data, module-qualified."""
        client = await self._ensure_client()
        requested = self._requested_by_module()

        async def fetch_all() -> dict[str, dict[str, Any]]:
            results: dict[str, dict[str, Any]] = {}
            for module_id, ids in requested.items():
                res = await client.get_process_data_values(module_id, ids)
                results[module_id] = dict(res.get(module_id, {}))
            return results

        try:
            results = await fetch_all()
        except Exception:
            # Session may have expired -> log in once more and retry
            await client.login(self._password)
            results = await fetch_all()

        data: dict[str, Any] = {}

        # 1. Store every value read under its module-qualified key.
        #    That is the key the sensors use.
        for module_id, werte in results.items():
            for data_id, pd in werte.items():
                data[qualify(module_id, data_id)] = _als_zahl(pd)

        # 2. Base values also under the bare id, for backwards
        #    compatibility: the controller and older sensors use those.
        local_data = results.get(MODULE_LOCAL, {})
        for key in IDS_LOCAL:
            data[key] = _als_zahl(local_data.get(key))

        # 3. AC active power under a uniform key, whatever module it came from
        ac_value: Any = None
        if self._ac_power_module and self._ac_power_id:
            ac_value = _als_zahl(
                results.get(self._ac_power_module, {}).get(self._ac_power_id)
            )
        data["ac_power"] = ac_value

        # 4. Error code as an integer
        pd_err = results.get(MODULE_EVENT, {}).get("ErrMc")
        data["ErrMc"] = int(pd_err.value) if pd_err is not None else None

        return data

    async def async_test(self) -> dict[str, Any]:
        """Test the connection for the config flow.

        Returns the detected nominal power among other things, so the flow
        can offer it as the default plant power.
        """
        await self.async_connect()
        return {
            "device_info": self.device_info,
            "nominal_power_w": self.nominal_power_w,
            "ac_power_id": self.ac_power_source,
            "available_ids": self.available_ids,
        }

    async def async_close(self) -> None:
        """Close the HTTP session, ignoring errors on the way out."""
        if self._client is not None:
            with contextlib.suppress(Exception):
                await self._client.logout()
        if self._session is not None and not self._session.closed:
            await self._session.close()
