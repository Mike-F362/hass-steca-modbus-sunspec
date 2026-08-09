"""Button: re-run discovery without removing and re-adding the integration.

Pressing it does the same as the `steca_modbus.rediscover` action: both
readers redo their discovery, the platforms rebuild their entity lists from
the fresh result, and entities that disappeared are removed from the entity
registry (see __init__._prune_stale_entities).
"""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import const, entity_plan
from .device import build_device_info
from .entity_names import NAME_REDISCOVER
from .sensor import unique_id_of


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the button platform for one config entry."""
    runtime = hass.data[const.DOMAIN][entry.entry_id]

    entities = [
        RediscoverButton(hass, runtime, entry, enabled)
        for planned, enabled in entity_plan.for_platform(
            runtime, entity_plan.PLATFORM_BUTTON
        )
        if planned.definition == "rediscover"
    ]
    runtime.report_unique_ids(
        entity_plan.PLATFORM_BUTTON, {unique_id_of(e) for e in entities}
    )
    async_add_entities(entities)


class RediscoverButton(ButtonEntity):
    """Re-runs source detection for this config entry."""

    _attr_has_entity_name = True
    _attr_name = NAME_REDISCOVER
    _attr_icon = "mdi:refresh"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self, hass: HomeAssistant, runtime, entry: ConfigEntry, enabled: bool = True
    ) -> None:
        self._hass = hass
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_rediscover"
        self._attr_entity_registry_enabled_default = enabled
        coordinator = getattr(runtime, "coordinator", None)
        info = (coordinator.api.device_info if coordinator is not None else None) or {}
        sunspec = getattr(runtime, "sunspec_coordinator", None)
        self._attr_device_info = build_device_info(
            entry,
            info.get("sw_version"),
            sunspec.common_info if sunspec is not None else {},
        )

    async def async_press(self) -> None:
        """Re-run discovery and reload the entry."""
        from . import async_rediscover_entry

        await async_rediscover_entry(self._hass, self._entry)
