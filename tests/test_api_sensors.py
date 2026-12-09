"""Tests for the web API sensor catalogue.

Checks that the catalogue is internally consistent and that it yields the
expected entities on the real device (the counterpart to the sensors the
official Kostal integration creates).
"""

import pytest

from custom_components.steca_modbus.api_sensors import (
    API_SENSOR_CATALOG,
    MODULE_AC,
    MODULE_EVENT,
    MODULE_LOCAL,
    MODULE_STAT,
    MODULE_VIRT,
    matching_definitions,
)
from custom_components.steca_modbus.combined_sensors import COVERED_API_KEYS
from custom_components.steca_modbus.sensor import _scale
from tests.test_kostal_api import REAL_PROCESS_DATA

VALID_DEVICE_CLASSES = {
    None,
    "power",
    "energy",
    "temperature",
    "frequency",
    "current",
    "voltage",
    "apparent_power",
    "reactive_power",
    "power_factor",
    "battery",
}
VALID_STATE_CLASSES = {None, "measurement", "total_increasing", "total"}


# -- Catalogue consistency ---------------------------------------------------


def test_keys_are_unique():
    keys = [d.key for d in API_SENSOR_CATALOG]
    duplicates = {k for k in keys if keys.count(k) > 1}
    assert not duplicates, f"duplicate keys: {sorted(duplicates)}"


def test_names_are_unique():
    names = [d.name for d in API_SENSOR_CATALOG]
    duplicates = {n for n in names if names.count(n) > 1}
    assert not duplicates, f"duplicate names: {sorted(duplicates)}"


@pytest.mark.parametrize("definition", API_SENSOR_CATALOG, ids=lambda d: d.key)
def test_device_and_state_class_are_valid(definition):
    assert definition.device_class in VALID_DEVICE_CLASSES
    assert definition.state_class in VALID_STATE_CLASSES


@pytest.mark.parametrize("definition", API_SENSOR_CATALOG, ids=lambda d: d.key)
def test_energy_sensors_are_consistent(definition):
    """Energy -> kWh, total_increasing and Wh conversion."""
    if definition.device_class != "energy":
        return
    assert definition.unit == "kWh"
    assert definition.state_class == "total_increasing"
    assert definition.factor == pytest.approx(0.001)


@pytest.mark.parametrize("definition", API_SENSOR_CATALOG, ids=lambda d: d.key)
def test_power_sensors_are_consistent(definition):
    if definition.device_class != "power":
        return
    assert definition.unit == "W"
    assert definition.state_class == "measurement"


def test_key_is_module_and_id_joined():
    d = next(
        d for d in API_SENSOR_CATALOG if d.data_id == "P" and d.module_id == MODULE_AC
    )
    assert d.key == "devices:local:ac/P"


# -- Behaviour on the real device --------------------------------------------


def test_catalogue_covers_most_of_the_real_device():
    matched = matching_definitions(REAL_PROCESS_DATA)
    available = sum(len(v) for v in REAL_PROCESS_DATA.values())
    # Not every process datum needs a sensor, but most of them should
    assert len(matched) > available * 0.85, (
        f"only {len(matched)} of {available} process data covered"
    )


def test_pv3_and_battery_are_absent_on_the_real_device():
    """The device has only two strings and no storage."""
    keys = {d.key for d in matching_definitions(REAL_PROCESS_DATA)}
    assert not any("pv3" in k for k in keys)
    assert not any("battery" in k for k in keys)


def test_sensors_visible_in_the_screenshot_exist():
    """Cross-check against the entities of the official Kostal integration."""
    keys = {d.key for d in matching_definitions(REAL_PROCESS_DATA)}
    expected = [
        f"{MODULE_AC}/P",  # AC Power
        f"{MODULE_LOCAL}/Dc_P",  # Solar Power
        f"{MODULE_LOCAL}/Grid_P",  # Grid Power
        f"{MODULE_LOCAL}/Inverter:State",  # Inverter State
        f"{MODULE_VIRT}/pv_P",  # Sum power of all PV DC
        "devices:local:pv1/P",
        "devices:local:pv1/U",
        "devices:local:pv1/I",
        "devices:local:pv2/P",
        "devices:local:pv2/U",
        "devices:local:pv2/I",
        f"{MODULE_STAT}/Statistic:EnergyPv1:Day",
        f"{MODULE_STAT}/Statistic:EnergyPv1:Total",
        f"{MODULE_STAT}/Statistic:EnergyPv2:Year",
        f"{MODULE_STAT}/Statistic:Yield:Day",
        f"{MODULE_STAT}/Statistic:Yield:Total",
        f"{MODULE_VIRT}/Statistic:EnergyGrid:Total",  # Energy to Grid
    ]
    missing = [k for k in expected if k not in keys]
    assert not missing, f"missing sensors: {missing}"


def test_core_set_is_enabled_and_the_rest_disabled():
    """Like the official integration: a few enabled, the rest opt-in."""
    matched = matching_definitions(REAL_PROCESS_DATA)
    enabled = [d for d in matched if d.enabled_default]
    assert 10 <= len(enabled) <= 40, (
        f"{len(enabled)} enabled sensors - the core set should stay manageable"
    )
    assert len(enabled) < len(matched), "there must be disabled ones as well"


def test_overlapping_values_are_marked_as_covered():
    """Combined sensors must not also show up as plain API sensors."""
    assert f"{MODULE_AC}/P" in COVERED_API_KEYS
    assert f"{MODULE_LOCAL}/Dc_P" in COVERED_API_KEYS
    assert "devices:local:pv1/U" in COVERED_API_KEYS
    # Statistics only exist in the web API -> not covered
    assert f"{MODULE_STAT}/Statistic:EnergyPv1:Day" not in COVERED_API_KEYS


def test_no_duplicate_entities_between_catalogue_and_combined():
    """After removing the combined sensors every quantity stays unique."""
    matched = matching_definitions(REAL_PROCESS_DATA)
    api_only = [d for d in matched if d.key not in COVERED_API_KEYS]
    keys = [d.key for d in api_only]
    assert len(keys) == len(set(keys))
    # AC power may only exist as a combined sensor now
    assert f"{MODULE_AC}/P" not in keys


# -- Whole-number sensors ------------------------------------------------------

WHOLE_NUMBER_KEYS = [
    f"{MODULE_EVENT}/ErrMc",
    f"{MODULE_EVENT}/ErrSFH",
    f"{MODULE_EVENT}/Event:ActiveErrorCnt",
    f"{MODULE_EVENT}/Event:ActiveWarningCnt",
]


@pytest.mark.parametrize("key", WHOLE_NUMBER_KEYS)
def test_codes_and_counters_have_no_decimal_places(key):
    """Error codes and counters are whole numbers, never "5053.0"."""
    definition = next(d for d in API_SENSOR_CATALOG if d.key == key)
    assert definition.precision == 0


@pytest.mark.parametrize(
    ("raw", "expected"), [(0, 0), (5053, 5053), (5053.0, 5053), ("3", "3")]
)
def test_scale_without_decimal_places_returns_an_int(raw, expected):
    value = _scale(raw, 1.0, 0)
    assert value == expected
    assert type(value) is type(expected)


def test_scale_with_decimal_places_keeps_a_float():
    assert _scale(1234, 0.001, 2) == 1.23
