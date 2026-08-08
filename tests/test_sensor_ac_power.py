"""Tests for the combined sensors (Modbus first, web API as fallback).

Covers in particular the "AC output power" sensor, which was permanently
"unknown" originally.
"""

from types import SimpleNamespace

import pytest

from custom_components.steca_modbus.combined_sensors import (
    COMBINED_SENSORS,
    COVERED_SUNSPEC_FIELDS,
)
from custom_components.steca_modbus.sensor import CombinedSensor

AC_POWER = next(d for d in COMBINED_SENSORS if d.key == "ac_power")
YIELD_TOTAL = next(d for d in COMBINED_SENSORS if d.key == "yield_total")
DC1_VOLTAGE = next(d for d in COMBINED_SENSORS if d.key == "dc1_voltage")


class FakeApi:
    def __init__(self, source="devices:local:ac/P"):
        self.device_info = {"sw_version": "01.29"}
        self.ac_power_source = source
        self.available_ids = ["devices:local:ac/P"]
        self.available_by_module = {"devices:local:ac": ["P"]}
        self.sensor_defs = []


class FakeApiCoordinator:
    def __init__(self, data, api=None):
        self.data = data
        self.api = api or FakeApi()
        self.current_setpoint_pct = 100.0
        self.regulation_enabled = True


class FakeSunSpecCoordinator:
    def __init__(self, data=None, common=None, models=None):
        self.data = data or {}
        self.common_info = common or {}
        self.reader = SimpleNamespace(models=models or {103: object(), 160: object()})


class FakeEntry:
    entry_id = "abc123"
    title = "Steca Wechselrichter"
    data = {"host": "192.0.2.10"}


def make_sensor(
    definition,
    *,
    api_data=None,
    sunspec_data=None,
    hat_sunspec=True,
    hat_api=True,
    api=None,
    common=None,
):
    runtime = SimpleNamespace(
        coordinator=FakeApiCoordinator(api_data, api),
        sunspec_coordinator=FakeSunSpecCoordinator(sunspec_data, common),
        controller=None,
    )
    return CombinedSensor(runtime, FakeEntry(), definition, hat_sunspec, hat_api)


# -- Priority logic ----------------------------------------------------------


def test_modbus_hat_vorrang_vor_web_api():
    """Core requirement: if both deliver, Modbus wins."""
    sensor = make_sensor(
        AC_POWER,
        api_data={"devices:local:ac/P": 3428.0},
        sunspec_data={103: {"W": 3400}},
    )
    assert sensor.native_value == 3400
    attrs = sensor.extra_state_attributes
    assert attrs["priority"] == "Modbus/SunSpec"
    assert "SunSpec" in attrs["source"]
    assert attrs["value_web_api"] == 3428.0


def test_web_api_faellt_ein_wenn_modbus_keinen_wert_hat():
    sensor = make_sensor(
        AC_POWER,
        api_data={"devices:local:ac/P": 3428.0},
        sunspec_data={103: {"W": None}},
    )
    assert sensor.native_value == 3428.0
    assert "Web API" in sensor.extra_state_attributes["source"]


def test_web_api_faellt_ein_wenn_sunspec_modell_fehlt():
    """Device without model 103 -> the web API is the only source."""
    sensor = make_sensor(
        AC_POWER,
        api_data={"devices:local:ac/P": 3428.0},
        sunspec_data={},
        hat_sunspec=False,
    )
    assert sensor.native_value == 3428.0


def test_ohne_web_api_bleibt_modbus():
    sensor = make_sensor(
        AC_POWER, api_data={}, sunspec_data={103: {"W": 2288}}, hat_api=False
    )
    assert sensor.native_value == 2288
    assert sensor.extra_state_attributes["value_web_api"] is None


def test_beide_quellen_leer_ergibt_none():
    sensor = make_sensor(AC_POWER, api_data={}, sunspec_data={})
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["source"] == "no source available"


def test_nullwatt_loest_keinen_fallback_aus():
    """0 W (night) is valid and must not be replaced by the web API."""
    sensor = make_sensor(
        AC_POWER,
        api_data={"devices:local:ac/P": 3428.0},
        sunspec_data={103: {"W": 0}},
    )
    assert sensor.native_value == 0
    assert "SunSpec" in sensor.extra_state_attributes["source"]


def test_leere_coordinator_daten_kein_absturz():
    sensor = make_sensor(AC_POWER, api_data=None, sunspec_data=None)
    assert sensor.native_value is None


# -- Unit normalisation ------------------------------------------------------


def test_gesamtertrag_beide_quellen_auf_kwh_normiert():
    """SunSpec reports Wh, so does the statistic - kWh is displayed."""
    sensor = make_sensor(
        YIELD_TOTAL,
        api_data={"scb:statistic:EnergyFlow/Statistic:Yield:Total": 28550800.0},
        sunspec_data={103: {"WH": 28550800}},
    )
    assert sensor.native_value == pytest.approx(28550.8)
    assert sensor.extra_state_attributes["value_web_api"] == pytest.approx(28550.8)
    assert sensor._attr_native_unit_of_measurement == "kWh"


def test_quellenwechsel_erzeugt_keinen_sprung():
    """Both sources must yield the same value after normalisation."""
    sensor_modbus = make_sensor(
        YIELD_TOTAL,
        api_data={"scb:statistic:EnergyFlow/Statistic:Yield:Total": 5394600.0},
        sunspec_data={103: {"WH": 5394600}},
    )
    sensor_api = make_sensor(
        YIELD_TOTAL,
        api_data={"scb:statistic:EnergyFlow/Statistic:Yield:Total": 5394600.0},
        sunspec_data={103: {"WH": None}},
    )
    assert sensor_modbus.native_value == sensor_api.native_value


# -- MPPT repeating blocks ---------------------------------------------------


def test_dc_string_liest_aus_dem_richtigen_tracker():
    sensor = make_sensor(
        DC1_VOLTAGE,
        api_data={"devices:local:pv1/U": 490.0},
        sunspec_data={160: {"_modules": [{"DCV": 488.0}, {"DCV": 543.0}]}},
    )
    # dc1 -> tracker index 0
    assert sensor.native_value == 488.0


def test_dc_string_faellt_zurueck_wenn_tracker_fehlt():
    sensor = make_sensor(
        DC1_VOLTAGE,
        api_data={"devices:local:pv1/U": 490.0},
        sunspec_data={160: {"_modules": []}},
    )
    assert sensor.native_value == 490.0


# -- Catalogue consistency ---------------------------------------------------


def test_jeder_kombinierte_sensor_hat_zwei_quellen():
    for d in COMBINED_SENSORS:
        assert d.sunspec_model is not None, f"{d.key}: no SunSpec source"
        assert d.sunspec_field, f"{d.key}: no SunSpec field"
        assert d.api_key, f"{d.key}: no web API key"


def test_schluessel_sind_eindeutig():
    keys = [d.key for d in COMBINED_SENSORS]
    assert len(keys) == len(set(keys))


def test_api_keys_sind_eindeutig():
    api_keys = [d.api_key for d in COMBINED_SENSORS]
    assert len(api_keys) == len(set(api_keys))


def test_belegte_sunspec_felder_werden_erfasst():
    """So the same values do not appear twice as plain SunSpec sensors."""
    assert "W" in COVERED_SUNSPEC_FIELDS[103]
    assert "Hz" in COVERED_SUNSPEC_FIELDS[103]
    assert "DCV" in COVERED_SUNSPEC_FIELDS[160]
    # Temperatures only exist in SunSpec -> must NOT be marked as covered
    assert "TmpCab" not in COVERED_SUNSPEC_FIELDS[103]


def test_unique_id_der_ac_leistung_ist_stabil():
    sensor = make_sensor(AC_POWER, api_data={}, sunspec_data={})
    assert sensor._attr_unique_id == "abc123_kombi_ac_power"


def test_geraeteinfo_nutzt_sunspec_common_block():
    sensor = make_sensor(
        AC_POWER,
        api_data={},
        sunspec_data={},
        common={"Mn": "Steca", "Md": "coolcept-flex 7013", "SN": "SN42"},
    )
    info = sensor._attr_device_info
    assert info["manufacturer"] == "Steca"
    assert info["model"] == "coolcept-flex 7013"
    assert info["serial_number"] == "SN42"
