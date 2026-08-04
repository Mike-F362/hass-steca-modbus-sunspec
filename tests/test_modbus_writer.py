"""Tests for the Modbus write path (no real hardware).

The sequence under test was established against the device with
test_scripts/probe_write.py:

    FC6  write(40217, 1)                  -> exception 2 (ILLEGAL DATA ADDRESS)
    FC6  write(40221, 1)   [enable]       -> OK
    FC6  write(40217, 1)   [after enable] -> OK
    FC6  write(40221, 0)   [disable]      -> OK
    FC6  write(40217, 100) [Ena == 0]     -> exception 2
    FC16 write(40217, [100])              -> exception 2

So: enable first, then the setpoint; FC6 only; and switching off must write
100 % *before* clearing the flag, which is only valid while still enabled.
"""
from unittest.mock import AsyncMock, MagicMock

import pytest
from pymodbus.exceptions import ModbusException

from custom_components.steca_modbus.modbus_writer import (
    MAX_CONSECUTIVE_FAILURES,
    REG_WMAXLIMPCT,
    REG_WMAXLIMPCT_ENA,
    ModbusWriter,
    WriteNotSupported,
)


def _ok():
    r = MagicMock()
    r.isError.return_value = False
    return r


def _err(code=2):
    r = MagicMock()
    r.isError.return_value = True
    r.exception_code = code
    return r


def make_writer(enabled: int = 0, refuse_setpoint_when_disabled: bool = True):
    """Writer with a hub that mimics the real device.

    The device refuses writes to WMaxLimPct while WMaxLim_Ena is 0, which is
    exactly what made the previous ordering fail.
    """
    hub = MagicMock()
    state = {"ena": enabled}

    async def write_register(address, value):
        if address == REG_WMAXLIMPCT_ENA:
            state["ena"] = value
            return _ok()
        if address == REG_WMAXLIMPCT:
            if refuse_setpoint_when_disabled and not state["ena"]:
                return _err(2)  # ILLEGAL DATA ADDRESS
            return _ok()
        return _err(2)

    async def read_holding_registers(address, count):
        if address == REG_WMAXLIMPCT_ENA:
            result = MagicMock()
            result.registers = [state["ena"]]
            return result
        return None  # WMaxLimPct is write-only on this device

    hub.write_register = AsyncMock(side_effect=write_register)
    hub.write_registers = AsyncMock(side_effect=lambda a, v: _err(2))
    hub.read_holding_registers = AsyncMock(side_effect=read_holding_registers)
    hub.async_close = AsyncMock()
    hub.async_test = AsyncMock()

    w = ModbusWriter("192.0.2.10", 1502, 71, hub=hub)
    return w, hub, state


# ── Register addresses ───────────────────────────────────────────────────────

def test_register_adressen_sind_die_beobachteten():
    assert REG_WMAXLIMPCT == 40217
    assert REG_WMAXLIMPCT_ENA == 40221


# ── The proven sequence ─────────────────────────────────────────────────────

async def test_enable_wird_vor_dem_sollwert_geschrieben():
    """REGRESSION: the old order (setpoint first) was refused by the device."""
    w, hub, _ = make_writer(enabled=0)
    await w.set_limit(70)

    calls = [(c.args[0], c.args[1]) for c in hub.write_register.await_args_list]
    assert calls == [(REG_WMAXLIMPCT_ENA, 1), (REG_WMAXLIMPCT, 70)]


async def test_sollwert_zuerst_wuerde_scheitern():
    """Documents the device behaviour the ordering is built around."""
    _w, hub, _state = make_writer(enabled=0)
    # Writing the setpoint while disabled is refused ...
    assert (await hub.write_register(REG_WMAXLIMPCT, 70)).isError() is True
    # ... and accepted once the flag is set.
    await hub.write_register(REG_WMAXLIMPCT_ENA, 1)
    assert (await hub.write_register(REG_WMAXLIMPCT, 70)).isError() is False


async def test_werte_werden_geklemmt_und_gerundet():
    w, hub, _ = make_writer()
    await w.set_limit(150)
    assert hub.write_register.await_args_list[-1].args[1] == 100

    hub.write_register.reset_mock()
    await w.set_limit(-20)
    assert hub.write_register.await_args_list[-1].args[1] == 0

    hub.write_register.reset_mock()
    await w.set_limit(84.6)
    assert hub.write_register.await_args_list[-1].args[1] == 85


async def test_fc16_wird_nicht_mehr_verwendet():
    """Write Multiple Registers is rejected on this device - do not try it."""
    w, hub, _ = make_writer()
    await w.set_limit(70)
    hub.write_registers.assert_not_awaited()


# ── Switching off ───────────────────────────────────────────────────────────

async def test_disable_setzt_erst_100_prozent_dann_das_flag():
    w, hub, _ = make_writer(enabled=1)
    await w.disable()

    calls = [(c.args[0], c.args[1]) for c in hub.write_register.await_args_list]
    assert calls == [(REG_WMAXLIMPCT, 100), (REG_WMAXLIMPCT_ENA, 0)]


async def test_disable_ueberspringt_100_prozent_wenn_schon_aus():
    """Writing the setpoint while disabled would be refused."""
    w, hub, _ = make_writer(enabled=0)
    await w.disable()

    calls = [(c.args[0], c.args[1]) for c in hub.write_register.await_args_list]
    assert calls == [(REG_WMAXLIMPCT_ENA, 0)]


async def test_disable_bei_unlesbarem_flag_schreibt_nur_das_flag():
    w, hub, _ = make_writer(enabled=1)
    hub.read_holding_registers = AsyncMock(return_value=None)
    await w.disable()

    calls = [(c.args[0], c.args[1]) for c in hub.write_register.await_args_list]
    assert calls == [(REG_WMAXLIMPCT_ENA, 0)]


async def test_enable_flag_ist_lesbar():
    """Unlike the setpoint, this register can be read - that is what makes
    the safe switch-off sequence possible."""
    w, _hub, _ = make_writer(enabled=1)
    assert await w.async_is_enabled() is True

    w2, _hub2, _ = make_writer(enabled=0)
    assert await w2.async_is_enabled() is False


# ── Failure handling ────────────────────────────────────────────────────────

async def test_einzelner_fehlschlag_rastet_noch_nicht_ein():
    w, hub, _ = make_writer()
    hub.write_register = AsyncMock(return_value=_err(2))

    with pytest.raises(ModbusException) as exc:
        await w.set_limit(70)
    assert not isinstance(exc.value, WriteNotSupported)
    assert w.write_supported is True


async def test_wiederholte_fehlschlaege_ergeben_write_not_supported():
    w, hub, _ = make_writer()
    hub.write_register = AsyncMock(return_value=_err(2))

    for _ in range(MAX_CONSECUTIVE_FAILURES - 1):
        with pytest.raises(ModbusException):
            await w.set_limit(70)
        assert w.write_supported is True

    with pytest.raises(WriteNotSupported):
        await w.set_limit(70)
    assert w.write_supported is False


async def test_fehlermeldung_nennt_den_exception_code():
    w, hub, _ = make_writer()
    hub.write_register = AsyncMock(return_value=_err(2))

    with pytest.raises(ModbusException) as exc:
        await w.set_limit(70)
    assert "ILLEGAL DATA ADDRESS" in str(exc.value)
    assert any("exception 2" in a for a in w.last_attempts)


async def test_erfolg_setzt_den_fehlerzaehler_zurueck():
    w, hub, _ = make_writer()
    hub.write_register = AsyncMock(return_value=_err(2))
    with pytest.raises(ModbusException):
        await w.set_limit(70)
    assert w._consecutive_failures == 1

    w2, _hub2, _ = make_writer()
    await w2.set_limit(70)
    assert w2._consecutive_failures == 0


async def test_reset_hebt_die_dauersperre_auf():
    w, hub, _ = make_writer()
    hub.write_register = AsyncMock(return_value=_err(2))
    for _ in range(MAX_CONSECUTIVE_FAILURES):
        with pytest.raises(ModbusException):
            await w.set_limit(70)
    assert w.write_supported is False

    w.reset()
    assert w.write_supported is True


async def test_nach_write_not_supported_wird_nicht_erneut_geschrieben():
    w, hub, _ = make_writer()
    hub.write_register = AsyncMock(return_value=_err(2))
    for _ in range(MAX_CONSECUTIVE_FAILURES):
        with pytest.raises(ModbusException):
            await w.set_limit(70)

    hub.write_register.reset_mock()
    with pytest.raises(WriteNotSupported):
        await w.set_limit(60)
    hub.write_register.assert_not_awaited()


# ── Probe ────────────────────────────────────────────────────────────────────

async def test_probe_ist_lesend_und_veraendert_nichts():
    """A real write probe would have to enable the limitation."""
    w, hub, _ = make_writer(enabled=0)
    assert await w.async_probe() is True
    hub.write_register.assert_not_awaited()


async def test_probe_meldet_unlesbare_steuerregister():
    w, hub, _ = make_writer()
    hub.read_holding_registers = AsyncMock(return_value=None)
    assert await w.async_probe() is False


# ── Setpoint readback comes from the web API ────────────────────────────────

async def test_setpoint_sensor_bevorzugt_den_api_wert():
    """WMaxLimPct is write-only, so LimitEvuRel is the authoritative value."""
    from types import SimpleNamespace

    from custom_components.steca_modbus.sensor import ModbusSetpointSensor

    class Entry:
        entry_id = "abc"
        title = "Steca"
        data = {"host": "192.0.2.10"}

    control = SimpleNamespace(current_setpoint_pct=68.0)
    api_coordinator = SimpleNamespace(
        data={"LimitEvuRel": 70.0},
        api=SimpleNamespace(device_info={}),
    )
    runtime = SimpleNamespace(
        coordinator=api_coordinator,
        sunspec_coordinator=None,
        control=control,
        controller=None,
    )

    sensor = ModbusSetpointSensor(runtime, Entry())
    assert sensor._raw_state() == 70.0
    assert "Web-API" in sensor.extra_state_attributes["quelle"]
    assert sensor.extra_state_attributes["zuletzt_geschrieben"] == 68.0


async def test_setpoint_sensor_faellt_auf_den_geschriebenen_wert_zurueck():
    from types import SimpleNamespace

    from custom_components.steca_modbus.sensor import ModbusSetpointSensor

    class Entry:
        entry_id = "abc"
        title = "Steca"
        data = {"host": "192.0.2.10"}

    runtime = SimpleNamespace(
        coordinator=SimpleNamespace(data={}, api=SimpleNamespace(device_info={})),
        sunspec_coordinator=None,
        control=SimpleNamespace(current_setpoint_pct=68.0),
        controller=None,
    )

    sensor = ModbusSetpointSensor(runtime, Entry())
    assert sensor._raw_state() == 68.0
    assert "zuletzt geschrieben" in sensor.extra_state_attributes["quelle"]
