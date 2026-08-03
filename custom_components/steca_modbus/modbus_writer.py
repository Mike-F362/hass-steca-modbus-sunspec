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

from pymodbus.exceptions import ModbusException

from .modbus_hub import ModbusHub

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

# How often the full strategy set may be rejected before the write path is
# considered permanently unusable. Latching on the very first failure was too
# eager: it disabled curtailment for the whole session AND stopped any
# further Modbus traffic, so the rejection could never be observed in a log.
MAX_CONSECUTIVE_FAILURES = 3

_EXCEPTION_MEANINGS = {
    1: "ILLEGAL FUNCTION",
    2: "ILLEGAL DATA ADDRESS",
    3: "ILLEGAL DATA VALUE",
    4: "SERVER DEVICE FAILURE",
    5: "ACKNOWLEDGE",
    6: "SERVER DEVICE BUSY",
}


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
        hub: ModbusHub | None = None,
    ) -> None:
        self._host = host
        self._port = port
        self._unit_id = unit_id
        self._reg_limit = limit_register
        self._reg_enable = enable_register
        # Shared with the reader. Writing over a second connection to the
        # same inverter was rejected with ILLEGAL DATA ADDRESS even though
        # the identical request from Home Assistant's own modbus hub
        # succeeded - see modbus_hub.py.
        self._hub = hub or ModbusHub(host, port, unit_id)
        # Strategy that the device accepted; None until the first probe.
        self._strategy: str | None = None
        # Set once every strategy has failed MAX_CONSECUTIVE_FAILURES times.
        self._unsupported = False
        self._consecutive_failures = 0
        # Human-readable outcome of each attempt of the last write, used to
        # report the concrete Modbus exception codes.
        self.last_attempts: list[str] = []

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
        self._consecutive_failures = 0
        _LOGGER.debug(
            "Write registers set to limit=%s enable=%s", limit_register, enable_register
        )

    # -- low level --------------------------------------------------------

    async def _try(self, label: str, call: Callable[[], Awaitable]) -> bool:
        """Run one write attempt. True if the device accepted it.

        The outcome of every attempt is recorded in `self.last_attempts` so a
        failure can be reported with the concrete Modbus exception code
        instead of a generic "did not work".
        """
        try:
            result = await call()
        except (ModbusException, ConnectionError, asyncio.TimeoutError) as err:
            self.last_attempts.append(f"{label}: {type(err).__name__}: {err}")
            _LOGGER.debug("Write attempt %s failed: %s", label, err)
            return False
        if result.isError():
            code = getattr(result, "exception_code", None)
            meaning = _EXCEPTION_MEANINGS.get(code, "unknown")
            self.last_attempts.append(f"{label}: exception {code} ({meaning})")
            _LOGGER.debug("Write attempt %s rejected: %s", label, result)
            return False
        self.last_attempts.append(f"{label}: accepted")
        return True

    def _attempts(self, address: int, value: int) -> dict[str, Callable[[], Awaitable]]:
        """Build the candidate calls for one register write."""
        return {
            STRATEGY_FC6: lambda: self._hub.write_register(address, value),
            STRATEGY_FC16: lambda: self._hub.write_registers(address, [value]),
        }

    async def _write(self, address: int, value: int) -> None:
        """Write one register, discovering the working strategy on first use."""
        if self._unsupported:
            raise WriteNotSupported(
                "Device rejected every known write strategy for the SunSpec "
                "control registers"
            )

        attempts = self._attempts(address, value)

        # Known strategy: use it directly.
        if self._strategy in attempts:
            if await self._try(self._strategy, attempts[self._strategy]):
                return
            # A previously working strategy stopped working - re-probe once
            # rather than failing immediately.
            _LOGGER.info(
                "Write strategy %s stopped working, probing again", self._strategy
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
        return await self._try(
            f"{STRATEGY_FC16_BLOCK}({first}, {block})",
            lambda: self._hub.write_registers(first, block),
        )

    # -- public operations ------------------------------------------------

    async def _apply(self, percent: int, enable: int) -> None:
        """Write setpoint and enable flag, falling back to a block write."""
        self.last_attempts = []
        try:
            await self._write(self._reg_limit, percent)
            await self._write(self._reg_enable, enable)
            self._consecutive_failures = 0
            return
        except WriteNotSupported:
            raise
        except ModbusException as err:
            _LOGGER.debug("Single-register writes failed (%s), trying block write", err)

        # Last resort: one atomic FC16 across setpoint..enable.
        ok = await self._write_block({self._reg_limit: percent, self._reg_enable: enable})
        if ok:
            self._consecutive_failures = 0
            if self._strategy != STRATEGY_FC16_BLOCK:
                self._strategy = STRATEGY_FC16_BLOCK
                _LOGGER.info("Using Modbus write strategy: %s", STRATEGY_FC16_BLOCK)
            return

        self._consecutive_failures += 1
        bericht = "; ".join(self.last_attempts) or "no attempt reached the device"

        # Log loudly and with the concrete exception codes. Previously this
        # detail only existed at DEBUG level on pymodbus, and because the
        # writer latched after the very first failure no further frame was
        # ever sent - which made the real cause impossible to see in a log.
        _LOGGER.warning(
            "Setpoint write rejected (attempt %s/%s) - registers %s=%s, %s=%s, "
            "unit %s. Attempts: %s",
            self._consecutive_failures,
            MAX_CONSECUTIVE_FAILURES,
            self._reg_limit,
            percent,
            self._reg_enable,
            enable,
            self._unit_id,
            bericht,
        )

        if self._consecutive_failures < MAX_CONSECUTIVE_FAILURES:
            # Not permanent yet - a single rejection can be a transient state
            # of the device, so keep trying (the controller backs off).
            raise ModbusException(
                f"Setpoint write rejected for registers "
                f"{self._reg_limit}/{self._reg_enable}: {bericht}"
            )

        self._unsupported = True
        raise WriteNotSupported(
            f"Device rejected all write strategies ({', '.join(STRATEGIES)}) for "
            f"registers {self._reg_limit}/{self._reg_enable} after "
            f"{self._consecutive_failures} attempts. Details: {bericht}. "
            f"Run test_scripts/probe_write.py for a standalone report, or call "
            f"the steca_modbus.rediscover service to try again."
        )

    def reset(self) -> None:
        """Forget a previous permanent failure and probe again.

        Called when the user actively asks for the write path to be retried
        (rediscover service, switching curtailment back on). Without this a
        single bad moment disabled curtailment until the next restart.
        """
        if self._unsupported:
            _LOGGER.info("Retrying the write path after a previous permanent failure")
        self._unsupported = False
        self._consecutive_failures = 0
        self._strategy = None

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

    @property
    def hub(self) -> ModbusHub:
        return self._hub

    async def async_close(self) -> None:
        await self._hub.async_close()

    async def async_test(self) -> None:
        """Connection test - writes nothing, only checks TCP reachability."""
        await self._hub.async_test()
