"""Tests der Modbus-Schreibsequenz (ohne echte Hardware).

Prüft, dass exakt die vom Wireshark-Trace bestätigte Reihenfolge geschrieben
wird: erst WMaxLimPct (40217), dann WMaxLimPct_Ena (40221).
"""
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.steca_modbus.modbus_writer import (
    REG_WMAXLIMPCT,
    REG_WMAXLIMPCT_ENA,
    ModbusWriter,
)


def make_writer():
    w = ModbusWriter("192.0.2.10", 1502, 71)
    fake_client = MagicMock()
    fake_client.connected = True
    ok = MagicMock()
    ok.isError.return_value = False
    fake_client.write_register = AsyncMock(return_value=ok)
    fake_client.connect = AsyncMock()
    w._client = fake_client
    return w, fake_client


def test_register_adressen_stimmen_mit_trace():
    """Vom Solarwatt Energy Manager bestätigte Adressen."""
    assert REG_WMAXLIMPCT == 40217
    assert REG_WMAXLIMPCT_ENA == 40221


@pytest.mark.asyncio
async def test_set_limit_schreibt_beide_register_in_richtiger_reihenfolge():
    w, client = make_writer()
    await w.set_limit(70)

    calls = client.write_register.await_args_list
    assert len(calls) == 2
    assert calls[0].kwargs["address"] == REG_WMAXLIMPCT
    assert calls[0].kwargs["value"] == 70
    assert calls[1].kwargs["address"] == REG_WMAXLIMPCT_ENA
    assert calls[1].kwargs["value"] == 1


@pytest.mark.asyncio
async def test_disable_setzt_100_prozent_und_ena_null():
    w, client = make_writer()
    await w.disable()

    calls = client.write_register.await_args_list
    assert calls[0].kwargs["address"] == REG_WMAXLIMPCT
    assert calls[0].kwargs["value"] == 100
    assert calls[1].kwargs["address"] == REG_WMAXLIMPCT_ENA
    assert calls[1].kwargs["value"] == 0


@pytest.mark.asyncio
async def test_werte_werden_geklemmt():
    w, client = make_writer()
    await w.set_limit(150)
    assert client.write_register.await_args_list[0].kwargs["value"] == 100

    client.write_register.reset_mock()
    await w.set_limit(-20)
    assert client.write_register.await_args_list[0].kwargs["value"] == 0


@pytest.mark.asyncio
async def test_float_wird_gerundet():
    w, client = make_writer()
    await w.set_limit(84.6)
    assert client.write_register.await_args_list[0].kwargs["value"] == 85


@pytest.mark.asyncio
async def test_unit_id_wird_uebergeben():
    w, client = make_writer()
    await w.set_limit(50)
    assert client.write_register.await_args_list[0].kwargs["device_id"] == 71


@pytest.mark.asyncio
async def test_fehler_wird_als_exception_gemeldet():
    from pymodbus.exceptions import ModbusException

    w, client = make_writer()
    err = MagicMock()
    err.isError.return_value = True
    client.write_register = AsyncMock(return_value=err)

    with pytest.raises(ModbusException):
        await w.set_limit(70)
