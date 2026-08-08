"""Discovery results have to be cumulative.

The device does not advertise every process datum on every run. `ErrMc` in
particular only shows up in `scb:event` once an error has actually occurred.
Filtering the sensor catalogue against a single discovery run therefore made
the entity disappear, and `_prune_stale_entities` then removed it from the
registry for good - so a value that only appears occasionally could never
keep an entity.
"""
from unittest.mock import AsyncMock, MagicMock

from custom_components.steca_modbus.kostal_api import KostalApiReader, _by_module

MIT_ERRMC = {
    "devices:local": ["Dc_P", "Grid_P", "LimitEvuAbs", "LimitEvuRel"],
    "devices:local:ac": ["P"],
    "scb:event": ["ErrMc", "ErrSFH"],
}
OHNE_ERRMC = {
    "devices:local": ["Dc_P", "Grid_P", "LimitEvuAbs", "LimitEvuRel"],
    "devices:local:ac": ["P"],
    "scb:event": ["ErrSFH"],          # ErrMc missing this time
}


def make_reader(process_data, known_ids=None):
    reader = KostalApiReader("host", "pw", known_ids=known_ids)
    client = MagicMock()
    client.get_me = AsyncMock()
    client.login = AsyncMock()
    client.get_version = AsyncMock(return_value=MagicMock(sw_version="01.29"))
    client.get_process_data = AsyncMock(return_value=process_data)
    client.get_setting_values = AsyncMock(side_effect=Exception("no setting"))
    reader._client = client
    reader._session = MagicMock(closed=False)
    return reader


def keys(reader):
    return {d.key for d in reader.sensor_defs}


# ── Helper ───────────────────────────────────────────────────────────────────

def test_by_module_kehrt_die_qualifizierung_um():
    assert _by_module({"scb:event/ErrMc", "devices:local:ac/P"}) == {
        "scb:event": ["ErrMc"],
        "devices:local:ac": ["P"],
    }


def test_by_module_ignoriert_unqualifizierte_eintraege():
    assert _by_module({"ErrMc"}) == {}


# ── Cumulative discovery ────────────────────────────────────────────────────

async def test_errmc_bleibt_wenn_es_diesmal_fehlt():
    """REGRESSION: this is why the ErrMc sensor vanished."""
    reader = make_reader(OHNE_ERRMC, known_ids=["scb:event/ErrMc"])
    await reader.async_connect()
    assert "scb:event/ErrMc" in keys(reader)


async def test_neue_ids_werden_uebernommen():
    reader = make_reader(MIT_ERRMC, known_ids=["scb:event/ErrMc"])
    await reader.async_connect()
    assert "devices:local:ac/P" in keys(reader)
    assert "scb:event/ErrMc" in keys(reader)


async def test_known_ids_wachsen_ueber_laeufe():
    reader = make_reader(MIT_ERRMC)
    await reader.async_connect()
    assert "scb:event/ErrMc" in reader.known_ids

    # Second run without ErrMc must not shrink the set
    reader2 = make_reader(OHNE_ERRMC, known_ids=sorted(reader.known_ids))
    await reader2.async_connect()
    assert "scb:event/ErrMc" in reader2.known_ids


async def test_ohne_vorwissen_zaehlt_nur_der_aktuelle_lauf():
    reader = make_reader(OHNE_ERRMC)
    await reader.async_connect()
    assert "scb:event/ErrMc" not in keys(reader)
    assert "scb:event/ErrSFH" in keys(reader)


async def test_available_ids_zeigen_weiterhin_nur_den_aktuellen_lauf():
    """The diagnostic sensor must not claim the device reported something."""
    reader = make_reader(OHNE_ERRMC, known_ids=["scb:event/ErrMc"])
    await reader.async_connect()
    assert "scb:event/ErrMc" not in reader.available_ids
    assert "scb:event/ErrMc" in reader.known_ids
