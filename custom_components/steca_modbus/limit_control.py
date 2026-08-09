"""Feed-in limit state plus the Modbus writes that apply it.

Split out of `StecaCoordinator` in v1.8.0. The two read sources became
independently optional, so the write path can no longer live on the web API
coordinator - an entry that only speaks Modbus has no such coordinator, and
an entry that only speaks the web API must not offer write entities at all.

This class owns the two pieces of state that are not readable from the
device: register 40217 always reads back 0, so the current setpoint is kept
in memory, and whether regulation is active is a Home Assistant concept in
the first place.
"""

from __future__ import annotations

from collections.abc import Callable
import logging

from .modbus_writer import ModbusWriter

_LOGGER = logging.getLogger(__name__)


class LimitControl:
    """Holds the setpoint/enabled state and performs the Modbus writes."""

    def __init__(self, writer: ModbusWriter) -> None:
        self.writer = writer
        # Register 40217 is write-only on this device, so the setpoint is
        # only ever as accurate as what we last wrote.
        self.current_setpoint_pct: float = 100.0
        self.regulation_enabled: bool = True
        self._listeners: list[Callable[[], None]] = []

    # -- listener plumbing (same shape as DataUpdateCoordinator) ----------

    def async_add_listener(
        self, update_callback: Callable[[], None]
    ) -> Callable[[], None]:
        """Register a state-changed callback, return the unsubscribe handle."""
        self._listeners.append(update_callback)

        def remove_listener() -> None:
            if update_callback in self._listeners:
                self._listeners.remove(update_callback)

        return remove_listener

    def async_update_listeners(self) -> None:
        """Notify the entities that the setpoint or the flag changed."""
        for callback in list(self._listeners):
            callback()

    # -- write operations -------------------------------------------------

    async def async_set_limit(self, percent: float) -> None:
        """Write a new active power limit, clamped to 0..100 %."""
        value = max(0, min(100, round(percent)))
        await self.writer.set_limit(value)
        self.current_setpoint_pct = float(value)
        _LOGGER.debug("Limit set to %s%%", value)
        self.async_update_listeners()

    async def async_disable_regulation(self) -> None:
        """Hand control back to the inverter and clear the enable flag."""
        await self.writer.disable()
        self.current_setpoint_pct = 100.0
        self.regulation_enabled = False
        _LOGGER.info("Curtailment disabled (100%%, Ena=0)")
        self.async_update_listeners()

    async def async_enable_regulation(self) -> None:
        """Allow the controller to write again; it sets the value itself."""
        self.regulation_enabled = True
        _LOGGER.info("Curtailment enabled")
        self.async_update_listeners()

    async def async_close(self) -> None:
        """Close the underlying writer."""
        await self.writer.async_close()
