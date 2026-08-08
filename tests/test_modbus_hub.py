"""Tests for the shared Modbus connection.

Reason this exists: curtailment writes failed with

    Register 40217=97 -> ExceptionResponse(dev_id=71, function_code=134,
                                           exception_code=2)

while the identical write from a Home Assistant automation succeeded:

    action: modbus.write_register
    data: {hub: steca_1502, slave: 71, address: 40217, value: 97}

Same address, same unit id, same function code. The difference was that this
integration opened a second Modbus session (one client in SunSpecReader, one
in ModbusWriter) while HA's own hub keeps a single client behind a single
lock. These tests pin the single-connection design so it cannot regress.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.steca_modbus.modbus_hub import (
    DEFAULT_RETRIES,
    DEFAULT_TIMEOUT,
    ModbusHub,
)
from custom_components.steca_modbus.modbus_reader import SunSpecReader
from custom_components.steca_modbus.modbus_writer import ModbusWriter


def make_hub():
    hub = ModbusHub("192.0.2.10", 1502, 71)
    client = MagicMock()
    client.connected = True
    client.connect = AsyncMock(return_value=True)

    ok = MagicMock()
    ok.isError.return_value = False
    ok.registers = [1, 2, 3]
    client.read_holding_registers = AsyncMock(return_value=ok)
    client.write_register = AsyncMock(return_value=ok)
    client.write_registers = AsyncMock(return_value=ok)
    hub._client = client
    return hub, client


# ── One connection for both directions ──────────────────────────────────────


async def test_reader_und_writer_teilen_eine_verbindung():
    """REGRESSION: two clients meant two sessions and rejected writes."""
    hub, _ = make_hub()
    reader = SunSpecReader("192.0.2.10", 1502, 71, hub=hub)
    writer = ModbusWriter("192.0.2.10", 1502, 71, hub=hub)

    assert reader.hub is hub
    assert writer.hub is hub
    assert reader.hub is writer.hub


async def test_ohne_uebergebenen_hub_wird_einer_erzeugt():
    """Standalone use still works - it just gets its own connection."""
    reader = SunSpecReader("192.0.2.10", 1502, 71)
    assert reader.hub is not None
    assert reader.hub.unit_id == 71


async def test_setup_baut_genau_eine_verbindung_auf(monkeypatch):
    """_async_setup_modbus must not construct more than one hub."""
    import custom_components.steca_modbus as pkg

    created = []
    hub = AsyncMock()

    def fake_hub(**kwargs):
        created.append(kwargs)
        return hub

    writer = AsyncMock()
    reader = AsyncMock()
    reader.models = {}
    reader.async_discover = AsyncMock(return_value={})

    monkeypatch.setattr(pkg, "ModbusHub", fake_hub)
    monkeypatch.setattr(pkg, "ModbusWriter", lambda **kw: writer)
    monkeypatch.setattr(pkg, "SunSpecReader", lambda **kw: reader)

    await pkg._async_setup_modbus(
        object(), {"host": "192.0.2.10", "port": 1502, "unit_id": 71}, 10
    )
    assert len(created) == 1, f"expected one hub, got {len(created)}"


# ── Connection parameters match HA's own hub ────────────────────────────────


async def test_timeout_und_retries_wie_bei_home_assistant():
    assert DEFAULT_TIMEOUT == 5
    assert DEFAULT_RETRIES == 3


async def test_unit_id_wird_an_jeden_aufruf_gehaengt():
    hub, client = make_hub()

    await hub.read_holding_registers(40000, 2)
    assert client.read_holding_registers.await_args.kwargs["device_id"] == 71

    await hub.write_register(40217, 97)
    assert client.write_register.await_args.kwargs["device_id"] == 71

    await hub.write_registers(40217, [97])
    assert client.write_registers.await_args.kwargs["device_id"] == 71


async def test_schreibaufruf_entspricht_dem_von_home_assistant():
    """HA calls write_register(address, value=..., device_id=...)."""
    hub, client = make_hub()
    await hub.write_register(40217, 97)

    call = client.write_register.await_args
    assert call.args[0] == 40217
    assert call.kwargs["value"] == 97
    assert call.kwargs["device_id"] == 71


# ── Serialisation ────────────────────────────────────────────────────────────


async def test_zugriffe_werden_serialisiert():
    """Reads and writes must not interleave on the same socket."""
    import asyncio

    hub, client = make_hub()
    laufend = 0
    max_gleichzeitig = 0

    async def langsam(*args, **kwargs):
        nonlocal laufend, max_gleichzeitig
        laufend += 1
        max_gleichzeitig = max(max_gleichzeitig, laufend)
        await asyncio.sleep(0)
        laufend -= 1
        r = MagicMock()
        r.isError.return_value = False
        r.registers = [0]
        return r

    client.read_holding_registers = AsyncMock(side_effect=langsam)
    client.write_register = AsyncMock(side_effect=langsam)

    await asyncio.gather(
        hub.read_holding_registers(40000, 2),
        hub.write_register(40217, 97),
        hub.read_holding_registers(40100, 2),
    )
    assert max_gleichzeitig == 1


# ── Error handling ───────────────────────────────────────────────────────────


async def test_lesefehler_ergibt_none():
    hub, client = make_hub()
    err = MagicMock()
    err.isError.return_value = True
    client.read_holding_registers = AsyncMock(return_value=err)

    assert await hub.read_holding_registers(40217, 1) is None


async def test_schreibfehler_wird_durchgereicht_nicht_verschluckt():
    """The writer inspects the result itself to pick its strategy."""
    hub, client = make_hub()
    err = MagicMock()
    err.isError.return_value = True
    client.write_register = AsyncMock(return_value=err)

    result = await hub.write_register(40217, 97)
    assert result.isError() is True


async def test_nicht_verbunden_wirft_connection_error():
    hub, client = make_hub()
    client.connected = False
    client.connect = AsyncMock(return_value=False)

    with pytest.raises(ConnectionError):
        await hub.async_connect()
