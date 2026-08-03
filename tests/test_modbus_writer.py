"""Tests for the Modbus write path (no real hardware).

Covers the strategy probing added after the device rejected the plain FC6
write with exception_code 2 (ILLEGAL DATA ADDRESS):

    Register 40217=97 -> ExceptionResponse(dev_id=71, function_code=134,
                                           exception_code=2)

The writer now tries FC6, then FC16, then an atomic FC16 block write, and
remembers whichever the device accepted.
"""
from unittest.mock import AsyncMock, MagicMock

import pytest
from pymodbus.exceptions import ModbusException

from custom_components.steca_modbus.modbus_writer import (
    REG_WMAXLIMPCT,
    REG_WMAXLIMPCT_ENA,
    STRATEGY_FC6,
    STRATEGY_FC16,
    MAX_CONSECUTIVE_FAILURES,
    STRATEGY_FC16_BLOCK,
    ModbusWriter,
    WriteNotSupported,
)


def _result(is_error: bool):
    r = MagicMock()
    r.isError.return_value = is_error
    return r


def make_writer(fc6_ok: bool = True, fc16_ok: bool = True, block_ok: bool = True):
    """Writer with a fake client whose function codes can be toggled.

    `write_registers` serves both FC16 variants; a call with a single value
    is the "single" strategy, a longer list is the block write.
    """
    hub = MagicMock()

    async def write_register(address, value):
        return _result(not fc6_ok)

    async def write_registers(address, values):
        allowed = block_ok if len(values) > 1 else fc16_ok
        return _result(not allowed)

    hub.write_register = AsyncMock(side_effect=write_register)
    hub.write_registers = AsyncMock(side_effect=write_registers)
    hub.async_close = AsyncMock()
    hub.async_test = AsyncMock()

    w = ModbusWriter("192.0.2.10", 1502, 71, hub=hub)
    # Reader and writer share this hub in production - see modbus_hub.py.
    return w, hub


# ── Register addresses ───────────────────────────────────────────────────────

def test_register_adressen_sind_die_beobachteten():
    """Addresses of model 123 as located by the register scan on this device."""
    assert REG_WMAXLIMPCT == 40217
    assert REG_WMAXLIMPCT_ENA == 40221


async def test_register_koennen_aus_der_discovery_gesetzt_werden():
    # async because constructing AsyncModbusTcpClient needs a running loop
    w, _ = make_writer()
    w._strategy = STRATEGY_FC6
    w.set_registers(41000, 41004)
    assert w._reg_limit == 41000
    assert w._reg_enable == 41004
    # New addresses invalidate the previous probe result
    assert w.strategy is None
    assert w.write_supported


# ── FC6 path (device accepts the simple write) ──────────────────────────────

async def test_set_limit_schreibt_beide_register_in_richtiger_reihenfolge():
    w, client = make_writer()
    await w.set_limit(70)

    calls = client.write_register.await_args_list
    assert len(calls) == 2
    assert calls[0].args[0] == REG_WMAXLIMPCT
    assert calls[0].args[1] == 70
    assert calls[1].args[0] == REG_WMAXLIMPCT_ENA
    assert calls[1].args[1] == 1
    assert w.strategy == STRATEGY_FC6


async def test_disable_setzt_100_prozent_und_ena_null():
    w, client = make_writer()
    await w.disable()

    calls = client.write_register.await_args_list
    assert calls[0].args[1] == 100
    assert calls[1].args[1] == 0


async def test_werte_werden_geklemmt():
    w, client = make_writer()
    await w.set_limit(150)
    assert client.write_register.await_args_list[0].args[1] == 100

    client.write_register.reset_mock()
    await w.set_limit(-20)
    assert client.write_register.await_args_list[0].args[1] == 0


async def test_float_wird_gerundet():
    w, client = make_writer()
    await w.set_limit(84.6)
    assert client.write_register.await_args_list[0].args[1] == 85


async def test_unit_id_liegt_am_hub():
    """The unit id belongs to the shared connection, not to each call."""
    w, _ = make_writer()
    assert w._hub is not None
    assert w._unit_id == 71


# ── FC16 fallback (the case seen on this device) ────────────────────────────

async def test_fc16_wird_genutzt_wenn_fc6_abgelehnt_wird():
    """REGRESSION: FC6 -> exception 2, so FC16 must be tried."""
    w, client = make_writer(fc6_ok=False, fc16_ok=True)
    await w.set_limit(97)

    assert w.strategy == STRATEGY_FC16
    einzelwerte = [c.args[1] for c in client.write_registers.await_args_list]
    assert [97] in einzelwerte


async def test_strategie_wird_gemerkt_und_wiederverwendet():
    """After probing, the working function code is used directly."""
    w, client = make_writer(fc6_ok=False, fc16_ok=True)
    await w.set_limit(90)
    client.write_register.reset_mock()

    await w.set_limit(80)
    # FC6 is not tried again once FC16 is known to work
    client.write_register.assert_not_awaited()


async def test_blockschreiben_wenn_einzelregister_scheitern():
    w, client = make_writer(fc6_ok=False, fc16_ok=False, block_ok=True)
    await w.set_limit(70)

    assert w.strategy == STRATEGY_FC16_BLOCK
    laengen = [len(c.args[1]) for c in client.write_registers.await_args_list]
    assert max(laengen) > 1  # an actual block was written


async def test_blockschreiben_deckt_setpoint_bis_enable_ab():
    w, client = make_writer(fc6_ok=False, fc16_ok=False, block_ok=True)
    await w.set_limit(70)

    block_calls = [
        c for c in client.write_registers.await_args_list if len(c.args[1]) > 1
    ]
    assert block_calls
    call = block_calls[-1]
    assert call.args[0] == REG_WMAXLIMPCT
    werte = call.args[1]
    assert len(werte) == REG_WMAXLIMPCT_ENA - REG_WMAXLIMPCT + 1
    assert werte[0] == 70    # setpoint
    assert werte[-1] == 1    # enable


# ── Nothing works: permanent, not an endless retry ──────────────────────────

async def test_einzelner_fehlschlag_rastet_noch_nicht_ein():
    """A single rejection may be transient - do not disable curtailment yet.

    Latching immediately also silenced all further Modbus traffic, which made
    the actual rejection impossible to observe in a log.
    """
    w, _ = make_writer(fc6_ok=False, fc16_ok=False, block_ok=False)
    with pytest.raises(ModbusException) as exc:
        await w.set_limit(70)
    assert not isinstance(exc.value, WriteNotSupported)
    assert w.write_supported is True


async def test_wiederholte_fehlschlaege_ergeben_write_not_supported():
    w, _ = make_writer(fc6_ok=False, fc16_ok=False, block_ok=False)
    for _ in range(MAX_CONSECUTIVE_FAILURES - 1):
        with pytest.raises(ModbusException):
            await w.set_limit(70)
        assert w.write_supported is True

    with pytest.raises(WriteNotSupported):
        await w.set_limit(70)
    assert w.write_supported is False


async def test_fehlermeldung_nennt_den_exception_code():
    """The concrete Modbus exception code must reach the log."""
    w, client = make_writer(fc6_ok=False, fc16_ok=False, block_ok=False)

    fehler = MagicMock()
    fehler.isError.return_value = True
    fehler.exception_code = 2
    client.write_register = AsyncMock(return_value=fehler)
    client.write_registers = AsyncMock(return_value=fehler)

    with pytest.raises(ModbusException) as exc:
        await w.set_limit(70)
    assert "ILLEGAL DATA ADDRESS" in str(exc.value)
    assert any("exception 2" in a for a in w.last_attempts)


async def test_erfolg_setzt_den_fehlerzaehler_zurueck():
    w, _ = make_writer(fc6_ok=False, fc16_ok=False, block_ok=False)
    with pytest.raises(ModbusException):
        await w.set_limit(70)
    assert w._consecutive_failures == 1

    w2, _ = make_writer()
    await w2.set_limit(70)
    assert w2._consecutive_failures == 0


async def test_reset_hebt_die_dauersperre_auf():
    """The rediscover service / switching back on must allow a retry."""
    w, _ = make_writer(fc6_ok=False, fc16_ok=False, block_ok=False)
    for _ in range(MAX_CONSECUTIVE_FAILURES):
        with pytest.raises(ModbusException):
            await w.set_limit(70)
    assert w.write_supported is False

    w.reset()
    assert w.write_supported is True
    assert w.strategy is None


async def test_write_not_supported_ist_eine_modbus_exception():
    """Callers that catch ModbusException must keep working."""
    assert issubclass(WriteNotSupported, ModbusException)


async def test_nach_write_not_supported_wird_nicht_erneut_geschrieben():
    """Once latched, no further Modbus traffic is generated."""
    w, client = make_writer(fc6_ok=False, fc16_ok=False, block_ok=False)
    for _ in range(MAX_CONSECUTIVE_FAILURES):
        with pytest.raises(ModbusException):
            await w.set_limit(70)

    client.write_register.reset_mock()
    client.write_registers.reset_mock()
    with pytest.raises(WriteNotSupported):
        await w.set_limit(60)
    client.write_register.assert_not_awaited()
    client.write_registers.assert_not_awaited()


# ── Probe ────────────────────────────────────────────────────────────────────

async def test_probe_meldet_erfolg_und_veraendert_nichts():
    """The probe writes 100 % with the limitation off - harmless."""
    w, client = make_writer()
    assert await w.async_probe() is True

    calls = client.write_register.await_args_list
    assert calls[0].args[1] == 100   # unrestricted
    assert calls[1].args[1] == 0     # limitation off


async def test_probe_meldet_misserfolg_ohne_zu_werfen():
    w, _ = make_writer(fc6_ok=False, fc16_ok=False, block_ok=False)
    assert await w.async_probe() is False
