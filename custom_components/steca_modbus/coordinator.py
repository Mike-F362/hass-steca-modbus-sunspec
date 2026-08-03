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

_LOGGER = logging.getLogger(__name__)


class StecaCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Reads the Kostal web API. Read-only - see limit_control.LimitControl.

    Up to v1.7.0 this class also owned the Modbus writer and the regulation
    state. Since the two read sources became independently optional, an entry
    may exist without a web API at all, so the write path moved into its own
    object.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        api: KostalApiReader,
        scan_interval: int,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=const.DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.api = api

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.api.async_get_data()
        except Exception as err:  # noqa: BLE001
            raise UpdateFailed(f"Web-API Fehler: {err}") from err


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
