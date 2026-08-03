"""Steca/Kostal-Integration: pykoplenti (Lesen) + Modbus TCP (Schreiben)."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant

from . import const
from .coordinator import StecaCoordinator, SunSpecCoordinator
from .feedin_controller import ControllerConfig, FeedInController
from .kostal_api import KostalApiReader
from .modbus_reader import SunSpecReader
from .modbus_writer import ModbusWriter

_LOGGER = logging.getLogger(__name__)


@dataclass
class StecaRuntimeData:
    coordinator: StecaCoordinator
    controller: FeedInController
    sunspec_coordinator: SunSpecCoordinator | None = None


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    data = {**entry.data, **entry.options}

    api = KostalApiReader(
        host=data[CONF_HOST],
        password=data[const.CONF_PASSWORD],
        ac_power_id_override=data.get(const.CONF_AC_POWER_ID) or None,
    )
    writer = ModbusWriter(
        host=data[CONF_HOST],
        port=data[CONF_PORT],
        unit_id=data.get(const.CONF_UNIT_ID, const.DEFAULT_UNIT_ID),
    )

    # Zwei getrennte Intervalle: Modbus/SunSpec liest schnell (Standard 10 s),
    # die Web-API deutlich langsamer (Standard 30 s). Bestandskonfigurationen
    # ohne den neuen Schlüssel bekommen den Standardwert.
    modbus_interval = int(
        data.get(const.CONF_SCAN_INTERVAL, const.DEFAULT_SCAN_INTERVAL)
    )
    api_interval = int(
        data.get(const.CONF_API_SCAN_INTERVAL, const.DEFAULT_API_SCAN_INTERVAL)
    )

    coordinator = StecaCoordinator(
        hass,
        api=api,
        writer=writer,
        scan_interval=api_interval,
    )
    await coordinator.api.async_connect()
    await coordinator.async_config_entry_first_refresh()

    # SunSpec-Registerscan (Modelle 1/103/120/160/802) – zweite, von der
    # Web-API unabhängige Lesequelle. Bewusst nicht-fatal: schlägt der Scan
    # fehl, fehlen nur diese Zusatzsensoren; Web-API-Sensoren und die
    # Schreibfunktion (Abregelung) laufen unbeeinflusst weiter.
    sunspec_reader = SunSpecReader(
        host=data[CONF_HOST],
        port=data[CONF_PORT],
        unit_id=data.get(const.CONF_UNIT_ID, const.DEFAULT_UNIT_ID),
    )
    sunspec_coordinator: SunSpecCoordinator | None = None
    try:
        found = await sunspec_reader.async_discover()
        _LOGGER.info("SunSpec-Modelle gefunden: %s", sorted(found))
        sunspec_coordinator = SunSpecCoordinator(
            hass,
            reader=sunspec_reader,
            scan_interval=modbus_interval,
        )
        await sunspec_coordinator.async_config_entry_first_refresh()
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning(
            "SunSpec-Registerscan fehlgeschlagen – Zusatzsensoren (Modell "
            "103/120/160/802) sind nicht verfügbar: %s",
            err,
        )
        sunspec_coordinator = None
        await sunspec_reader.async_close()

    # Anlagenleistung bestimmen. Ist der konfigurierte Wert 0 oder fehlt er
    # (Altbestand vor der Validierung), wird die vom Gerät gemeldete
    # Nennwirkleistung verwendet – sonst wäre die Regelung wirkungslos
    # und würde eine Division durch Null auslösen.
    peak_power = float(data.get(const.CONF_PEAK_POWER_WP) or 0)
    if peak_power <= 0:
        fallback = coordinator.api.nominal_power_w
        if fallback:
            _LOGGER.warning(
                "Konfigurierte Anlagenleistung ist %s – verwende stattdessen die "
                "vom Wechselrichter gemeldete Nennwirkleistung %.0f W. "
                "Bitte den Wert in den Integrations-Optionen dauerhaft setzen.",
                data.get(const.CONF_PEAK_POWER_WP),
                fallback,
            )
            peak_power = fallback
        else:
            _LOGGER.error(
                "Anlagenleistung ist 0 und konnte auch nicht vom Gerät gelesen "
                "werden. Die Abregelung bleibt inaktiv, bis unter "
                "Einstellungen → Konfigurieren ein Wert > 0 gesetzt wird."
            )

    controller_config = ControllerConfig(
        grid_sensor_entity_id=data[const.CONF_GRID_SENSOR],
        invert_grid_sign=data.get(
            const.CONF_INVERT_GRID_SIGN, const.DEFAULT_INVERT_GRID_SIGN
        ),
        peak_power_wp=peak_power,
        feedin_limit_percent=float(
            data.get(const.CONF_FEEDIN_LIMIT_PERCENT, const.DEFAULT_FEEDIN_LIMIT_PERCENT)
        ),
        deadband_w=float(data.get(const.CONF_DEADBAND_W, const.DEFAULT_DEADBAND_W)),
        gain=float(data.get(const.CONF_GAIN, const.DEFAULT_GAIN)),
        min_setpoint_percent=int(
            data.get(const.CONF_MIN_SETPOINT_PERCENT, const.DEFAULT_MIN_SETPOINT_PERCENT)
        ),
        control_interval=int(
            data.get(const.CONF_CONTROL_INTERVAL, const.DEFAULT_CONTROL_INTERVAL)
        ),
    )
    controller = FeedInController(hass, coordinator, controller_config)
    await controller.async_start()

    hass.data.setdefault(const.DOMAIN, {})[entry.entry_id] = StecaRuntimeData(
        coordinator=coordinator,
        controller=controller,
        sunspec_coordinator=sunspec_coordinator,
    )

    entry.async_on_unload(entry.add_update_listener(_update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, const.PLATFORMS)
    return True


async def _update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    unload_ok = await hass.config_entries.async_unload_platforms(
        entry, const.PLATFORMS
    )
    if unload_ok:
        runtime: StecaRuntimeData = hass.data[const.DOMAIN].pop(entry.entry_id)
        await runtime.controller.async_stop()
        await runtime.coordinator.api.async_close()
        await runtime.coordinator.writer.async_close()
        if runtime.sunspec_coordinator is not None:
            await runtime.sunspec_coordinator.reader.async_close()
    return unload_ok
