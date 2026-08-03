"""Number-Entities: Einspeiseschwelle (live) + manuelles WR-Limit."""
from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import StecaRuntimeData, const
from .device import build_device_info


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    runtime: StecaRuntimeData = hass.data[const.DOMAIN][entry.entry_id]
    async_add_entities([
        FeedinLimitNumber(runtime, entry),
        ManualSetpointNumber(runtime, entry),
    ])


class FeedinLimitNumber(NumberEntity, RestoreEntity):
    """Einspeiseschwelle in %, live änderbar ohne Integration-Reload."""
    _attr_has_entity_name = True
    _attr_name = "Einspeisegrenze (Schwelle)"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "%"
    _attr_mode = NumberMode.BOX
    _attr_icon = "mdi:transmission-tower-export"

    def __init__(self, runtime: StecaRuntimeData, entry: ConfigEntry) -> None:
        self._controller = runtime.controller
        self._attr_unique_id = f"{entry.entry_id}_feedin_limit"
        self._value: float = runtime.controller.config.feedin_limit_percent
        self._attr_device_info = build_device_info(
            entry, (runtime.coordinator.api.device_info or {}).get("sw_version")
        )

    async def async_added_to_hass(self) -> None:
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
        return self._value

    async def async_set_native_value(self, value: float) -> None:
        self._value = value
        await self._controller.async_set_feedin_limit_percent(value)
        self.async_write_ha_state()


class ManualSetpointNumber(CoordinatorEntity, NumberEntity):
    """Manuelles Override des WR-Limits (nur wenn Regelung deaktiviert)."""
    _attr_has_entity_name = True
    _attr_name = "WR-Limit (manuell)"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "%"
    _attr_mode = NumberMode.SLIDER

    def __init__(self, runtime: StecaRuntimeData, entry: ConfigEntry) -> None:
        super().__init__(runtime.coordinator)
        self._attr_unique_id = f"{entry.entry_id}_manual_setpoint"
        self._attr_device_info = build_device_info(
            entry, (runtime.coordinator.api.device_info or {}).get("sw_version")
        )

    @property
    def native_value(self) -> float:
        return self.coordinator.current_setpoint_pct

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_limit(value)
        self.async_write_ha_state()
