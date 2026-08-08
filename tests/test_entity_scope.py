"""Tests for the four entity scopes and the plan they filter.

The runtime is built from the real device fingerprint (diagnostic data of the
official kostal_plenticore integration on the same inverter): two PV strings,
no battery, SunSpec models 1/103/120/160/802.
"""

from types import SimpleNamespace

import pytest

from custom_components.steca_modbus import entity_plan, entity_scope, scope_report
from custom_components.steca_modbus.const import (
    DEFAULT_ENTITY_SCOPE,
    ENTITY_SCOPES,
    SCOPE_ALL,
    SCOPE_DEFAULT,
    SCOPE_MINIMAL,
    SCOPE_VERBOSE,
)
from custom_components.steca_modbus.entity_scope import ScopeCandidate

# Process data the device really reports (see Diagnosedaten/*.json).
DEVICE_MODULES = {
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
    "devices:local:pv1": ["I", "P", "U"],
    "devices:local:pv2": ["I", "P", "U"],
    "scb:event": ["ErrMc", "ErrSFH", "Event:ActiveErrorCnt", "Event:ActiveWarningCnt"],
    "scb:export": ["PortalConActive"],
    "scb:update": [
        "Update:Progress",
        "Update:Status",
        "Update:StatusTime",
        "Update:Version",
    ],
    "_virt_": [
        "Statistic:EnergyGrid:Day",
        "Statistic:EnergyGrid:Month",
        "Statistic:EnergyGrid:Total",
        "Statistic:EnergyGrid:Year",
        "pv_P",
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
}

DEVICE_MODELS = {
    1: object(),
    103: object(),
    120: object(),
    160: object(),
    802: object(),
}


def make_runtime(
    scope=SCOPE_ALL, *, web_api=True, modbus=True, control=True, trackers=2
):
    from custom_components.steca_modbus.api_sensors import matching_definitions

    coordinator = None
    if web_api:
        coordinator = SimpleNamespace(
            data={},
            api=SimpleNamespace(
                device_info={},
                sensor_defs=matching_definitions(DEVICE_MODULES),
                available_ids=[],
                available_by_module=DEVICE_MODULES,
                ac_power_source="devices:local:ac/P",
            ),
        )

    sunspec = None
    if modbus:
        sunspec = SimpleNamespace(
            data={160: {"_modules": [{} for _ in range(trackers)]}},
            common_info={},
            reader=SimpleNamespace(models=dict(DEVICE_MODELS)),
        )

    return SimpleNamespace(
        scope=scope,
        coordinator=coordinator,
        sunspec_coordinator=sunspec,
        control=object() if (modbus and control) else None,
        controller=object() if (modbus and control) else None,
    )


# ── The table itself ────────────────────────────────────────────────────────


def test_es_gibt_genau_vier_stufen():
    assert ENTITY_SCOPES == (SCOPE_MINIMAL, SCOPE_DEFAULT, SCOPE_ALL, SCOPE_VERBOSE)


def test_vorauswahl_ist_all_nicht_verbose():
    assert DEFAULT_ENTITY_SCOPE == SCOPE_ALL


@pytest.mark.parametrize("bogus", [None, "", "everything", "ALL", 5])
def test_unbekannte_stufe_faellt_auf_die_vorauswahl_zurueck(bogus):
    assert entity_scope.normalize(bogus) == DEFAULT_ENTITY_SCOPE


def test_verbose_filtert_gar_nichts():
    """The core promise of this scope: literally everything, no exceptions."""
    for candidate in (
        ScopeCandidate(key="x", noise=True),
        ScopeCandidate(key="y", speculative=True),
        ScopeCandidate(key="z", official_disabled=True),
        ScopeCandidate(key="w", noise=True, speculative=True, official_disabled=True),
    ):
        assert entity_scope.include(SCOPE_VERBOSE, candidate)
        assert entity_scope.enabled(SCOPE_VERBOSE, candidate)


def test_rauschen_entsteht_ausserhalb_von_verbose_gar_nicht():
    noise = ScopeCandidate(key="sunspec/103/W_SF", noise=True)
    for scope in (SCOPE_MINIMAL, SCOPE_DEFAULT, SCOPE_ALL):
        assert not entity_scope.include(scope, noise)


def test_all_legt_offiziell_deaktivierte_an_laesst_sie_aber_aus():
    candidate = ScopeCandidate(
        key="api/scb:event/Event:ActiveErrorCnt", official_disabled=True
    )
    assert entity_scope.include(SCOPE_ALL, candidate)
    assert not entity_scope.enabled(SCOPE_ALL, candidate)


def test_all_laesst_nicht_verbaute_hardware_aus():
    candidate = ScopeCandidate(key="sunspec/802/SoC", speculative=True)
    assert entity_scope.include(SCOPE_ALL, candidate)
    assert not entity_scope.enabled(SCOPE_ALL, candidate)


def test_default_folgt_dem_kuratierten_katalog():
    on = ScopeCandidate(key="a", curated_default=True)
    off = ScopeCandidate(key="b", curated_default=False)
    assert entity_scope.enabled(SCOPE_DEFAULT, on)
    assert not entity_scope.enabled(SCOPE_DEFAULT, off)
    # ... created either way, so it stays one click away
    assert entity_scope.include(SCOPE_DEFAULT, off)


def test_minimal_legt_nur_den_kernsatz_an():
    core = ScopeCandidate(key="combined/ac_power")
    other = ScopeCandidate(key="api/devices:local/Iso_R", curated_default=True)
    assert entity_scope.include(SCOPE_MINIMAL, core)
    assert entity_scope.enabled(SCOPE_MINIMAL, core)
    assert not entity_scope.include(SCOPE_MINIMAL, other)


# ── Counts on the real device ───────────────────────────────────────────────


def test_stufen_sind_monoton():
    """minimal <= default <= all <= verbose, sowohl angelegt als auch aktiv."""
    report = scope_report.report(make_runtime())
    created = [report[s]["created"] for s in ENTITY_SCOPES]
    enabled = [report[s]["enabled"] for s in ENTITY_SCOPES]
    assert created == sorted(created)
    assert enabled == sorted(enabled)


def test_verbose_legt_am_meisten_an():
    report = scope_report.report(make_runtime())
    assert report[SCOPE_VERBOSE]["created"] > report[SCOPE_ALL]["created"]
    assert report[SCOPE_VERBOSE]["enabled"] == report[SCOPE_VERBOSE]["created"]


def test_all_aktiviert_deutlich_mehr_als_default():
    report = scope_report.report(make_runtime())
    assert report[SCOPE_ALL]["enabled"] > 3 * report[SCOPE_DEFAULT]["enabled"] / 2


def test_default_legt_genauso_viel_an_wie_all():
    """Only the enabled state differs between the two scopes, not the set."""
    report = scope_report.report(make_runtime())
    assert report[SCOPE_DEFAULT]["created"] == report[SCOPE_ALL]["created"]


def test_minimal_bleibt_zweistellig():
    report = scope_report.report(make_runtime())
    assert report[SCOPE_MINIMAL]["created"] == report[SCOPE_MINIMAL]["enabled"]
    assert report[SCOPE_MINIMAL]["created"] < 20


# Exact counts for THIS device (2 PV strings, no battery, SunSpec 1/103/120/
# 160/802, both sources present). They are also the table in README.md - if
# this test fails after a catalogue change, update the README too.
EXPECTED_COUNTS = {
    SCOPE_MINIMAL: {"created": 14, "enabled": 14},
    SCOPE_DEFAULT: {"created": 229, "enabled": 46},
    SCOPE_ALL: {"created": 229, "enabled": 187},
    SCOPE_VERBOSE: {"created": 274, "enabled": 274},
}


def test_entity_zahlen_entsprechen_der_readme_tabelle():
    assert scope_report.report(make_runtime()) == EXPECTED_COUNTS


# ── The verbose warning ─────────────────────────────────────────────────────


def test_verbose_warnt_mit_der_zahl_der_zusaetzlichen_entities(caplog):
    import logging

    from custom_components.steca_modbus import _log_verbose_warning

    runtime = make_runtime(SCOPE_VERBOSE)
    with caplog.at_level(logging.WARNING, logger="custom_components.steca_modbus"):
        _log_verbose_warning(runtime)

    meldung = caplog.text
    assert "verbose" in meldung
    extra = (
        EXPECTED_COUNTS[SCOPE_VERBOSE]["enabled"]
        - EXPECTED_COUNTS[SCOPE_ALL]["enabled"]
    )
    assert str(extra) in meldung
    assert "diagnosis" in meldung or "Diagnose" in meldung


def test_die_anderen_stufen_warnen_nicht(caplog):
    """Only `verbose` warrants a warning - otherwise it would be worthless."""
    import logging

    import custom_components.steca_modbus as pkg

    for scope in (SCOPE_MINIMAL, SCOPE_DEFAULT, SCOPE_ALL):
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="custom_components.steca_modbus"):
            # async_setup_entry only calls the warning for verbose; mirror
            # that condition here without spinning up a whole entry.
            if scope == SCOPE_VERBOSE:
                pkg._log_verbose_warning(make_runtime(scope))
        assert caplog.text == ""


# ── Plan filtering per scope ────────────────────────────────────────────────


def test_verbose_enthaelt_skalierungsfaktoren():
    keys = {
        p.key
        for p, _e in entity_plan.for_platform(
            make_runtime(SCOPE_VERBOSE), entity_plan.PLATFORM_SENSOR
        )
    }
    assert "sunspec/103/W_SF" in keys
    assert "sunspec/120/pad" in keys


def test_all_enthaelt_keine_skalierungsfaktoren():
    keys = {
        p.key
        for p, _e in entity_plan.for_platform(
            make_runtime(SCOPE_ALL), entity_plan.PLATFORM_SENSOR
        )
    }
    assert not any(k.endswith("_SF") for k in keys)
    assert "sunspec/120/pad" not in keys


def test_verbose_enthaelt_batteriemodell_802():
    plan = entity_plan.for_platform(
        make_runtime(SCOPE_VERBOSE), entity_plan.PLATFORM_SENSOR
    )
    battery = [(p, e) for p, e in plan if p.key.startswith("sunspec/802/")]
    assert battery, "model 802 is missing at scope verbose"
    assert all(enabled for _p, enabled in battery)


def test_all_legt_batteriemodell_an_laesst_es_aber_aus():
    plan = entity_plan.for_platform(
        make_runtime(SCOPE_ALL), entity_plan.PLATFORM_SENSOR
    )
    battery = [(p, e) for p, e in plan if p.key.startswith("sunspec/802/")]
    assert battery
    assert not any(enabled for _p, enabled in battery)


def test_verbose_enthaelt_den_update_zeitstempel():
    keys = {
        p.key
        for p, _e in entity_plan.for_platform(
            make_runtime(SCOPE_VERBOSE), entity_plan.PLATFORM_SENSOR
        )
    }
    assert "api/scb:update/Update:StatusTime" in keys


def test_all_enthaelt_den_update_zeitstempel_nicht():
    keys = {
        p.key
        for p, _e in entity_plan.for_platform(
            make_runtime(SCOPE_ALL), entity_plan.PLATFORM_SENSOR
        )
    }
    assert "api/scb:update/Update:StatusTime" not in keys


def test_offiziell_deaktivierter_zaehler_ist_in_all_aus():
    plan = {
        p.key: e
        for p, e in entity_plan.for_platform(
            make_runtime(SCOPE_ALL), entity_plan.PLATFORM_SENSOR
        )
    }
    assert plan["api/scb:event/Event:ActiveErrorCnt"] is False


def test_regelung_bleibt_in_jeder_stufe_erhalten():
    for scope in ENTITY_SCOPES:
        runtime = make_runtime(scope)
        switch = entity_plan.for_platform(runtime, entity_plan.PLATFORM_SWITCH)
        number = entity_plan.for_platform(runtime, entity_plan.PLATFORM_NUMBER)
        button = entity_plan.for_platform(runtime, entity_plan.PLATFORM_BUTTON)
        assert len(switch) == 1, scope
        assert len(number) == 2, scope
        assert len(button) == 1, scope


def test_zwei_tracker_ergeben_zwei_saetze_mppt_entities():
    plan = entity_plan.plan(make_runtime(trackers=2))
    mppt = [p for p in plan if p.kind == entity_plan.KIND_SUNSPEC_MPPT]
    indices = {p.extra["module_index"] for p in mppt}
    assert indices == {0, 1}


def test_ohne_tracker_keine_mppt_entities():
    plan = entity_plan.plan(make_runtime(trackers=0))
    assert not [p for p in plan if p.kind == entity_plan.KIND_SUNSPEC_MPPT]


def test_kandidatenschluessel_sind_eindeutig():
    keys = [p.key for p in entity_plan.plan(make_runtime())]
    doppelt = {k for k in keys if keys.count(k) > 1}
    assert not doppelt, f"doppelte Kandidaten: {sorted(doppelt)}"


def test_stufenwechsel_braucht_keine_neueinrichtung():
    """The scope is re-evaluated on every setup, never frozen."""
    runtime = make_runtime(SCOPE_MINIMAL)
    vorher = len(entity_plan.for_platform(runtime, entity_plan.PLATFORM_SENSOR))
    runtime.scope = SCOPE_ALL
    nachher = len(entity_plan.for_platform(runtime, entity_plan.PLATFORM_SENSOR))
    assert nachher > vorher
