"""DataUpdateCoordinator: liest via pykoplenti, schreibt via Modbus.

Zusätzlich: SunSpecCoordinator liest die per SunSpec-Registerscan gefundenen
Modelltabellen (103, 120, 160, 802, ...) direkt per Modbus TCP – als eigener,
unabhängiger Coordinator, damit ein Ausfall der einen Datenquelle die andere
nicht beeinträchtigt (siehe modbus_reader.py).
"""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import const
from .kostal_api import KostalApiReader
from .modbus_reader import SunSpecReader
from .modbus_writer import ModbusWriter

_LOGGER = logging.getLogger(__name__)


class StecaCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(
        self,
        hass: HomeAssistant,
        api: KostalApiReader,
        writer: ModbusWriter,
        scan_interval: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=const.DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.api = api
        self.writer = writer
        # Setpoint wird nur im Speicher gehalten (Register liefert immer 0)
        self.current_setpoint_pct: float = 100.0
        self.regulation_enabled: bool = True

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = await self.api.async_get_data()
            data["setpoint_pct"] = self.current_setpoint_pct
            data["regulation_enabled"] = self.regulation_enabled
            return data
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"Web-API Fehler: {err}") from err

    async def async_set_limit(self, percent: float) -> None:
        value = max(0, min(100, int(round(percent))))
        await self.writer.set_limit(value)
        self.current_setpoint_pct = float(value)
        _LOGGER.debug("Limit gesetzt: %s%%", value)

    async def async_disable_regulation(self) -> None:
        await self.writer.disable()
        self.current_setpoint_pct = 100.0
        self.regulation_enabled = False
        _LOGGER.info("Abregelung deaktiviert (100%%, Ena=0)")

    async def async_enable_regulation(self) -> None:
        self.regulation_enabled = True
        _LOGGER.info("Abregelung aktiviert")


class SunSpecCoordinator(DataUpdateCoordinator[dict[int, dict[str, Any]]]):
    """Liest zyklisch alle entdeckten SunSpec-Modelle per Modbus TCP.

    Ergebnis: {model_id: {feldname: wert, ...}}. Modell 160 (MPPT) enthält
    zusätzlich den Schlüssel "_modules" mit einer Liste dekodierter
    Wiederholblöcke (ein Eintrag je MPP-Tracker).
    """

    def __init__(
        self, hass: HomeAssistant, reader: SunSpecReader, scan_interval: int
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{const.DOMAIN}_sunspec",
            update_interval=timedelta(seconds=scan_interval),
        )
        self.reader = reader

    @property
    def common_info(self) -> dict[str, Any]:
        """Daten aus SunSpec-Modell 1 (Common), z. B. für die Geräteinfo."""
        if not self.data:
            return {}
        return self.data.get(1, {})

    @property
    def ac_power_w(self) -> float | None:
        """AC-Wirkleistung aus SunSpec-Modell 103 (Feld W), falls vorhanden.

        Dient als zweite, von der Web-API unabhängige Quelle für die
        Ausgangsleistung des Wechselrichters.
        """
        if not self.data:
            return None
        value = self.data.get(103, {}).get("W")
        return float(value) if value is not None else None

    async def _async_update_data(self) -> dict[int, dict[str, Any]]:
        try:
            return await self.reader.async_read_all()
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"SunSpec-Modbus-Fehler: {err}") from err
