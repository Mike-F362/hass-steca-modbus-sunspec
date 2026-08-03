"""Tests for how the controller reacts to failing Modbus writes.

Background: the inverter rejected every setpoint write with

    Register 40217=97 -> ExceptionResponse(dev_id=71, function_code=134,
                                           exception_code=2)

The controller retried on every control cycle, so the log filled with one
identical traceback every ~12 seconds and the status sensor kept announcing
"100% -> 97%" although nothing had been written. These tests pin the fixed
behaviour: exponential backoff, one traceback, honest status text, and a
permanent stop once the device says it cannot be written at all.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pymodbus.exceptions import ModbusException

from custom_components.steca_modbus.feedin_controller import (
    _BACKOFF_MAX_S,
    _BACKOFF_START_S,
    ControllerConfig,
    FeedInController,
)
from custom_components.steca_modbus.modbus_writer import WriteNotSupported


class FakeStates:
    def __init__(self, value="-1000"):
        self._value = value

    def get(self, _entity_id):
        return SimpleNamespace(state=self._value)


class FakeHass:
    def __init__(self, grid_value="-1000"):
        self.states = FakeStates(grid_value)

    def async_create_task(self, coro):
        coro.close()


class FakeControl:
    """Stand-in for LimitControl."""

    def __init__(self, fehler=None):
        self.regulation_enabled = True
        self.current_setpoint_pct = 100.0
        self.writer = SimpleNamespace(strategy=None)
        self._fehler = fehler
        self.async_set_limit = AsyncMock(side_effect=self._set_limit)
        self.calls = 0

    async def _set_limit(self, percent):
        self.calls += 1
        if self._fehler is not None:
            raise self._fehler
        self.current_setpoint_pct = float(percent)

    def async_update_listeners(self):
        pass


def make_controller(fehler=None, grid_value="-1000"):
    cfg = ControllerConfig(
        grid_sensor_entity_id="sensor.netz",
        invert_grid_sign=True,
        peak_power_wp=7000.0,
        feedin_limit_percent=10.0,   # low threshold -> curtailment required
        deadband_w=50.0,
        gain=1.0,
        min_setpoint_percent=0,
        control_interval=10,
    )
    control = FakeControl(fehler)
    return FeedInController(FakeHass(grid_value), control, cfg), control


# ── Backoff ──────────────────────────────────────────────────────────────────

async def test_erster_fehler_setzt_backoff():
    controller, control = make_controller(ModbusException("exception_code=2"))
    await controller._run_cycle(force=True)

    assert control.calls == 1
    assert controller.write_failures == 1
    assert controller._retry_after > 0
    assert "Schreibfehler" in controller.last_reason


async def test_weiterer_zyklus_schreibt_waehrend_backoff_nicht():
    """REGRESSION: previously every cycle produced another failed write."""
    controller, control = make_controller(ModbusException("exception_code=2"))
    await controller._run_cycle(force=True)
    assert control.calls == 1

    await controller._run_cycle(force=True)
    await controller._run_cycle(force=True)
    assert control.calls == 1  # still just the one attempt
    assert "ausgesetzt" in controller.last_reason


async def test_backoff_waechst_exponentiell():
    import time

    controller, _ = make_controller(ModbusException("nope"))
    verzoegerungen = []
    for _ in range(4):
        controller._retry_after = 0.0  # let the next attempt through
        await controller._run_cycle(force=True)
        verzoegerungen.append(controller._retry_after - time.monotonic())

    assert verzoegerungen[0] == pytest.approx(_BACKOFF_START_S, abs=1)
    assert verzoegerungen[1] > verzoegerungen[0]
    assert verzoegerungen[2] > verzoegerungen[1]


async def test_backoff_ist_gedeckelt():
    import time

    controller, _ = make_controller(ModbusException("nope"))
    for _ in range(20):
        controller._retry_after = 0.0
        await controller._run_cycle(force=True)

    assert (controller._retry_after - time.monotonic()) <= _BACKOFF_MAX_S + 1


async def test_traceback_nur_einmal():
    controller, _ = make_controller(ModbusException("nope"))
    await controller._run_cycle(force=True)
    assert controller._logged_trace is True

    controller._retry_after = 0.0
    await controller._run_cycle(force=True)
    # still latched - the second failure is logged as a warning, not a trace
    assert controller._logged_trace is True


async def test_erfolg_setzt_fehlerzaehler_zurueck():
    controller, control = make_controller(ModbusException("nope"))
    await controller._run_cycle(force=True)
    assert controller.write_failures == 1

    control._fehler = None
    controller._retry_after = 0.0
    await controller._run_cycle(force=True)

    assert controller.write_failures == 0
    assert controller._retry_after == 0.0
    assert controller._logged_trace is False


# ── Permanent failure ────────────────────────────────────────────────────────

async def test_write_not_supported_legt_regelung_still():
    controller, control = make_controller(WriteNotSupported("stub model"))
    await controller._run_cycle(force=True)

    assert controller.write_blocked is True
    assert "nicht möglich" in controller.last_reason


async def test_nach_write_not_supported_keine_weiteren_versuche():
    controller, control = make_controller(WriteNotSupported("stub model"))
    await controller._run_cycle(force=True)
    assert control.calls == 1

    for _ in range(5):
        await controller._run_cycle(force=True)
    assert control.calls == 1
    assert "keine Sollwerte" in controller.last_reason


# ── Honest status ────────────────────────────────────────────────────────────

async def test_status_behauptet_kein_gesetztes_limit_bei_fehler():
    """The reason text must not read like the limit had been applied."""
    controller, control = make_controller(ModbusException("exception_code=2"))
    await controller._run_cycle(force=True)

    # The setpoint really is unchanged ...
    assert control.current_setpoint_pct == 100.0
    # ... and the status says so instead of announcing "100% -> 97%"
    assert "Schreibfehler" in controller.last_reason


async def test_erfolgreicher_zyklus_meldet_normalen_grund():
    controller, control = make_controller(fehler=None)
    await controller._run_cycle(force=True)

    assert control.calls == 1
    assert "Schreibfehler" not in controller.last_reason
    assert controller.write_failures == 0
