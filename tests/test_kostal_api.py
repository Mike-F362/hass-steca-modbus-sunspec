"""Tests for the pykoplenti wrapper (no real inverter involved).

The REAL_PROCESS_DATA fixture is the actual module structure of the user's
device, taken from the diagnostics of the official
"Kostal Plenticore"-Integration
(Diagnosedaten/config_entry-kostal_plenticore-*.json ->
 data.client.available_process_data).

It is the regression guard for the bug where
sensor.*_wr_ausgangsleistung_ac dauerhaft "unbekannt" blieb: `InvOut_P`
exists ONLY in `devices:local:ac`, not in `devices:local`.
"""

from unittest.mock import AsyncMock, MagicMock

from custom_components.steca_modbus.kostal_api import (
    AC_POWER_CANDIDATES,
    MODULE_AC,
    MODULE_EVENT,
    MODULE_LOCAL,
    KostalApiReader,
    qualify,
    split_qualified,
)

# -- Real device structure taken from the diagnostics ------------------------
REAL_PROCESS_DATA = {
    "_virt_": [
        "Statistic:EnergyGrid:Day",
        "Statistic:EnergyGrid:Month",
        "Statistic:EnergyGrid:Total",
        "Statistic:EnergyGrid:Year",
        "pv_P",
    ],
    "devices:local": [
        "Bat2Grid_P",
        "Dc_P",
        "DigitalIn",
        "EM_State",
        "Grid2Bat_P",
        "Grid_L1_I",
        "Grid_L1_P",
        "Grid_L2_I",
        "Grid_L2_P",
        "Grid_L3_I",
        "Grid_L3_P",
        "Grid_P",
        "Grid_Q",
        "Grid_S",
        "HomeBat_P",
        "HomeGrid_P",
        "HomeOwn_P",
        "HomePv_P",
        "Home_P",
        "Inverter:State",
        "Iso_R",
        "LimitEvuAbs",
        "LimitEvuRel",
        "PV2Bat_P",
        "WorkTime",
    ],
    "devices:local:ac": [
        "CosPhi",
        "Frequency",
        "InvIn_P",
        "InvOut_P",
        "L1_I",
        "L1_P",
        "L1_U",
        "L2_I",
        "L2_P",
        "L2_U",
        "L3_I",
        "L3_P",
        "L3_U",
        "P",
        "Q",
        "ResidualCDc_I",
        "S",
    ],
    "devices:local:pv1": [
        "I",
        "P",
        "U",
    ],
    "devices:local:pv2": [
        "I",
        "P",
        "U",
    ],
    "scb:event": [
        "ErrMc",
        "ErrSFH",
        "Event:ActiveErrorCnt",
        "Event:ActiveWarningCnt",
    ],
    "scb:export": [
        "PortalConActive",
    ],
    "scb:statistic:EnergyFlow": [
        "Statistic:Autarky:Day",
        "Statistic:Autarky:Month",
        "Statistic:Autarky:Total",
        "Statistic:Autarky:Year",
        "Statistic:CO2Saving:Day",
        "Statistic:CO2Saving:Month",
        "Statistic:CO2Saving:Total",
        "Statistic:CO2Saving:Year",
        "Statistic:EnergyChargeGrid:Day",
        "Statistic:EnergyChargeGrid:Month",
        "Statistic:EnergyChargeGrid:Total",
        "Statistic:EnergyChargeGrid:Year",
        "Statistic:EnergyChargeInvIn:Day",
        "Statistic:EnergyChargeInvIn:Month",
        "Statistic:EnergyChargeInvIn:Total",
        "Statistic:EnergyChargeInvIn:Year",
        "Statistic:EnergyChargePv:Day",
        "Statistic:EnergyChargePv:Month",
        "Statistic:EnergyChargePv:Total",
        "Statistic:EnergyChargePv:Year",
        "Statistic:EnergyDischarge:Day",
        "Statistic:EnergyDischarge:Month",
        "Statistic:EnergyDischarge:Total",
        "Statistic:EnergyDischarge:Year",
        "Statistic:EnergyDischargeGrid:Day",
        "Statistic:EnergyDischargeGrid:Month",
        "Statistic:EnergyDischargeGrid:Total",
        "Statistic:EnergyDischargeGrid:Year",
        "Statistic:EnergyHome:Day",
        "Statistic:EnergyHome:Month",
        "Statistic:EnergyHome:Total",
        "Statistic:EnergyHome:Year",
        "Statistic:EnergyHomeBat:Day",
        "Statistic:EnergyHomeBat:Month",
        "Statistic:EnergyHomeBat:Total",
        "Statistic:EnergyHomeBat:Year",
        "Statistic:EnergyHomeGrid:Day",
        "Statistic:EnergyHomeGrid:Month",
        "Statistic:EnergyHomeGrid:Total",
        "Statistic:EnergyHomeGrid:Year",
        "Statistic:EnergyHomeOwn:Total",
        "Statistic:EnergyHomePv:Day",
        "Statistic:EnergyHomePv:Month",
        "Statistic:EnergyHomePv:Total",
        "Statistic:EnergyHomePv:Year",
        "Statistic:EnergyPv1:Day",
        "Statistic:EnergyPv1:Month",
        "Statistic:EnergyPv1:Total",
        "Statistic:EnergyPv1:Year",
        "Statistic:EnergyPv2:Day",
        "Statistic:EnergyPv2:Month",
        "Statistic:EnergyPv2:Total",
        "Statistic:EnergyPv2:Year",
        "Statistic:EnergyPv3:Day",
        "Statistic:EnergyPv3:Month",
        "Statistic:EnergyPv3:Total",
        "Statistic:EnergyPv3:Year",
        "Statistic:OwnConsumptionRate:Day",
        "Statistic:OwnConsumptionRate:Month",
        "Statistic:OwnConsumptionRate:Total",
        "Statistic:OwnConsumptionRate:Year",
        "Statistic:Yield:Day",
        "Statistic:Yield:Month",
        "Statistic:Yield:Total",
        "Statistic:Yield:Year",
    ],
    "scb:update": [
        "Update:Progress",
        "Update:Status",
        "Update:StatusTime",
        "Update:Version",
    ],
}


def _pd(value):
    m = MagicMock()
    m.value = value
    return m


def make_reader(process_data=None, nominal=None, override=None):
    """Reader mit Fake-Client.

    `process_data` ist ein Mapping {modul: [ids]} – so wie es
    client.get_process_data() liefert.
    """
    reader = KostalApiReader("192.0.2.10", "geheim", ac_power_id_override=override)
    client = MagicMock()
    client.get_me = AsyncMock()
    client.login = AsyncMock()
    client.get_version = AsyncMock(return_value=MagicMock(sw_version="01.29"))
    # get_process_data() takes NO argument and returns all modules
    client.get_process_data = AsyncMock(
        return_value=process_data if process_data is not None else {MODULE_LOCAL: []}
    )
    if nominal is None:
        client.get_setting_values = AsyncMock(side_effect=Exception("no such setting"))
    else:
        client.get_setting_values = AsyncMock(
            return_value={
                MODULE_LOCAL: {"Properties:InverterNominalPower": str(nominal)}
            }
        )
    reader._client = client
    reader._session = MagicMock(closed=False)
    return reader, client


# ── Hilfsfunktionen ──────────────────────────────────────────────────────────


def test_qualify_und_split_sind_invers():
    assert qualify("devices:local:ac", "P") == "devices:local:ac/P"
    assert split_qualified("devices:local:ac/P") == ("devices:local:ac", "P")


def test_split_qualified_ohne_modul():
    assert split_qualified("InvOut_P") == (None, "InvOut_P")


def test_split_qualified_behaelt_doppelpunkte_in_der_id():
    """IDs such as "Inverter:State" must not be split at the colon."""
    assert split_qualified("devices:local/Inverter:State") == (
        "devices:local",
        "Inverter:State",
    )


# -- Core regression: real device --------------------------------------------


async def test_echtes_geraet_ac_power_wird_erkannt():
    """REGRESSION: AC power must be found on the real device.

    Previously only `devices:local` was searched -> nothing found ->
    sensor.*_wr_ausgangsleistung_ac blieb "unbekannt".
    """
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA)
    await reader.async_connect()

    assert reader._ac_power_module == MODULE_AC
    assert reader._ac_power_id == "P"
    assert reader.ac_power_source == "devices:local:ac/P"


def test_echtes_geraet_invout_p_liegt_nicht_in_devices_local():
    """Documents the root cause explicitly."""
    assert "InvOut_P" not in REAL_PROCESS_DATA["devices:local"]
    assert "InvOut_P" in REAL_PROCESS_DATA["devices:local:ac"]


def test_echtes_geraet_hat_keine_alten_kandidaten_in_devices_local():
    """This is exactly why the old detection failed."""
    alte_kandidaten = ["Inverter:P_AC", "InvOut_P", "AC_P", "P_AC"]
    assert not [c for c in alte_kandidaten if c in REAL_PROCESS_DATA["devices:local"]]


async def test_echtes_geraet_liefert_ac_power_wert():
    reader, client = make_reader(process_data=REAL_PROCESS_DATA)
    await reader.async_connect()

    async def fake_values(module_id, ids):
        werte = {
            MODULE_LOCAL: {
                "LimitEvuAbs": _pd(7049.0),
                "LimitEvuRel": _pd(100.0),
                "Grid_P": _pd(-1100.0),
                "Dc_P": _pd(1225.0),
            },
            MODULE_AC: {"P": _pd(1187.0)},
            MODULE_EVENT: {"ErrMc": _pd(0)},
        }
        return {
            module_id: {k: v for k, v in werte.get(module_id, {}).items() if k in ids}
        }

    client.get_process_data_values = AsyncMock(side_effect=fake_values)

    data = await reader.async_get_data()
    assert data["ac_power"] == 1187.0
    assert data["Dc_P"] == 1225.0
    assert data["Grid_P"] == -1100.0
    assert data["ErrMc"] == 0


async def test_ac_modul_wird_zusaetzlich_abgefragt():
    """The fetch must cover devices:local AND devices:local:ac."""
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA)
    await reader.async_connect()

    requested = reader._requested_by_module()

    # The base values for curtailment come first and are always included
    assert requested[MODULE_LOCAL][:4] == [
        "LimitEvuAbs",
        "LimitEvuRel",
        "Grid_P",
        "Dc_P",
    ]
    assert requested[MODULE_EVENT][0] == "ErrMc"
    # The detected AC power is fetched from its own module
    assert "P" in requested[MODULE_AC]


async def test_abruf_deckt_den_gesamten_sensorkatalog_ab():
    """Everything that has a sensor must also be requested."""
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA)
    await reader.async_connect()

    requested = reader._requested_by_module()
    for definition in reader.sensor_defs:
        assert definition.data_id in requested.get(definition.module_id, []), (
            f"{definition.key} is never requested"
        )


async def test_abruf_fragt_nichts_ab_was_das_geraet_nicht_hat():
    """No requests for modules/IDs that discovery did not report."""
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA)
    await reader.async_connect()

    requested = reader._requested_by_module()
    for module_id, ids in requested.items():
        verfuegbar = REAL_PROCESS_DATA.get(module_id, [])
        unbekannt = [i for i in ids if i not in verfuegbar]
        # Exception: the base values for curtailment are deliberately always
        # requested so a discovery hiccup cannot stall the controller.
        erlaubt = {"LimitEvuAbs", "LimitEvuRel", "Grid_P", "Dc_P", "ErrMc"}
        assert not (set(unbekannt) - erlaubt), (
            f"{module_id}: unerwartete IDs {unbekannt}"
        )


async def test_sensorkatalog_wird_auf_geraet_gefiltert():
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA)
    await reader.async_connect()

    keys = {d.key for d in reader.sensor_defs}
    # vorhanden laut Diagnosedaten
    assert "devices:local:ac/P" in keys
    assert "devices:local:pv1/P" in keys
    assert "scb:statistic:EnergyFlow/Statistic:Yield:Total" in keys
    assert "_virt_/pv_P" in keys
    # This device has neither PV3 nor a battery
    assert not any(k.startswith("devices:local:pv3/") for k in keys)
    assert not any(k.startswith("devices:local:battery/") for k in keys)


# ── Discovery allgemein ──────────────────────────────────────────────────────


async def test_get_process_data_wird_ohne_argument_aufgerufen():
    """Regression test: get_process_data() takes no module argument."""
    reader, client = make_reader(process_data={MODULE_AC: ["P"]})
    await reader.async_connect()
    client.get_process_data.assert_awaited_once_with()


async def test_erster_passender_kandidat_gewinnt():
    """devices:local:ac/P hat Vorrang vor devices:local:ac/InvOut_P."""
    reader, _ = make_reader(process_data={MODULE_AC: ["InvOut_P", "P"]})
    await reader.async_connect()
    assert (reader._ac_power_module, reader._ac_power_id) == AC_POWER_CANDIDATES[0]


async def test_invout_p_als_fallback_wenn_p_fehlt():
    reader, _ = make_reader(process_data={MODULE_AC: ["InvOut_P", "CosPhi"]})
    await reader.async_connect()
    assert reader.ac_power_source == "devices:local:ac/InvOut_P"


async def test_altlast_kandidat_in_devices_local():
    """Diverging firmware that does expose the ID in devices:local."""
    reader, _ = make_reader(process_data={MODULE_LOCAL: ["Grid_P", "Inverter:P_AC"]})
    await reader.async_connect()
    assert reader.ac_power_source == "devices:local/Inverter:P_AC"


async def test_keine_ac_id_kein_absturz():
    reader, _ = make_reader(process_data={MODULE_LOCAL: ["Grid_P"]})
    await reader.async_connect()
    assert reader._ac_power_id is None
    assert reader.ac_power_source is None


async def test_discovery_fehler_kein_absturz():
    reader, client = make_reader(process_data={MODULE_LOCAL: []})
    client.get_process_data = AsyncMock(side_effect=Exception("API weg"))
    await reader.async_connect()
    assert reader.ac_power_source is None
    assert reader.available_ids == []


# ── available_ids / Diagnose ────────────────────────────────────────────────


async def test_verfuegbare_ids_sind_modul_qualifiziert():
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA)
    await reader.async_connect()

    assert "devices:local:ac/P" in reader.available_ids
    assert "devices:local:ac/InvOut_P" in reader.available_ids
    assert "devices:local/Grid_P" in reader.available_ids
    # sorted and complete
    assert reader.available_ids == sorted(reader.available_ids)
    assert len(reader.available_ids) == sum(len(v) for v in REAL_PROCESS_DATA.values())


async def test_available_by_module_wird_gefuellt():
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA)
    await reader.async_connect()
    assert set(reader.available_by_module) == set(REAL_PROCESS_DATA)
    assert reader.available_by_module[MODULE_AC] == sorted(REAL_PROCESS_DATA[MODULE_AC])


# ── Manuelles Override ───────────────────────────────────────────────────────


async def test_override_voll_qualifiziert():
    reader, _ = make_reader(
        process_data=REAL_PROCESS_DATA, override="devices:local:ac/InvOut_P"
    )
    await reader.async_connect()
    assert reader.ac_power_source == "devices:local:ac/InvOut_P"


async def test_override_nur_id_findet_modul_selbst():
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA, override="InvOut_P")
    await reader.async_connect()
    assert reader.ac_power_source == "devices:local:ac/InvOut_P"


async def test_override_hat_vorrang_vor_autoerkennung():
    reader, _ = make_reader(
        process_data=REAL_PROCESS_DATA, override="devices:local:ac/L1_P"
    )
    await reader.async_connect()
    assert reader.ac_power_source == "devices:local:ac/L1_P"


async def test_override_unbekannt_bleibt_none():
    """An invalid override must NOT silently fall back to auto-detection."""
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA, override="Gibts:Nicht")
    await reader.async_connect()
    assert reader.ac_power_source is None


async def test_override_falsches_modul_bleibt_none():
    reader, _ = make_reader(
        process_data=REAL_PROCESS_DATA, override="devices:local/InvOut_P"
    )
    await reader.async_connect()
    assert reader.ac_power_source is None


async def test_leeres_override_wird_ignoriert():
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA, override="   ")
    await reader.async_connect()
    assert reader.ac_power_source == "devices:local:ac/P"


# ── Nennleistung ─────────────────────────────────────────────────────────────


async def test_nennleistung_wird_gelesen():
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA, nominal=7000)
    await reader.async_connect()
    assert reader.nominal_power_w == 7000.0


async def test_nennleistung_nicht_lesbar_bleibt_none():
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA, nominal=None)
    await reader.async_connect()
    assert reader.nominal_power_w is None


# ── Datenabruf ───────────────────────────────────────────────────────────────


async def test_get_data_ohne_ac_id_setzt_none():
    reader, client = make_reader(process_data={MODULE_LOCAL: ["Grid_P"]})
    await reader.async_connect()

    async def fake_values(module_id, ids):
        werte = {
            MODULE_LOCAL: {"Grid_P": _pd(-500.0)},
            MODULE_EVENT: {"ErrMc": _pd(5053)},
        }
        return {
            module_id: {k: v for k, v in werte.get(module_id, {}).items() if k in ids}
        }

    client.get_process_data_values = AsyncMock(side_effect=fake_values)

    data = await reader.async_get_data()
    assert data["ac_power"] is None
    assert data["ErrMc"] == 5053


async def test_get_data_fehlendes_prozessdatum_wird_none():
    reader, client = make_reader(process_data=REAL_PROCESS_DATA)
    await reader.async_connect()

    async def fake_values(module_id, ids):
        # The device does not report Dc_P
        werte = {
            MODULE_LOCAL: {"LimitEvuAbs": _pd(7049.0)},
            MODULE_AC: {"P": _pd(500.0)},
            MODULE_EVENT: {"ErrMc": _pd(0)},
        }
        return {
            module_id: {k: v for k, v in werte.get(module_id, {}).items() if k in ids}
        }

    client.get_process_data_values = AsyncMock(side_effect=fake_values)

    data = await reader.async_get_data()
    assert data["Dc_P"] is None
    assert data["ac_power"] == 500.0


async def test_get_data_meldet_sich_bei_fehler_neu_an():
    reader, client = make_reader(process_data=REAL_PROCESS_DATA)
    await reader.async_connect()

    calls = {"n": 0}

    async def flaky(module_id, ids):
        calls["n"] += 1
        if calls["n"] == 1:
            raise Exception("session abgelaufen")
        werte = {
            MODULE_LOCAL: {
                "LimitEvuAbs": _pd(1.0),
                "LimitEvuRel": _pd(2.0),
                "Grid_P": _pd(3.0),
                "Dc_P": _pd(4.0),
            },
            MODULE_AC: {"P": _pd(999.0)},
            MODULE_EVENT: {"ErrMc": _pd(0)},
        }
        return {
            module_id: {k: v for k, v in werte.get(module_id, {}).items() if k in ids}
        }

    client.get_process_data_values = AsyncMock(side_effect=flaky)

    data = await reader.async_get_data()
    client.login.assert_awaited()
    assert data["ac_power"] == 999.0


async def test_async_test_liefert_qualifizierte_id():
    reader, _ = make_reader(process_data=REAL_PROCESS_DATA, nominal=7000)
    info = await reader.async_test()
    assert info["ac_power_id"] == "devices:local:ac/P"
    assert info["nominal_power_w"] == 7000.0
    assert "devices:local:ac/InvOut_P" in info["available_ids"]
