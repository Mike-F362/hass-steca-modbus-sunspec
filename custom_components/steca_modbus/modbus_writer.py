"""Modbus TCP write path for curtailment (SunSpec model 123).

Why this is more than one `write_register` call
-----------------------------------------------
The plain FC6 write that earlier versions used is rejected by this device:

    Register 40217=97 -> ExceptionResponse(dev_id=71, function_code=134,
                                           exception_code=2)

function_code 134 = 0x86 = error response to FC6 (Write Single Register),
exception_code 2 = ILLEGAL DATA ADDRESS. The register scan additionally
showed that exactly the three setpoint registers of model 123 answer reads
with exception 4 (SERVER DEVICE FAILURE) while every neighbouring register
reads fine. An address that is known but rejects FC6 typically wants FC16
instead, or wants the whole control group written atomically.

Rather than hard-coding one guess, the writer tries the plausible strategies
once, remembers the first that the device accepts, and reuses it. If none
works the write path reports itself as unsupported so the caller can shut
curtailment down cleanly instead of retrying forever - see
`WriteNotSupported`.

`test_scripts/probe_write.py` performs the same probing standalone against a
live inverter and prints which strategy was accepted.

Register layout (SunSpec model 123, offsets within its data block):
    +3  WMaxLimPct          setpoint in percent
    +4  WMaxLimPct_WinTms   window
    +5  WMaxLimPct_RvrtTms  revert timeout
    +6  WMaxLimPct_RmpTms   ramp time
    +7  WMaxLim_Ena         1 = limitation active, 0 = inactive

The absolute addresses are discovered at runtime; the constants below are
the fallback for the layout seen on this device (model 123 data starting at
40214) and keep the previous behaviour working if discovery is unavailable.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException

# Fallback addresses for the layout observed on this device.
REG_WMAXLIMPCT = 40217      # uint16, percent 0-100 (SF=0)
REG_WMAXLIMPCT_ENA = 40221  # uint16, 1 = limitation active, 0 = inactive

# Offsets of the control group relative to WMaxLimPct.
_OFFSET_ENA = REG_WMAXLIMPCT_ENA - REG_WMAXLIMPCT  # 4

_LOGGER = logging.getLogger(__name__)

# Strategy identifiers, in the order they are tried.
STRATEGY_FC6 = "fc6_single"
STRATEGY_FC16 = "fc16_single"
STRATEGY_FC16_BLOCK = "fc16_block"
STRATEGIES = (STRATEGY_FC6, STRATEGY_FC16, STRATEGY_FC16_BLOCK)


class WriteNotSupported(ModbusException):
    """The device rejected every known way of writing the control registers.

    Raised once the probe has exhausted all strategies. Callers should treat
    this as permanent for the lifetime of the entry rather than retrying.
    """


class ModbusWriter:
    def __init__(
        self,
        host: str,
        port: int,
        unit_id: int,
        limit_register: int = REG_WMAXLIMPCT,
        enable_register: int = REG_WMAXLIMPCT_ENA,
    ) -> None:
        self._host = host
        self._port = port
        self._unit_id = unit_id
        self._reg_limit = limit_register
        self._reg_enable = enable_register
        self._client = AsyncModbusTcpClient(host, port=port)
        self._lock = asyncio.Lock()
        # Strategy that the device accepted; None until the first probe.
        self._strategy: str | None = None
        # Set once every strategy has failed - stops further attempts.
        self._unsupported = False

    # -- properties -------------------------------------------------------

    @property
    def strategy(self) -> str | None:
        """Write strategy in use, or None if not probed yet."""
        return self._strategy

    @property
    def write_supported(self) -> bool:
        """False once the device has rejected every known strategy."""
        return not self._unsupported

    def set_registers(self, limit_register: int, enable_register: int) -> None:
        """Point the writer at the addresses found by SunSpec discovery."""
        if (limit_register, enable_register) == (self._reg_limit, self._reg_enable):
            return
        self._reg_limit = limit_register
        self._reg_enable = enable_register
        # Addresses changed - the previous probe result no longer applies.
        self._strategy = None
        self._unsupported = False
        _LOGGER.debug(
            "Write registers set to limit=%s enable=%s", limit_register, enable_register
        )

    # -- low level --------------------------------------------------------

    async def _ensure_connected(self) -> None:
        if not self._client.connected:
            await self._client.connect()
            if not self._client.connected:
                raise ConnectionError(
                    f"Modbus connection to {self._host}:{self._port} failed"
                )

    async def _try(self, label: str, call: Callable[[], Awaitable]) -> bool:
        """Run one write attempt. True if the device accepted it."""
        try:
            result = await call()
        except (ModbusException, ConnectionError, asyncio.TimeoutError) as err:
            _LOGGER.debug("Write attempt %s failed: %s", label, err)
            return False
        if result.isError():
            _LOGGER.debug("Write attempt %s rejected: %s", label, result)
            return False
        return True

    def _attempts(self, address: int, value: int) -> dict[str, Callable[[], Awaitable]]:
        """Build the candidate calls for one register write."""
        return {
            STRATEGY_FC6: lambda: self._client.write_register(
                address=address, value=value, device_id=self._unit_id
            ),
            STRATEGY_FC16: lambda: self._client.write_registers(
                address=address, values=[value], device_id=self._unit_id
            ),
        }

    async def _write(self, address: int, value: int) -> None:
        """Write one register, discovering the working strategy on first use."""
        if self._unsupported:
            raise WriteNotSupported(
                "Device rejected every known write strategy for the SunSpec "
                "control registers"
            )

        async with self._lock:
            await self._ensure_connected()
            attempts = self._attempts(address, value)

            # Known strategy: use it directly.
            if self._strategy in attempts:
                if await self._try(self._strategy, attempts[self._strategy]):
                    return
                # A previously working strategy stopped working - re-probe
                # once rather than failing immediately.
                _LOGGER.info(
                    "Write strategy %s stopped working, probing again",
                    self._strategy,
                )
                self._strategy = None

            for name, call in attempts.items():
                if await self._try(name, call):
                    if self._strategy != name:
                        self._strategy = name
                        _LOGGER.info("Using Modbus write strategy: %s", name)
                    return

        raise ModbusException(
            f"Write failed for register {address}={value} "
            f"(tried {', '.join(attempts)})"
        )

    async def _write_block(self, values: dict[int, int]) -> bool:
        """Write the whole control group atomically via FC16.

        `values` maps absolute register address to value. Registers between
        the lowest and highest address that are not given keep whatever the
        caller passed in `values`; gaps are filled with 0 because the device
        does not let us read these registers back.
        """
        if not values:
            return False
        first, last = min(values), max(values)
        block = [values.get(addr, 0) for addr in range(first, last + 1)]
        async with self._lock:
            await self._ensure_connected()
            return await self._try(
                f"{STRATEGY_FC16_BLOCK}({first}, {block})",
                lambda: self._client.write_registers(
                    address=first, values=block, device_id=self._unit_id
                ),
            )

    # -- public operations ------------------------------------------------

    async def _apply(self, percent: int, enable: int) -> None:
        """Write setpoint and enable flag, falling back to a block write."""
        try:
            await self._write(self._reg_limit, percent)
            await self._write(self._reg_enable, enable)
            return
        except WriteNotSupported:
            raise
        except ModbusException as err:
            _LOGGER.debug("Single-register writes failed (%s), trying block write", err)

        # Last resort: one atomic FC16 across setpoint..enable.
        ok = await self._write_block({self._reg_limit: percent, self._reg_enable: enable})
        if ok:
            if self._strategy != STRATEGY_FC16_BLOCK:
                self._strategy = STRATEGY_FC16_BLOCK
                _LOGGER.info("Using Modbus write strategy: %s", STRATEGY_FC16_BLOCK)
            return

        self._unsupported = True
        raise WriteNotSupported(
            f"Device rejected all write strategies ({', '.join(STRATEGIES)}) for "
            f"registers {self._reg_limit}/{self._reg_enable}. SunSpec model 123 "
            f"is most likely a read-only compatibility stub on this firmware - "
            f"run test_scripts/probe_write.py for a detailed report."
        )

    async def set_limit(self, percent: int) -> None:
        """Set WMaxLimPct and switch the limitation on."""
        value = max(0, min(100, int(round(percent))))
        await self._apply(value, 1)
        _LOGGER.debug("WMaxLimPct=%s, Ena=1 (strategy %s)", value, self._strategy)

    async def disable(self) -> None:
        """Set WMaxLimPct=100 and switch the limitation off."""
        await self._apply(100, 0)
        _LOGGER.debug("Disable: WMaxLimPct=100, Ena=0 (strategy %s)", self._strategy)

    async def async_probe(self) -> bool:
        """Check once whether curtailment can be written at all.

        Writes 100 % (unrestricted) with the limitation switched off, so a
        successful probe does not change how the inverter behaves. Returns
        True if some strategy was accepted.
        """
        try:
            await self._apply(100, 0)
        except (ModbusException, ConnectionError, OSError) as err:
            _LOGGER.warning("Curtailment write path unavailable: %s", err)
            return False
        _LOGGER.info(
            "Curtailment write path confirmed (strategy %s, registers %s/%s)",
            self._strategy,
            self._reg_limit,
            self._reg_enable,
        )
        return True

    async def async_close(self) -> None:
        async with self._lock:
            self._client.close()

    async def async_test(self) -> None:
        """Connection test - writes nothing, only checks TCP reachability."""
        async with self._lock:
            await self._client.connect()
            if not self._client.connected:
                raise ConnectionError(
                    f"Modbus not reachable: {self._host}:{self._port}"
                )
            self._client.close()
