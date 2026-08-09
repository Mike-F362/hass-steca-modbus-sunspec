"""Number entities: feed-in threshold (live) and manual inverter limit.

Only created when Modbus is available - without a write path both would be
permanently useless. See entity_plan.py for the availability rules.
"""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import const, entity_plan
from .device import build_device_info
from .entity_names import NAME_FEEDIN_THRESHOLD, NAME_MANUAL_LIMIT
from .sensor import unique_id_of


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the number platform for one config entry."""
    runtime = hass.data[const.DOMAIN][entry.entry_id]

    factories = {
        "feedin_limit": FeedinLimitNumber,
        "manual_setpoint": ManualSetpointNumber,
    }
    entities = []
    for planned, enabled in entity_plan.for_platform(
        runtime, entity_plan.PLATFORM_NUMBER
    ):
        factory = factories.get(planned.definition)
        if factory is not None:
            entities.append(factory(runtime, entry, enabled))

    runtime.report_unique_ids(
        entity_plan.PLATFORM_NUMBER, {unique_id_of(e) for e in entities}
    )
    async_add_entities(entities)


def _device_info(runtime, entry: ConfigEntry):
    coordinator = getattr(runtime, "coordinator", None)
    info = (coordinator.api.device_info if coordinator is not None else None) or {}
    sunspec = getattr(runtime, "sunspec_coordinator", None)
    common = sunspec.common_info if sunspec is not None else {}
    return build_device_info(entry, info.get("sw_version"), common)


class FeedinLimitNumber(NumberEntity, RestoreEntity):
    """Feed-in threshold in %, changeable live without reloading."""

    _attr_has_entity_name = True
    _attr_name = NAME_FEEDIN_THRESHOLD
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "%"
    _attr_mode = NumberMode.BOX
    _attr_icon = "mdi:transmission-tower-export"

    def __init__(self, runtime, entry: ConfigEntry, enabled: bool = True) -> None:
        self._controller = runtime.controller
        self._attr_unique_id = f"{entry.entry_id}_feedin_limit"
        self._attr_entity_registry_enabled_default = enabled
        self._value: float = runtime.controller.config.feedin_limit_percent
        self._attr_device_info = _device_info(runtime, entry)

    async def async_added_to_hass(self) -> None:
        """Restore the threshold the user last set."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last and last.state not in ("unknown", "unavailable"):
            try:
                restored = float(last.state)
                self._value = restored
                self._controller.config.feedin_limit_percent = restored
            except ValueError:
                pass

    @property
    def native_value(self) -> float:
        """Return the configured feed-in threshold in percent."""
        return self._value

    async def async_set_native_value(self, value: float) -> None:
        """Store the new threshold and re-run the control loop at once."""
        self._value = value
        await self._controller.async_set_feedin_limit_percent(value)
        self.async_write_ha_state()


class ManualSetpointNumber(NumberEntity):
    """Manual override of the inverter limit (only while regulation is off)."""

    _attr_has_entity_name = True
    _attr_name = NAME_MANUAL_LIMIT
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "%"
    _attr_mode = NumberMode.SLIDER

    def __init__(self, runtime, entry: ConfigEntry, enabled: bool = True) -> None:
        self._control = runtime.control
        self._attr_unique_id = f"{entry.entry_id}_manual_setpoint"
        self._attr_entity_registry_enabled_default = enabled
        self._attr_device_info = _device_info(runtime, entry)

    async def async_added_to_hass(self) -> None:
        """Follow the LimitControl, which is not a coordinator itself."""
        await super().async_added_to_hass()
        # LimitControl is not a DataUpdateCoordinator, but offers the same
        # listener contract, so the entity follows every write.
        add_listener = getattr(self._control, "async_add_listener", None)
        if add_listener is not None:
            self.async_on_remove(add_listener(self.async_write_ha_state))

    @property
    def native_value(self) -> float:
        """Return the setpoint last written to the inverter."""
        return self._control.current_setpoint_pct

    async def async_set_native_value(self, value: float) -> None:
        """Write a manual setpoint, bypassing the control loop."""
        await self._control.async_set_limit(value)
        self.async_write_ha_state()
