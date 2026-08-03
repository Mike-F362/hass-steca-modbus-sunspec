"""Modbus-TCP-Client, ausschließlich für Schreibzugriffe auf den Steca WR.

Lesen ist absichtlich nicht implementiert – die Register des Control-Modells
liefern keine verwertbaren Werte zurück (immer 0). Aktuelle Messwerte kommen
ausschließlich aus der pykoplenti Web-API (siehe coordinator.py).

Empirisch bestätigte Schreibsequenz (Wireshark-Trace, Solarwatt Energy Manager):
    Enable:   FC6 → 40217 = <Prozentwert 0–100>, FC6 → 40221 = 1
    Disable:  FC6 → 40217 = 100,                 FC6 → 40221 = 0
"""
from __future__ import annotations

import asyncio
import logging

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException

# Single source of truth für die Schreibregister (Wireshark-Trace bestätigt).
REG_WMAXLIMPCT = 40217      # uint16, Prozentwert 0-100 direkt (SF=0), write-only
REG_WMAXLIMPCT_ENA = 40221  # uint16, 1=Begrenzung aktiv, 0=inaktiv

_LOGGER = logging.getLogger(__name__)


class ModbusWriter:
    def __init__(self, host: str, port: int, unit_id: int) -> None:
        self._host = host
        self._port = port
        self._unit_id = unit_id
        self._client = AsyncModbusTcpClient(host, port=port)
        self._lock = asyncio.Lock()

    async def _write(self, address: int, value: int) -> None:
        async with self._lock:
            if not self._client.connected:
                await self._client.connect()
                if not self._client.connected:
                    raise ConnectionError(
                        f"Modbus-Verbindung zu {self._host}:{self._port} fehlgeschlagen"
                    )
            result = await self._client.write_register(
                address=address, value=value, device_id=self._unit_id
            )
        if result.isError():
            raise ModbusException(
                f"Schreibfehler Register {address}={value}: {result}"
            )

    async def set_limit(self, percent: int) -> None:
        """Setzt WMaxLimPct und aktiviert WMaxLimPct_Ena=1."""
        value = max(0, min(100, int(round(percent))))
        await self._write(REG_WMAXLIMPCT, value)
        _LOGGER.debug("WMaxLimPct=%s → Reg %s", value, REG_WMAXLIMPCT)
        await self._write(REG_WMAXLIMPCT_ENA, 1)
        _LOGGER.debug("WMaxLimPct_Ena=1 → Reg %s", REG_WMAXLIMPCT_ENA)

    async def disable(self) -> None:
        """Setzt WMaxLimPct=100 und deaktiviert WMaxLimPct_Ena=0."""
        await self._write(REG_WMAXLIMPCT, 100)
        _LOGGER.debug("Disable: WMaxLimPct=100 → Reg %s", REG_WMAXLIMPCT)
        await self._write(REG_WMAXLIMPCT_ENA, 0)
        _LOGGER.debug("Disable: WMaxLimPct_Ena=0 → Reg %s", REG_WMAXLIMPCT_ENA)

    async def async_close(self) -> None:
        async with self._lock:
            self._client.close()

    async def async_test(self) -> None:
        """Verbindungstest – schreibt nichts, prüft nur TCP-Erreichbarkeit."""
        async with self._lock:
            await self._client.connect()
            if not self._client.connected:
                raise ConnectionError(
                    f"Modbus nicht erreichbar: {self._host}:{self._port}"
                )
            self._client.close()
