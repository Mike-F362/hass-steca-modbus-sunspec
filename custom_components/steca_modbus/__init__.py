"""Steca/Kostal integration: web API (read) and Modbus TCP (read + write).

Both data sources are independently optional since v1.8.0:

* **Modbus/SunSpec** provides the fast register readings *and* is the only
  way to write the feed-in limit. Without it, no write entities are created
  at all - an entity that can never work is worse than a missing one.
* **Web API (pykoplenti)** provides the statistics and everything the
  register map does not expose. Without it, the integration still loads and
  serves whatever Modbus delivers.

If neither source works the config flow refuses the entry; a running entry
that loses both sources fails to set up and Home Assistant retries.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import entity_registry as er
import voluptuous as vol

from . import const, entity_scope
from .coordinator import StecaCoordinator, SunSpecCoordinator
from .feedin_controller import ControllerConfig, FeedInController
from .kostal_api import KostalApiReader
from .limit_control import LimitControl
from .modbus_hub import ModbusHub
from .modbus_reader import ByteOrderError, SunSpecReader
from .modbus_writer import ModbusWriter

_LOGGER = logging.getLogger(__name__)

ATTR_CONFIG_ENTRY_ID = "config_entry_id"

REDISCOVER_SCHEMA = vol.Schema({vol.Optional(ATTR_CONFIG_ENTRY_ID): str})


@dataclass
class StecaRuntimeData:
    """Everything a platform needs. Any source may be absent."""

    scope: str = const.DEFAULT_ENTITY_SCOPE
    # Web API read path - None when the entry has no web API configured.
    coordinator: StecaCoordinator | None = None
    # Modbus/SunSpec read path - None when Modbus is unavailable.
    sunspec_coordinator: SunSpecCoordinator | None = None
    # Modbus write path - only ever set together with sunspec_coordinator.
    control: LimitControl | None = None
    controller: FeedInController | None = None
    # Platforms actually forwarded for this entry.
    platforms: list[Platform] = field(default_factory=list)
    # unique_ids each platform created, used to prune stale registry entries.
    reported_unique_ids: dict[str, set[str]] = field(default_factory=dict)

    @property
    def has_modbus(self) -> bool:
        """Modbus TCP is reachable, so the write path exists."""
        return self.control is not None

    @property
    def has_sunspec(self) -> bool:
        """The SunSpec model chain could be read, so register sensors exist."""
        return self.sunspec_coordinator is not None

    @property
    def has_web_api(self) -> bool:
        """Whether the web API read path was set up successfully."""
        return self.coordinator is not None

    def report_unique_ids(self, platform: str, unique_ids: set[str]) -> None:
        """Record the unique_ids a platform has just created.

        The registry cleanup needs the full picture across all platforms, so
        each platform reports in and the last one triggers the pruning.
        """
        self.reported_unique_ids[platform] = set(unique_ids)


def platforms_for(has_modbus: bool) -> list[Platform]:
    """Platforms to forward. Write entities need Modbus."""
    platforms: list[Platform] = list(const.BASE_PLATFORMS)
    if has_modbus:
        platforms += list(const.WRITE_PLATFORMS)
    return platforms


# ── Source setup ────────────────────────────────────────────────────────────


async def _async_setup_modbus(
    hass: HomeAssistant, data: dict, scan_interval: int
) -> tuple[SunSpecCoordinator | None, LimitControl | None]:
    """Bring up the Modbus read and write paths.

    The two are deliberately probed separately. Writing the feed-in limit
    uses the empirically confirmed registers 40217/40221 and does not need
    the SunSpec model chain at all, so a device whose register chain cannot
    be walked can still be curtailed. Conversely a reachable port with no
    supported model yields no SunSpec sensors.
    """
    unit_id = data.get(const.CONF_UNIT_ID, const.DEFAULT_UNIT_ID)

    # One connection for reading and writing. Two separate clients made every
    # write fail with ILLEGAL DATA ADDRESS while reads kept working; Home
    # Assistant's own modbus hub uses a single locked client and succeeds on
    # the very same register. See modbus_hub.py.
    hub = ModbusHub(host=data[CONF_HOST], port=data[CONF_PORT], unit_id=unit_id)

    writer = ModbusWriter(
        host=data[CONF_HOST], port=data[CONF_PORT], unit_id=unit_id, hub=hub
    )
    try:
        await writer.async_test()
    except Exception as err:
        _LOGGER.warning(
            "Modbus TCP unreachable at %s:%s - no SunSpec sensors and no "
            "feed-in control for this entry: %s",
            data[CONF_HOST],
            data[CONF_PORT],
            err,
        )
        await hub.async_close()
        return None, None
    control = LimitControl(writer)

    reader = SunSpecReader(
        host=data[CONF_HOST],
        port=data[CONF_PORT],
        unit_id=unit_id,
        hub=hub,
        word_order=data.get(const.CONF_WORD_ORDER, const.DEFAULT_WORD_ORDER),
    )
    coordinator: SunSpecCoordinator | None = None
    try:
        found = await reader.async_discover()
        # Before anything else: the chain says where the control block is.
        # Model 123 is not among `found` - it is write-only - but it is in
        # the chain, and that is the address the writer needs.
        writer.apply_sunspec_layout(reader.chain)
        if found:
            _LOGGER.info(
                "SunSpec models found: %s (chain: %s, word order: %s from %s)",
                sorted(found),
                sorted(reader.chain),
                reader.word_order,
                reader.word_order_source,
            )
            coordinator = SunSpecCoordinator(
                hass, reader=reader, scan_interval=scan_interval
            )
            await coordinator.async_config_entry_first_refresh()
        else:
            _LOGGER.warning(
                "No supported SunSpec model found - register sensors are "
                "unavailable, feed-in control still works."
            )
    except ByteOrderError as err:
        # Not a warning among many: in CDAB mode nothing this integration
        # reads would be correct, and the fix is one setting on the device.
        _LOGGER.error("%s", err)
    except Exception as err:
        _LOGGER.warning(
            "SunSpec register scan failed - register sensors are unavailable. "
            "Feed-in control falls back to the built-in register addresses "
            "(%s/%s): %s",
            writer.limit_register,
            writer.enable_register,
            err,
        )
    if coordinator is None:
        await reader.async_close()
    return coordinator, control


async def _async_setup_web_api(
    hass: HomeAssistant,
    data: dict,
    scan_interval: int,
    entry: ConfigEntry | None = None,
) -> StecaCoordinator | None:
    """Bring up the web API read path. Returns None if it is off or fails."""
    password = data.get(const.CONF_PASSWORD)
    if not password:
        _LOGGER.debug("No web API password configured - web API sensors disabled")
        return None

    api = KostalApiReader(
        host=data[CONF_HOST],
        password=password,
        ac_power_id_override=data.get(const.CONF_AC_POWER_ID) or None,
        known_ids=list(data.get(const.CONF_KNOWN_IDS) or []),
    )
    coordinator = StecaCoordinator(hass, api=api, scan_interval=scan_interval)
    try:
        await api.async_connect()
        await coordinator.async_config_entry_first_refresh()
    except Exception as err:
        _LOGGER.warning(
            "Web API unavailable - statistics sensors are missing for this entry: %s",
            err,
        )
        await api.async_close()
        return None

    _persist_known_ids(hass, entry, api)
    return coordinator


def _persist_known_ids(
    hass: HomeAssistant, entry: ConfigEntry | None, api: KostalApiReader
) -> None:
    """Remember every process datum ever discovered, on the config entry.

    Without this, a datum the device only advertises occasionally would lose
    its entity on the next reload.
    """
    if entry is None:
        return
    known = sorted(api.known_ids)
    if known == list(entry.data.get(const.CONF_KNOWN_IDS) or []):
        return
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, const.CONF_KNOWN_IDS: known}
    )
    _LOGGER.debug("Remembered %d process data ids on the config entry", len(known))


def _resolve_peak_power(data: dict, coordinator: StecaCoordinator | None) -> float:
    """Return the configured plant power, or the device nameplate rating.

    An entry configured with 0 Wp would divide by zero in the controller.
    The rating reported by the device is the better answer than stalling.
    """
    peak_power = float(data.get(const.CONF_PEAK_POWER_WP) or 0)
    if peak_power > 0:
        return peak_power

    fallback = coordinator.api.nominal_power_w if coordinator is not None else None
    if fallback:
        _LOGGER.warning(
            "Configured plant power is %s - falling back to the nominal power "
            "reported by the inverter (%.0f W). Please set a permanent value "
            "in the integration options.",
            data.get(const.CONF_PEAK_POWER_WP),
            fallback,
        )
        return float(fallback)

    _LOGGER.error(
        "Plant power is 0 and could not be read from the device. Curtailment "
        "stays inactive until a value > 0 is set under Settings -> Configure."
    )
    return 0.0


# ── Entry lifecycle ─────────────────────────────────────────────────────────


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up one configured inverter: sources, coordinators and platforms."""
    data = {**entry.data, **entry.options}
    scope = entity_scope.normalize(data.get(const.CONF_ENTITY_SCOPE))

    modbus_interval = int(
        data.get(const.CONF_SCAN_INTERVAL, const.DEFAULT_SCAN_INTERVAL)
    )
    api_interval = int(
        data.get(const.CONF_API_SCAN_INTERVAL, const.DEFAULT_API_SCAN_INTERVAL)
    )

    sunspec_coordinator: SunSpecCoordinator | None = None
    control: LimitControl | None = None
    if data.get(const.CONF_USE_MODBUS, True):
        sunspec_coordinator, control = await _async_setup_modbus(
            hass, data, modbus_interval
        )

    coordinator: StecaCoordinator | None = None
    if data.get(const.CONF_USE_WEB_API, True):
        coordinator = await _async_setup_web_api(hass, data, api_interval, entry)

    if sunspec_coordinator is None and control is None and coordinator is None:
        raise ConfigEntryNotReady(
            "Neither Modbus nor the web API could be reached - "
            "the integration has no data source."
        )

    runtime = StecaRuntimeData(
        scope=scope,
        coordinator=coordinator,
        sunspec_coordinator=sunspec_coordinator,
        control=control,
    )

    # The feed-in controller only makes sense with a write path and a meter.
    if control is not None and data.get(const.CONF_GRID_SENSOR):
        runtime.controller = FeedInController(
            hass,
            control,
            ControllerConfig(
                grid_sensor_entity_id=data[const.CONF_GRID_SENSOR],
                invert_grid_sign=data.get(
                    const.CONF_INVERT_GRID_SIGN, const.DEFAULT_INVERT_GRID_SIGN
                ),
                peak_power_wp=_resolve_peak_power(data, coordinator),
                feedin_limit_percent=float(
                    data.get(
                        const.CONF_FEEDIN_LIMIT_PERCENT,
                        const.DEFAULT_FEEDIN_LIMIT_PERCENT,
                    )
                ),
                deadband_w=float(
                    data.get(const.CONF_DEADBAND_W, const.DEFAULT_DEADBAND_W)
                ),
                gain=float(data.get(const.CONF_GAIN, const.DEFAULT_GAIN)),
                min_setpoint_percent=int(
                    data.get(
                        const.CONF_MIN_SETPOINT_PERCENT,
                        const.DEFAULT_MIN_SETPOINT_PERCENT,
                    )
                ),
                control_interval=int(
                    data.get(
                        const.CONF_CONTROL_INTERVAL, const.DEFAULT_CONTROL_INTERVAL
                    )
                ),
            ),
        )
        await runtime.controller.async_start()

    runtime.platforms = platforms_for(runtime.has_modbus)
    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = runtime

    _async_register_services(hass)
    entry.async_on_unload(entry.add_update_listener(_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, runtime.platforms)

    _prune_stale_entities(hass, entry, runtime)

    if scope == const.SCOPE_VERBOSE:
        _log_verbose_warning(runtime)

    _LOGGER.info(
        "Setup finished: scope=%s, Modbus=%s, SunSpec=%s, web API=%s, "
        "%d entities created",
        scope,
        "yes" if runtime.has_modbus else "no",
        "yes" if runtime.has_sunspec else "no",
        "yes" if runtime.has_web_api else "no",
        sum(len(ids) for ids in runtime.reported_unique_ids.values()),
    )
    return True


async def _update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Tear the entry down and close both connections."""
    runtime: StecaRuntimeData | None = hass.data.get(const.DOMAIN, {}).get(
        entry.entry_id
    )
    platforms = runtime.platforms if runtime else const.PLATFORMS
    unload_ok = await hass.config_entries.async_unload_platforms(entry, platforms)
    if not unload_ok or runtime is None:
        return unload_ok

    hass.data[const.DOMAIN].pop(entry.entry_id, None)
    if runtime.controller is not None:
        await runtime.controller.async_stop()
    if runtime.coordinator is not None:
        await runtime.coordinator.api.async_close()
    if runtime.control is not None:
        await runtime.control.async_close()
    if runtime.sunspec_coordinator is not None:
        await runtime.sunspec_coordinator.reader.async_close()
    return unload_ok


# ── Entity registry cleanup ─────────────────────────────────────────────────


def _prune_stale_entities(
    hass: HomeAssistant, entry: ConfigEntry, runtime: StecaRuntimeData
) -> None:
    """Remove registry entries this setup no longer produces.

    Home Assistant keeps registry entries forever, so an entity that
    disappears (scope narrowed, source gone, tracker removed) would otherwise
    linger as unavailable. Only runs when every forwarded platform reported
    its unique_ids - a platform that failed to set up must not cause its
    entities to be deleted.
    """
    reported = runtime.reported_unique_ids
    if set(reported) != set(runtime.platforms):
        _LOGGER.debug(
            "Skipping entity registry cleanup: %s of %s platforms reported",
            sorted(reported),
            sorted(runtime.platforms),
        )
        return

    known: set[str] = set()
    for ids in reported.values():
        known |= ids

    registry = er.async_get(hass)
    stale = [
        item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
        if item.unique_id not in known
    ]
    for item in stale:
        _LOGGER.info(
            "Removing entity %s - no longer provided by this configuration",
            item.entity_id,
        )
        registry.async_remove(item.entity_id)


def _log_verbose_warning(runtime: StecaRuntimeData) -> None:
    """Warn on every load while the diagnostic scope is active."""
    from .scope_report import count_enabled

    counts = count_enabled(runtime)
    extra = counts.get(const.SCOPE_VERBOSE, 0) - counts.get(const.SCOPE_ALL, 0)
    _LOGGER.warning(
        "Entity scope 'verbose' is active: ALL registers and process data are "
        "created and enabled, including noise and debug values (SunSpec scale "
        "factors, padding, heartbeats, timestamps, battery model 802). For "
        "this device that is %d entities more than scope 'all' would enable "
        "(%d instead of %d). This mode is meant for diagnosis and reverse "
        "engineering - switch back to 'all' or 'default' for permanent "
        "operation to keep the recorder database and the entity list "
        "manageable.",
        extra,
        counts.get(const.SCOPE_VERBOSE, 0),
        counts.get(const.SCOPE_ALL, 0),
    )


# ── Services ────────────────────────────────────────────────────────────────


@callback
def _async_register_services(hass: HomeAssistant) -> None:
    """Register domain services once, not per config entry."""
    if hass.services.has_service(const.DOMAIN, const.SERVICE_REDISCOVER):
        return

    async def async_rediscover(call: ServiceCall) -> None:
        """Re-run discovery so the entity list follows the device again."""
        entry_id = call.data.get(ATTR_CONFIG_ENTRY_ID)
        entries = hass.data.get(const.DOMAIN, {})
        targets = [entry_id] if entry_id else list(entries)
        for target in targets:
            if target not in entries:
                _LOGGER.warning("rediscover: unknown config entry %s", target)
                continue
            _LOGGER.info("rediscover: re-running discovery for entry %s", target)
            await hass.config_entries.async_reload(target)

    hass.services.async_register(
        const.DOMAIN,
        const.SERVICE_REDISCOVER,
        async_rediscover,
        schema=REDISCOVER_SCHEMA,
    )


async def async_rediscover_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Re-run discovery for a single entry (used by the button entity).

    A reload is the honest way to do this: both readers run their discovery
    during setup, the platforms rebuild their entity lists from the fresh
    result, and `_prune_stale_entities` removes whatever vanished.
    """
    await hass.config_entries.async_reload(entry.entry_id)
