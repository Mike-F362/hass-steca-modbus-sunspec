"""Tests for LimitControl, the write path split out of the coordinator.

It owns the two pieces of state the device does not report back: the current
setpoint (register 40217 always reads 0) and whether regulation is active.
"""
from unittest.mock import AsyncMock

import pytest

from custom_components.steca_modbus.limit_control import LimitControl


def make_control():
    writer = AsyncMock()
    return LimitControl(writer), writer


def test_startet_ungedrosselt_und_aktiv():
    control, _writer = make_control()
    assert control.current_setpoint_pct == 100.0
    assert control.regulation_enabled is True


async def test_set_limit_schreibt_und_merkt_sich_den_wert():
    control, writer = make_control()
    await control.async_set_limit(63.4)
    writer.set_limit.assert_awaited_once_with(63)
    assert control.current_setpoint_pct == 63.0


@pytest.mark.parametrize("value,expected", [(-20, 0), (0, 0), (100, 100), (140, 100)])
async def test_set_limit_begrenzt_auf_null_bis_hundert(value, expected):
    control, writer = make_control()
    await control.async_set_limit(value)
    writer.set_limit.assert_awaited_once_with(expected)


async def test_disable_setzt_auf_hundert_und_deaktiviert():
    control, writer = make_control()
    await control.async_set_limit(50)
    await control.async_disable_regulation()
    writer.disable.assert_awaited_once()
    assert control.current_setpoint_pct == 100.0
    assert control.regulation_enabled is False


async def test_enable_schreibt_nichts():
    """Einschalten ist ein reiner Flag-Wechsel - der Regler übernimmt."""
    control, writer = make_control()
    control.regulation_enabled = False
    await control.async_enable_regulation()
    assert control.regulation_enabled is True
    writer.set_limit.assert_not_awaited()
    writer.disable.assert_not_awaited()


async def test_listener_wird_bei_jedem_schreibvorgang_benachrichtigt():
    control, _writer = make_control()
    calls = []
    control.async_add_listener(lambda: calls.append(1))

    await control.async_set_limit(70)
    await control.async_disable_regulation()
    await control.async_enable_regulation()
    assert len(calls) == 3


async def test_abgemeldeter_listener_wird_nicht_mehr_gerufen():
    control, _writer = make_control()
    calls = []
    remove = control.async_add_listener(lambda: calls.append(1))
    remove()
    await control.async_set_limit(70)
    assert calls == []


async def test_close_schliesst_den_writer():
    control, writer = make_control()
    await control.async_close()
    writer.async_close.assert_awaited_once()


async def test_regler_nutzt_die_limit_control():
    """Der FeedInController schreibt über LimitControl, nicht über den Coordinator."""
    from custom_components.steca_modbus.feedin_controller import (
        ControllerConfig,
        FeedInController,
    )

    class FakeState:
        state = "-6000"

    class FakeHass:
        class states:
            @staticmethod
            def get(_entity_id):
                return FakeState()

        @staticmethod
        def async_create_task(coro):
            coro.close()

    control, writer = make_control()
    controller = FeedInController(
        FakeHass(),
        control,
        ControllerConfig(
            grid_sensor_entity_id="sensor.netz",
            invert_grid_sign=True,
            peak_power_wp=7000.0,
            feedin_limit_percent=70.0,
            deadband_w=50.0,
            gain=1.0,
            min_setpoint_percent=0,
            control_interval=10,
        ),
    )
    await controller._run_cycle(force=True)
    writer.set_limit.assert_awaited()
    assert control.current_setpoint_pct < 100.0
