"""Switch: Dynamische Einspeiseregelung ein/aus."""
from __future__ import annotations

import logging

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import StecaRuntimeData, const
from .device import build_device_info

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    runtime: StecaRuntimeData = hass.data[const.DOMAIN][entry.entry_id]
    async_add_entities([RegulationSwitch(runtime, entry)])


class RegulationSwitch(SwitchEntity, RestoreEntity):
    """Schaltet die automatische Regelung.

    AUS: schreibt 40217=100, 40221=0  → WR läuft ungedrosselt
    EIN: Regelung übernimmt beim nächsten Sensor-Update

    Wichtig: Schreibfehler dürfen die Entity NIE zu Fall bringen. Wirft
    `async_added_to_hass()` eine Exception, verwirft Home Assistant die
    Entity komplett – der Schalter verschwindet dann aus der Oberfläche
    und die Regelung lässt sich nicht mehr bedienen. Der interne Zustand
    wird deshalb immer gesetzt, der Modbus-Write nur "best effort"
    versucht und bei Fehlern lediglich protokolliert.
    """

    _attr_has_entity_name = True
    _attr_name = "Dynamische Einspeiseregelung"
    _attr_icon = "mdi:solar-power"

    def __init__(self, runtime: StecaRuntimeData, entry: ConfigEntry) -> None:
        self._coordinator = runtime.coordinator
        self._attr_unique_id = f"{entry.entry_id}_regulation_switch"
        self._attr_is_on = True
        self._attr_device_info = build_device_info(
            entry, (runtime.coordinator.api.device_info or {}).get("sw_version")
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        last = await self.async_get_last_state()
        if last is None:
            return

        self._attr_is_on = last.state == "on"

        if self._attr_is_on:
            # Reiner Flag-Wechsel, keine Hardware-Kommunikation
            await self._coordinator.async_enable_regulation()
            return

        # Zustand AUS wiederherstellen: interner Schalter zuerst, damit die
        # Regelung auch dann pausiert, wenn der Wechselrichter gerade nicht
        # erreichbar ist.
        self._coordinator.regulation_enabled = False
        try:
            await self._coordinator.async_disable_regulation()
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning(
                "Zustand 'Regelung aus' konnte beim Start nicht an den "
                "Wechselrichter übertragen werden (%s). Die Regelung bleibt "
                "in Home Assistant deaktiviert; das Limit am Gerät wird beim "
                "nächsten Einschalten neu gesetzt.",
                err,
            )

    async def async_turn_on(self, **kwargs) -> None:
        await self._coordinator.async_enable_regulation()
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs) -> None:
        # Interner Zustand zuerst – auch bei Schreibfehler bleibt die
        # Regelung dann zuverlässig aus.
        self._coordinator.regulation_enabled = False
        self._attr_is_on = False
        self.async_write_ha_state()
        try:
            await self._coordinator.async_disable_regulation()
        except Exception as err:  # noqa: BLE001
            _LOGGER.error(
                "Abregelung konnte am Wechselrichter nicht zurückgesetzt "
                "werden (%s). Achtung: ein zuvor gesetztes Limit kann am "
                "Gerät aktiv bleiben.",
                err,
            )
