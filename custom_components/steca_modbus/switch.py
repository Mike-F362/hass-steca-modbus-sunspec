"""Switch: dynamic feed-in regulation on/off.

Only created when Modbus is available - see entity_plan.py.
"""

from __future__ import annotations

import logging

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import const, entity_plan
from .device import build_device_info
from .entity_names import NAME_REGULATION_SWITCH
from .sensor import unique_id_of

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the switch platform for one config entry."""
    runtime = hass.data[const.DOMAIN][entry.entry_id]

    entities = [
        RegulationSwitch(runtime, entry, enabled)
        for planned, enabled in entity_plan.for_platform(
            runtime, entity_plan.PLATFORM_SWITCH
        )
        if planned.definition == "regulation_switch"
    ]
    runtime.report_unique_ids(
        entity_plan.PLATFORM_SWITCH, {unique_id_of(e) for e in entities}
    )
    async_add_entities(entities)


class RegulationSwitch(SwitchEntity, RestoreEntity):
    """Toggles automatic regulation.

    OFF: writes 40217=100, 40221=0  -> inverter runs uncurtailed
    ON:  the controller takes over on the next sensor update

    A write error must never take the entity down: if
    `async_added_to_hass()` raises, Home Assistant discards the entity, the
    switch vanishes from the UI and regulation can no longer be operated. So
    the internal state is always set, the Modbus write is best effort and
    failures are only logged.
    """

    _attr_has_entity_name = True
    _attr_name = NAME_REGULATION_SWITCH
    _attr_icon = "mdi:solar-power"

    def __init__(self, runtime, entry: ConfigEntry, enabled: bool = True) -> None:
        self._control = runtime.control
        self._attr_unique_id = f"{entry.entry_id}_regulation_switch"
        self._attr_entity_registry_enabled_default = enabled
        self._attr_is_on = True
        coordinator = getattr(runtime, "coordinator", None)
        info = (coordinator.api.device_info if coordinator is not None else None) or {}
        sunspec = getattr(runtime, "sunspec_coordinator", None)
        self._attr_device_info = build_device_info(
            entry,
            info.get("sw_version"),
            sunspec.common_info if sunspec is not None else {},
        )

    async def async_added_to_hass(self) -> None:
        """Restore the last state; a failed write must not drop the entity."""
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None:
            return

        self._attr_is_on = last.state == "on"

        if self._attr_is_on:
            # Pure flag change, no hardware communication.
            await self._control.async_enable_regulation()
            return

        # Restore the OFF state: internal switch first, so regulation stays
        # paused even if the inverter is currently unreachable.
        self._control.regulation_enabled = False
        try:
            await self._control.async_disable_regulation()
        except Exception as err:
            _LOGGER.warning(
                "Could not push the 'regulation off' state to the inverter at "
                "startup (%s). Regulation stays disabled in Home Assistant; "
                "the device limit is rewritten the next time it is enabled.",
                err,
            )

    async def async_turn_on(self, **_kwargs) -> None:
        """Enable curtailment; the controller writes the value itself."""
        await self._control.async_enable_regulation()
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **_kwargs) -> None:
        """Disable curtailment and hand control back to the inverter."""
        # Internal state first - regulation then reliably stays off even if
        # the write fails.
        self._control.regulation_enabled = False
        self._attr_is_on = False
        self.async_write_ha_state()
        try:
            await self._control.async_disable_regulation()
        except Exception as err:
            _LOGGER.error(
                "Could not reset curtailment on the inverter (%s). Careful: a "
                "previously written limit may still be active on the device.",
                err,
            )
