"""One shared Modbus TCP connection for reading and writing.

Why this exists
---------------
Curtailment writes failed with

    Register 40217=97 -> ExceptionResponse(dev_id=71, function_code=134,
                                           exception_code=2)

while the very same write from a Home Assistant automation succeeded:

    action: modbus.write_register
    data: {hub: steca_1502, slave: 71, address: 40217, value: 97}

So the address is right, FC6 is right, unit id 71 is right. Comparing the
call against `homeassistant/components/modbus/modbus.py` shows it is
byte-for-byte the same request - `write_register(address, value=...,
device_id=...)` on an `AsyncModbusTcpClient` with the default SOCKET framer.

The difference was the *connection*: this integration used to open two
independent clients, one in `SunSpecReader` and one in `ModbusWriter`, so the
inverter saw two sessions from us plus the user's own YAML hub. Home
Assistant's own hub deliberately keeps a single client behind a single lock
and serialises every request through it. The SCB is evidently unhappy about
the extra sessions - the reads on the first connection kept working, the
writes on the second did not.

This class mirrors HA's ModbusHub: one client, one lock, every request
serialised. It also adopts HA's connection parameters (explicit timeout and
retries) instead of relying on pymodbus defaults.
"""

from __future__ import annotations

import asyncio
import logging

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException

_LOGGER = logging.getLogger(__name__)

# Same values Home Assistant's modbus hub uses.
DEFAULT_TIMEOUT = 5
DEFAULT_RETRIES = 3


class ModbusHub:
    """Serialises all Modbus traffic for one inverter over one connection."""

    def __init__(
        self,
        host: str,
        port: int,
        unit_id: int,
        timeout: float = DEFAULT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
    ) -> None:
        self.host = host
        self.port = port
        self.unit_id = unit_id
        self._client = AsyncModbusTcpClient(
            host, port=port, timeout=timeout, retries=retries
        )
        # A single lock for reads and writes alike. Without it a block read
        # and a setpoint write can interleave on the same socket.
        self._lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        """Whether the shared client currently holds a TCP connection."""
        return bool(getattr(self._client, "connected", False))

    async def _ensure_connected(self) -> None:
        if not self._client.connected:
            await self._client.connect()
            if not self._client.connected:
                raise ConnectionError(
                    f"Modbus connection to {self.host}:{self.port} failed"
                )

    async def async_connect(self) -> None:
        """Open the connection, raising ConnectionError if unreachable."""
        async with self._lock:
            await self._ensure_connected()

    async def read_holding_registers(self, address: int, count: int):
        """FC3. Returns the pymodbus result, or None on error."""
        async with self._lock:
            await self._ensure_connected()
            try:
                result = await self._client.read_holding_registers(
                    address, count=count, device_id=self.unit_id
                )
            except (TimeoutError, ModbusException, ConnectionError) as err:
                _LOGGER.debug("Read %s (count=%s) failed: %s", address, count, err)
                return None
        if result.isError() or not getattr(result, "registers", None):
            return None
        return result

    async def write_register(self, address: int, value: int):
        """FC6. Returns the pymodbus result (may be an error response)."""
        async with self._lock:
            await self._ensure_connected()
            return await self._client.write_register(
                address, value=value, device_id=self.unit_id
            )

    async def write_registers(self, address: int, values: list[int]):
        """FC16. Returns the pymodbus result (may be an error response)."""
        async with self._lock:
            await self._ensure_connected()
            return await self._client.write_registers(
                address, values=values, device_id=self.unit_id
            )

    async def async_test(self) -> None:
        """Check reachability without writing anything."""
        async with self._lock:
            await self._client.connect()
            if not self._client.connected:
                raise ConnectionError(f"Modbus not reachable: {self.host}:{self.port}")

    async def async_close(self) -> None:
        """Close the shared connection."""
        async with self._lock:
            self._client.close()
