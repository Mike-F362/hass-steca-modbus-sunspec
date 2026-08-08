"""Regression tests for the enum ValueError.

Reported symptom:

    ValueError: Sensor sensor.steca_wechselrichter_tracker_status_tracker_2
    provides state value '0', which is not in the list of options provided

Cause: the decoder passed unmapped enum values through raw, while sensor.py
declares those points as `SensorDeviceClass.ENUM` with `options` taken from
the symbol table. In SunSpec, 0 on an enum16 means "not implemented".

These tests cover the whole path - decoder, sensor state, and the safety net
that catches any other state/device-class mismatch.
"""

from types import SimpleNamespace

import pytest

from custom_components.steca_modbus.modbus_reader import RAW_KEY, _decode_points
from custom_components.steca_modbus.sensor import (
    ApiSensor,
    SunSpecMpptSensor,
    SunSpecPointSensor,
)
from custom_components.steca_modbus.sunspec_models import (
    MODEL_103,
    MODEL_160,
    MODEL_802,
    SUNSPEC_MODELS,
    SunSpecPoint,
)

DC_ST = next(p for p in MODEL_160.repeating_points if p.key == "DCSt")
ST = next(p for p in MODEL_103.points if p.key == "St")


class FakeEntry:
    entry_id = "abc123"
    title = "Steca Wechselrichter"
    data = {"host": "192.0.2.10"}


def make_runtime(sunspec_data=None, api_data=None):
    return SimpleNamespace(
        scope="all",
        coordinator=SimpleNamespace(
            data=api_data or {},
            api=SimpleNamespace(device_info={}, sensor_defs=[]),
        ),
        sunspec_coordinator=SimpleNamespace(
            data=sunspec_data or {},
            common_info={},
            reader=SimpleNamespace(models={103: 1, 160: 1}),
        ),
        control=None,
        controller=None,
    )


# ── Decoder ─────────────────────────────────────────────────────────────────


def test_unbekannter_enum_wert_wird_none():
    """For enum16, 0 means "not implemented" and must not be passed through."""
    points = (SunSpecPoint("DCSt", 0, "enum16", symbols=dict(DC_ST.symbols)),)
    result, raw = _decode_points(points, [0])
    assert result["DCSt"] is None
    assert raw["DCSt"] == 0


def test_bekannter_enum_wert_wird_uebersetzt():
    points = (SunSpecPoint("DCSt", 0, "enum16", symbols=dict(DC_ST.symbols)),)
    result, _raw = _decode_points(points, [4])
    assert result["DCSt"] == "MPPT"


@pytest.mark.parametrize("value", [0, 42, 255, 999])
def test_kein_enum_zustand_ausserhalb_der_optionen(value):
    """For EVERY raw value: either a symbol or None."""
    points = (SunSpecPoint("St", 0, "enum16", symbols=dict(ST.symbols)),)
    result, _raw = _decode_points(points, [value])
    assert result["St"] is None or result["St"] in ST.symbols.values()


def test_raw_value_bleibt_im_raw_block_erhalten():
    """Diagnosis must stay possible - the register content is not lost."""
    points = (SunSpecPoint("DCSt", 0, "enum16", symbols=dict(DC_ST.symbols)),)
    result, _raw = _decode_points(points, [77])
    assert result[RAW_KEY]["DCSt"] == 77


def test_padding_ueberlebt_die_dekodierung():
    """Padding carries no value but must not break the block."""
    points = (SunSpecPoint("pad", 0, "pad"),)
    result, _raw = _decode_points(points, [0])
    assert result["pad"] is None


# ── Sensor state ────────────────────────────────────────────────────────────


def test_tracker_status_mit_null_liefert_none_statt_valueerror():
    """Der gemeldete Fehlerfall: Tracker 2 meldet 0."""
    runtime = make_runtime(
        sunspec_data={
            160: {
                "_modules": [
                    {"DCSt": "MPPT", RAW_KEY: {"DCSt": 4}},
                    {"DCSt": None, RAW_KEY: {"DCSt": 0}},
                ]
            }
        }
    )
    sensor = SunSpecMpptSensor(
        runtime, FakeEntry(), DC_ST, 1, diagnostic=True, enabled=True
    )
    assert sensor.native_value is None
    assert sensor.native_value not in ("0", 0)
    assert sensor.extra_state_attributes["raw_value"] == 0


def test_tracker_status_mit_gueltigem_wert_bleibt_gueltig():
    runtime = make_runtime(
        sunspec_data={160: {"_modules": [{"DCSt": "MPPT", RAW_KEY: {"DCSt": 4}}]}}
    )
    sensor = SunSpecMpptSensor(
        runtime, FakeEntry(), DC_ST, 0, diagnostic=True, enabled=True
    )
    assert sensor.native_value == "MPPT"
    assert sensor.native_value in sensor._attr_options


def test_betriebsstatus_modell_103_verhaelt_sich_gleich():
    runtime = make_runtime(sunspec_data={103: {"St": None, RAW_KEY: {"St": 0}}})
    sensor = SunSpecPointSensor(
        runtime, FakeEntry(), 103, ST, diagnostic=True, enabled=True
    )
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["raw_value"] == 0


def test_enum_sensor_faengt_auch_einen_durchgereichten_raw_value_ab():
    """Second line of defence: even a numeric value in the coordinator is safe."""
    runtime = make_runtime(sunspec_data={103: {"St": 0}})
    sensor = SunSpecPointSensor(
        runtime, FakeEntry(), 103, ST, diagnostic=True, enabled=True
    )
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["raw_value"] == 0


# ── Every enum point in the catalogue ───────────────────────────────────────


def _all_enum_points():
    for model_id, model in SUNSPEC_MODELS.items():
        for point in model.points:
            if point.symbols:
                yield model_id, point, None
        for _index, point in enumerate(model.repeating_points):
            if point.symbols:
                yield model_id, point, 0


@pytest.mark.parametrize(
    "model_id,point,module_index",
    list(_all_enum_points()),
    ids=lambda v: getattr(v, "key", str(v)),
)
def test_jeder_enum_punkt_vertraegt_null(model_id, point, module_index):
    """Including the registers that only become visible at scope "verbose"."""
    decoded, _raw = _decode_points(
        (SunSpecPoint(point.key, 0, "enum16", symbols=dict(point.symbols)),), [0]
    )
    options = sorted(set(point.symbols.values()))
    assert decoded[point.key] is None or decoded[point.key] in options


def test_alle_enum_punkte_haben_eindeutige_symbolnamen():
    """`options` is built via set() - duplicate names would be a bug."""
    for _model_id, point, _idx in _all_enum_points():
        namen = list(point.symbols.values())
        assert len(namen) == len(set(namen)), f"{point.key}: doppelte Symbolnamen"


# ── Web API sensors: strings and numeric device classes ─────────────────────


def _api_def(**kw):
    from custom_components.steca_modbus.api_sensors import ApiSensorDef

    base = {"module_id": "devices:local", "data_id": "Inverter:State", "name": "Status"}
    base.update(kw)
    return ApiSensorDef(**base)


def test_web_api_statuswert_ohne_device_class_bleibt_string():
    definition = _api_def()
    runtime = make_runtime(api_data={"devices:local/Inverter:State": "Feed in"})
    sensor = ApiSensor(runtime, FakeEntry(), definition)
    assert sensor.native_value == "Feed in"


def test_web_api_numerische_device_class_verkraftet_string():
    """A text value on device_class=power would otherwise break HA."""
    definition = _api_def(
        data_id="Home_P",
        name="Hausverbrauch",
        unit="W",
        device_class="power",
        state_class="measurement",
    )
    runtime = make_runtime(api_data={"devices:local/Home_P": "no idea"})
    sensor = ApiSensor(runtime, FakeEntry(), definition)
    assert sensor.native_value is None
    assert sensor.extra_state_attributes["raw_value"] == "no idea"


def test_web_api_numerischer_string_wird_zur_zahl():
    definition = _api_def(
        data_id="Home_P",
        name="Hausverbrauch",
        unit="W",
        device_class="power",
        state_class="measurement",
    )
    runtime = make_runtime(api_data={"devices:local/Home_P": "1234.5"})
    sensor = ApiSensor(runtime, FakeEntry(), definition)
    assert sensor.native_value == pytest.approx(1234.5)
    assert "raw_value" not in sensor.extra_state_attributes


def test_update_status_bleibt_unangetastet():
    """`Update:Status` has neither device_class nor options - nothing to check."""
    definition = _api_def(
        module_id="scb:update", data_id="Update:Status", name="Update"
    )
    runtime = make_runtime(api_data={"scb:update/Update:Status": 4})
    sensor = ApiSensor(runtime, FakeEntry(), definition)
    assert sensor.native_value == 4


def test_kein_sunspec_punkt_kombiniert_enum_mit_einheit():
    """device_class=ENUM tolerates neither a unit nor a state_class."""
    for _model_id, model in SUNSPEC_MODELS.items():
        for point in list(model.points) + list(model.repeating_points):
            if point.symbols:
                assert point.unit is None, f"{point.key}: Enum mit Einheit"
                assert point.device_class is None, f"{point.key}: Enum mit device_class"


def test_battery_enums_aus_modell_802_sind_abgedeckt():
    """Model 802 only becomes visible at "verbose"/"all" - checked here upfront."""
    enum_keys = {p.key for p in MODEL_802.points if p.symbols}
    assert {
        "ChaSt",
        "State",
        "Typ",
        "LocRemCtl",
        "ReqInvState",
        "SetOp",
        "SetInvState",
    } <= enum_keys
    for point in MODEL_802.points:
        if not point.symbols:
            continue
        decoded, _raw = _decode_points(
            (SunSpecPoint(point.key, 0, "enum16", symbols=dict(point.symbols)),), [0]
        )
        assert (
            decoded[point.key] is None or decoded[point.key] in point.symbols.values()
        )
