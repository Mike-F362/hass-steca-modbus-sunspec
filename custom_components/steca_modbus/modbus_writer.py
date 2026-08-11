"""Modbus TCP write path for curtailment (SunSpec model 123).

The sequence below is not a guess - it was established empirically against
the device with `test_scripts/probe_write.py`:

    40217  WMaxLimPct     read -> exception 4 (SERVER DEVICE FAILURE)
    40221  WMaxLim_Ena    read -> 0                          (readable)

    FC6  write(40217, 1)                  -> exception 2 (ILLEGAL DATA ADDRESS)
    FC6  write(40221, 1)   [enable]       -> OK
    FC6  write(40217, 1)   [after enable] -> OK
    FC6  write(40221, 0)   [disable]      -> OK
    FC6  write(40217, 100) [Ena == 0]     -> exception 2
    FC16 write(40217, [100])              -> exception 2

What that means:

1. **WMaxLimPct is write-only.** Reading it always fails, so the current
   setpoint can never be read back from the register. The value shown in
   Home Assistant therefore comes from the web API (`LimitEvuRel`), with the
   last value we wrote as fallback.
2. **The enable flag must be set first.** While `WMaxLim_Ena` is 0 the
   device rejects any write to `WMaxLimPct` with ILLEGAL DATA ADDRESS. The
   order is therefore Ena=1, *then* the percentage - the reverse of what
   earlier versions did, which is why every write failed.
3. **FC16 is not supported here.** Write Multiple Registers is rejected on
   these addresses regardless of ordering, so only FC6 is used.
4. **Switching off needs care.** Set 100 % while still enabled, then clear
   the flag. Writing the percentage when it is already disabled throws, so
   the enable register (which *is* readable) is checked first.

Register layout (SunSpec model 123, offsets within its data block):
    +3  WMaxLimPct          setpoint in percent   (write-only)
    +4  WMaxLimPct_WinTms   window
    +5  WMaxLimPct_RvrtTms  revert timeout
    +6  WMaxLimPct_RmpTms   ramp time
    +7  WMaxLim_Ena         1 = limitation active, 0 = inactive  (read/write)
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from pymodbus.exceptions import ModbusException

from .modbus_hub import ModbusHub

if TYPE_CHECKING:
    from .modbus_reader import ModelLocation

# Word offsets inside the model 123 data block, straight from the SunSpec
# "Immediate Controls" definition. These are what the addresses are derived
# from once the reader has walked the chain.
M123_OFFSET_WMAXLIMPCT = 3
M123_OFFSET_WMAXLIM_ENA = 7

# Fallback addresses: the layout observed on the Steca 7013, where model 123
# has its data block at 40214. The KOSTAL interface description (rev 2.9)
# lists the same start address for PIKO IQ / PLENTICORE, so these hold for
# the whole platform - but they are only used when discovery could not locate
# model 123, for instance because Modbus answered too late during setup.
REG_WMAXLIMPCT = 40214 + M123_OFFSET_WMAXLIMPCT  # 40217, WRITE-ONLY
REG_WMAXLIMPCT_ENA = 40214 + M123_OFFSET_WMAXLIM_ENA  # 40221, read/write

_LOGGER = logging.getLogger(__name__)

# How often a write may fail before the path is considered unusable. Latching
# on the first failure was too eager: it disabled curtailment for the whole
# session and stopped all further traffic, so the rejection could never be
# observed in a log.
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
    """The device refused the setpoint writes repeatedly.

    Treated as permanent for the lifetime of the entry; `reset()` clears it.
    """


def _describe(result) -> str:
    code = getattr(result, "exception_code", None)
    if code:
        return f"exception {code} ({_EXCEPTION_MEANINGS.get(code, 'unknown')})"
    return str(result)


class ModbusWriter:
    """Writes the curtailment registers in the order the device demands."""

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
        # Shared with the reader; see modbus_hub.py.
        self._hub = hub or ModbusHub(host, port, unit_id)
        self._unsupported = False
        self._consecutive_failures = 0
        # True once the addresses come from the device's own model chain
        # rather than from the fallback constants.
        self.addresses_discovered = False
        # Outcome of each step of the last write, for diagnostics.
        self.last_attempts: list[str] = []

    # -- properties -------------------------------------------------------

    @property
    def hub(self) -> ModbusHub:
        """The shared connection, so the reader can reuse it."""
        return self._hub

    @property
    def limit_register(self) -> int:
        """Address of WMaxLimPct currently in use."""
        return self._reg_limit

    @property
    def enable_register(self) -> int:
        """Address of WMaxLim_Ena currently in use."""
        return self._reg_enable

    # -- layout -----------------------------------------------------------

    def apply_sunspec_layout(self, chain: dict[int, ModelLocation]) -> bool:
        """Derive the control registers from the discovered model chain.

        SunSpec places model 123 wherever the chain happens to put it, and
        the chain differs between devices - a PLENTICORE advertises model 203
        that the Steca does not have. Reading the addresses off the device is
        therefore the only approach that generalises; the constants are a
        fallback, not a specification.

        Returns True when the addresses were taken from the device.
        """
        location = chain.get(123)
        if location is None:
            _LOGGER.debug(
                "No model 123 in the chain, keeping the fallback addresses %s/%s",
                self._reg_limit,
                self._reg_enable,
            )
            return False

        minimum = M123_OFFSET_WMAXLIM_ENA + 1
        if location.length < minimum:
            _LOGGER.warning(
                "Model 123 at register %s is only %s registers long, %s are "
                "needed for WMaxLim_Ena. Keeping the fallback addresses.",
                location.start_register,
                location.length,
                minimum,
            )
            return False

        limit = location.start_register + M123_OFFSET_WMAXLIMPCT
        enable = location.start_register + M123_OFFSET_WMAXLIM_ENA
        if (limit, enable) != (self._reg_limit, self._reg_enable):
            _LOGGER.info(
                "Control registers taken from the device: WMaxLimPct=%s, "
                "WMaxLim_Ena=%s (model 123 data at %s); the built-in defaults "
                "were %s/%s",
                limit,
                enable,
                location.start_register,
                self._reg_limit,
                self._reg_enable,
            )
        self._reg_limit = limit
        self._reg_enable = enable
        self.addresses_discovered = True
        return True

    @property
    def write_supported(self) -> bool:
        """False once the device has refused writes repeatedly."""
        return not self._unsupported

    @property
    def strategy(self) -> str:
        """Kept for the diagnostic attribute; only one sequence works here."""
        return "fc6_enable_then_setpoint"

    def set_registers(self, limit_register: int, enable_register: int) -> None:
        """Point the writer at the addresses found by SunSpec discovery."""
        if (limit_register, enable_register) == (self._reg_limit, self._reg_enable):
            return
        self._reg_limit = limit_register
        self._reg_enable = enable_register
        self._unsupported = False
        self._consecutive_failures = 0
        _LOGGER.debug(
            "Write registers set to limit=%s enable=%s", limit_register, enable_register
        )

    def reset(self) -> None:
        """Retry a write path that was previously given up on."""
        if self._unsupported:
            _LOGGER.info("Retrying the write path after a previous permanent failure")
        self._unsupported = False
        self._consecutive_failures = 0

    # -- low level --------------------------------------------------------

    async def _write(self, address: int, value: int, label: str) -> None:
        """One FC6 write. Raises ModbusException if the device refuses it."""
        try:
            result = await self._hub.write_register(address, value)
        except (TimeoutError, ModbusException, ConnectionError) as err:
            self.last_attempts.append(f"{label} ({address}={value}): {err}")
            raise ModbusException(
                f"{label}: write {address}={value} failed: {err}"
            ) from err

        if result.isError():
            detail = _describe(result)
            self.last_attempts.append(f"{label} ({address}={value}): {detail}")
            raise ModbusException(f"{label}: write {address}={value} -> {detail}")

        self.last_attempts.append(f"{label} ({address}={value}): accepted")

    async def async_is_enabled(self) -> bool | None:
        """Read WMaxLim_Ena. None if the register cannot be read.

        Unlike the setpoint this register *is* readable, which is what makes
        a safe switch-off sequence possible.
        """
        result = await self._hub.read_holding_registers(self._reg_enable, 1)
        if result is None:
            return None
        return bool(result.registers[0])

    async def _guarded(self, description: str, sequence) -> None:
        """Run a write sequence, counting failures and latching eventually."""
        if self._unsupported:
            raise WriteNotSupported(
                f"Device refused setpoint writes {MAX_CONSECUTIVE_FAILURES} times "
                f"in a row; call steca_modbus.rediscover to try again"
            )

        self.last_attempts = []
        try:
            await sequence()
        except ModbusException as err:
            self._consecutive_failures += 1
            report = "; ".join(self.last_attempts) or str(err)
            _LOGGER.warning(
                "%s failed (attempt %s/%s), unit %s: %s",
                description,
                self._consecutive_failures,
                MAX_CONSECUTIVE_FAILURES,
                self._unit_id,
                report,
            )
            if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                self._unsupported = True
                raise WriteNotSupported(
                    f"{description} failed {self._consecutive_failures} times: "
                    f"{report}. Run test_scripts/probe_write.py for a "
                    f"standalone report."
                ) from err
            raise
        else:
            self._consecutive_failures = 0

    # -- public operations ------------------------------------------------

    async def set_limit(self, percent: float) -> None:
        """Enable the limitation, then write the setpoint.

        The order matters: while WMaxLim_Ena is 0 the device answers any
        write to WMaxLimPct with ILLEGAL DATA ADDRESS.
        """
        value = max(0, min(100, round(percent)))

        async def sequence() -> None:
            await self._write(self._reg_enable, 1, "enable")
            await self._write(self._reg_limit, value, "setpoint")

        await self._guarded(f"Setting the power limit to {value}%", sequence)
        _LOGGER.debug("WMaxLim_Ena=1, WMaxLimPct=%s", value)

    async def disable(self) -> None:
        """Go back to unrestricted operation and switch the limitation off.

        Writing 100 % only works while the limitation is still enabled, so
        the (readable) enable flag decides whether that step is needed at
        all. Doing it unconditionally would raise on an already-disabled
        device.
        """
        enabled = await self.async_is_enabled()

        async def sequence() -> None:
            if enabled:
                await self._write(self._reg_limit, 100, "setpoint 100%")
            elif enabled is None:
                _LOGGER.debug(
                    "Enable flag not readable - skipping the 100%% write, "
                    "it would be refused while the limitation is off"
                )
            await self._write(self._reg_enable, 0, "disable")

        await self._guarded("Switching curtailment off", sequence)
        _LOGGER.debug("Curtailment off (was %s)", "enabled" if enabled else "disabled")

    async def async_probe(self) -> bool:
        """Check that the control registers are reachable.

        Read-only on purpose: a real write test would have to enable the
        limitation, which changes how the inverter behaves. Use
        test_scripts/probe_write.py when you want the full write probe.
        """
        enabled = await self.async_is_enabled()
        if enabled is None:
            _LOGGER.warning(
                "Control register %s not readable - curtailment is unlikely to "
                "work on this device",
                self._reg_enable,
            )
            return False
        _LOGGER.info(
            "Control registers reachable (WMaxLim_Ena=%s at %s)",
            int(enabled),
            self._reg_enable,
        )
        return True

    async def async_close(self) -> None:
        """Close the shared connection."""
        await self._hub.async_close()

    async def async_test(self) -> None:
        """Check TCP reachability without writing anything."""
        await self._hub.async_test()
