"""Tests for the fully dynamic setup: each source optional, plus rediscovery.

Covered:
* only Modbus, only web API, both, neither
* write entities exist exactly when Modbus does - never as "unavailable"
* entities without a source are not created at all
* the config flow probes both sources and refuses only when both fail
* rediscovery reloads and the registry cleanup drops vanished entities
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.steca_modbus import (
    StecaRuntimeData,
    _prune_stale_entities,
    entity_plan,
    platforms_for,
)
from custom_components.steca_modbus.const import (
    BASE_PLATFORMS,
    SCOPE_ALL,
    WRITE_PLATFORMS,
)
from tests.test_entity_scope import DEVICE_MODULES, make_runtime


# ── Platform selection ──────────────────────────────────────────────────────

def test_ohne_modbus_keine_schreib_plattformen():
    platforms = platforms_for(has_modbus=False)
    assert set(platforms) == set(BASE_PLATFORMS)
    for platform in WRITE_PLATFORMS:
        assert platform not in platforms


def test_mit_modbus_kommen_die_schreib_plattformen_dazu():
    platforms = platforms_for(has_modbus=True)
    for platform in BASE_PLATFORMS + WRITE_PLATFORMS:
        assert platform in platforms


# ── Only one source ─────────────────────────────────────────────────────────

def test_nur_modbus_liefert_sunspec_und_regelung():
    runtime = make_runtime(SCOPE_ALL, web_api=False)
    plan = entity_plan.plan(runtime)
    kinds = {p.kind for p in plan}
    assert entity_plan.KIND_SUNSPEC in kinds
    assert entity_plan.KIND_API not in kinds
    assert entity_plan.for_platform(runtime, entity_plan.PLATFORM_SWITCH)
    assert entity_plan.for_platform(runtime, entity_plan.PLATFORM_NUMBER)


def test_nur_modbus_legt_keinen_prozessdaten_diagnosesensor_an():
    """Der Sensor listet Web-API-IDs - ohne Web-API wäre er sinnlos."""
    keys = {p.key for p in entity_plan.plan(make_runtime(web_api=False))}
    assert "control/available_ids" not in keys


def test_nur_web_api_liefert_statistiken_ohne_schreib_entities():
    runtime = make_runtime(SCOPE_ALL, modbus=False)
    plan = entity_plan.plan(runtime)
    kinds = {p.kind for p in plan}
    assert entity_plan.KIND_API in kinds
    assert entity_plan.KIND_SUNSPEC not in kinds
    assert entity_plan.KIND_SUNSPEC_MPPT not in kinds
    # No write path -> no switch, no numbers, and none of the control sensors
    assert entity_plan.for_platform(runtime, entity_plan.PLATFORM_SWITCH) == []
    assert entity_plan.for_platform(runtime, entity_plan.PLATFORM_NUMBER) == []
    keys = {p.key for p in plan}
    assert "control/modbus_setpoint" not in keys
    assert "control/regulation_status" not in keys


def test_nur_web_api_behaelt_die_kombinierten_sensoren():
    """Kombinierte Werte müssen aus der verbleibenden Quelle kommen."""
    runtime = make_runtime(SCOPE_ALL, modbus=False)
    combined = [
        p for p in entity_plan.plan(runtime) if p.kind == entity_plan.KIND_COMBINED
    ]
    assert combined
    assert all(p.extra["has_api"] for p in combined)
    assert not any(p.extra["has_sunspec"] for p in combined)


def test_rediscover_button_gibt_es_auch_ohne_modbus():
    runtime = make_runtime(SCOPE_ALL, modbus=False)
    assert len(entity_plan.for_platform(runtime, entity_plan.PLATFORM_BUTTON)) == 1


def test_ohne_quellen_bleibt_der_plan_leer_bis_auf_den_button():
    runtime = make_runtime(SCOPE_ALL, web_api=False, modbus=False)
    plan = entity_plan.plan(runtime)
    assert [p.key for p in plan] == ["control/rediscover"]


# ── Nothing is created that has no source ───────────────────────────────────

def test_keine_entity_ohne_quelle():
    """Kein 'unavailable'-Rauschen: jede Entity hat eine belegte Quelle."""
    runtime = make_runtime(SCOPE_ALL)
    gemeldet = {
        f"{module}/{data_id}"
        for module, ids in DEVICE_MODULES.items()
        for data_id in ids
    }
    for planned in entity_plan.plan(runtime):
        if planned.kind == entity_plan.KIND_API:
            assert planned.definition.key in gemeldet, planned.key


def test_nicht_gemeldete_prozessdaten_entstehen_nicht():
    """devices:local:pv3 fehlt am Gerät -> kein DC3-Sensor."""
    keys = {p.key for p in entity_plan.plan(make_runtime())}
    assert not any("pv3" in k for k in keys)
    assert not any("battery" in k and k.startswith("api/") for k in keys)


def test_modell_802_erscheint_nur_weil_das_geraet_es_meldet():
    """Verbose erfindet nichts - fehlt das Modell, gibt es keine Entities."""
    runtime = make_runtime("verbose")
    runtime.sunspec_coordinator.reader.models.pop(802)
    keys = {p.key for p in entity_plan.plan(runtime)}
    assert not any(k.startswith("sunspec/802/") for k in keys)


# ── Entity registry cleanup after rediscovery ───────────────────────────────

class FakeRegistryEntry:
    def __init__(self, entity_id, unique_id):
        self.entity_id = entity_id
        self.unique_id = unique_id


class FakeRegistry:
    def __init__(self, entries):
        self.entries = list(entries)
        self.removed = []

    def async_remove(self, entity_id):
        self.removed.append(entity_id)


class FakeEntry:
    entry_id = "abc123"
    title = "Steca"
    data = {"host": "192.0.2.10"}


@pytest.fixture
def patched_registry(monkeypatch):
    import custom_components.steca_modbus as pkg

    def install(entries):
        registry = FakeRegistry(entries)
        monkeypatch.setattr(pkg.er, "async_get", lambda hass: registry)
        monkeypatch.setattr(
            pkg.er,
            "async_entries_for_config_entry",
            lambda reg, entry_id: reg.entries,
        )
        return registry

    return install


def test_verschwundene_entities_werden_entfernt(patched_registry):
    registry = patched_registry([
        FakeRegistryEntry("sensor.bleibt", "abc123_kombi_ac_power"),
        FakeRegistryEntry("sensor.weg", "abc123_sunspec_802_SoC"),
    ])
    runtime = StecaRuntimeData(platforms=["sensor"])
    runtime.report_unique_ids("sensor", {"abc123_kombi_ac_power"})

    _prune_stale_entities(object(), FakeEntry(), runtime)
    assert registry.removed == ["sensor.weg"]


def test_neue_entities_bleiben_unangetastet(patched_registry):
    registry = patched_registry([
        FakeRegistryEntry("sensor.a", "abc123_kombi_ac_power"),
    ])
    runtime = StecaRuntimeData(platforms=["sensor"])
    runtime.report_unique_ids(
        "sensor", {"abc123_kombi_ac_power", "abc123_sunspec_103_TmpCab"}
    )

    _prune_stale_entities(object(), FakeEntry(), runtime)
    assert registry.removed == []


def test_aufraeumen_faellt_aus_wenn_eine_plattform_nicht_gemeldet_hat(patched_registry):
    """Eine fehlgeschlagene Plattform darf ihre Entities nicht mitreißen."""
    registry = patched_registry([
        FakeRegistryEntry("switch.regelung", "abc123_regulation_switch"),
    ])
    runtime = StecaRuntimeData(platforms=["sensor", "switch"])
    runtime.report_unique_ids("sensor", {"abc123_kombi_ac_power"})

    _prune_stale_entities(object(), FakeEntry(), runtime)
    assert registry.removed == []


# ── Rediscovery ─────────────────────────────────────────────────────────────

class FakeConfigEntries:
    def __init__(self):
        self.reloaded = []

    async def async_reload(self, entry_id):
        self.reloaded.append(entry_id)


class FakeServices:
    def __init__(self):
        self.registered = {}

    def has_service(self, domain, service):
        return (domain, service) in self.registered

    def async_register(self, domain, service, handler, schema=None):
        self.registered[(domain, service)] = handler


class FakeHass:
    def __init__(self, entry_ids=()):
        self.config_entries = FakeConfigEntries()
        self.services = FakeServices()
        self.data = {"steca_modbus": {eid: StecaRuntimeData() for eid in entry_ids}}


async def test_rediscover_button_laedt_den_eintrag_neu():
    from custom_components.steca_modbus import async_rediscover_entry

    hass = FakeHass(["abc123"])
    await async_rediscover_entry(hass, FakeEntry())
    assert hass.config_entries.reloaded == ["abc123"]


async def test_rediscover_service_ohne_ziel_trifft_alle_eintraege():
    from custom_components.steca_modbus import (
        _async_register_services,
        const,
    )

    hass = FakeHass(["a", "b"])
    _async_register_services(hass)
    handler = hass.services.registered[(const.DOMAIN, const.SERVICE_REDISCOVER)]

    await handler(SimpleNamespace(data={}))
    assert sorted(hass.config_entries.reloaded) == ["a", "b"]


async def test_rediscover_service_mit_ziel_trifft_nur_diesen_eintrag():
    from custom_components.steca_modbus import (
        _async_register_services,
        const,
    )
    from custom_components.steca_modbus import ATTR_CONFIG_ENTRY_ID

    hass = FakeHass(["a", "b"])
    _async_register_services(hass)
    handler = hass.services.registered[(const.DOMAIN, const.SERVICE_REDISCOVER)]

    await handler(SimpleNamespace(data={ATTR_CONFIG_ENTRY_ID: "b"}))
    assert hass.config_entries.reloaded == ["b"]


async def test_rediscover_service_ignoriert_unbekannte_eintraege():
    from custom_components.steca_modbus import (
        ATTR_CONFIG_ENTRY_ID,
        _async_register_services,
        const,
    )

    hass = FakeHass(["a"])
    _async_register_services(hass)
    handler = hass.services.registered[(const.DOMAIN, const.SERVICE_REDISCOVER)]

    await handler(SimpleNamespace(data={ATTR_CONFIG_ENTRY_ID: "does-not-exist"}))
    assert hass.config_entries.reloaded == []


def test_service_wird_nur_einmal_registriert():
    from custom_components.steca_modbus import _async_register_services, const

    hass = FakeHass(["a"])
    _async_register_services(hass)
    erster = hass.services.registered[(const.DOMAIN, const.SERVICE_REDISCOVER)]
    _async_register_services(hass)
    assert hass.services.registered[(const.DOMAIN, const.SERVICE_REDISCOVER)] is erster


# ── Config flow probing ─────────────────────────────────────────────────────

class FlowRecorder:
    """Captures what async_show_form / async_create_entry were called with."""

    def __init__(self):
        self.form = None
        self.entry = None

    def async_show_form(self, **kwargs):
        self.form = kwargs
        return kwargs

    def async_create_entry(self, **kwargs):
        self.entry = kwargs
        return kwargs


def make_flow(monkeypatch, *, modbus_ok, api_ok):
    from custom_components.steca_modbus import config_flow as cf

    flow = cf.StecaConfigFlow()
    recorder = FlowRecorder()
    flow.async_show_form = recorder.async_show_form
    flow.async_create_entry = recorder.async_create_entry

    async def probe_modbus(host, port, unit_id):
        return (True, [1, 103, 120, 160, 802]) if modbus_ok else (False, [])

    async def probe_api(host, password):
        return (True, {"nominal_power_w": 7000.0}) if api_ok else (False, {})

    monkeypatch.setattr(cf, "_probe_modbus", probe_modbus)
    monkeypatch.setattr(cf, "_probe_web_api", probe_api)
    return flow, recorder


USER_INPUT = {
    "name": "Steca",
    "host": "192.0.2.10",
    "port": 1502,
    "unit_id": 71,
    "password": "geheim",
    "scan_interval": 10,
    "api_scan_interval": 30,
}


async def test_flow_erkennt_beide_quellen(monkeypatch):
    flow, recorder = make_flow(monkeypatch, modbus_ok=True, api_ok=True)
    await flow.async_step_user(dict(USER_INPUT))
    assert flow._has_modbus and flow._has_web_api
    assert recorder.form["step_id"] == "sources"
    assert recorder.form["description_placeholders"]["modbus"] == "ja"


async def test_flow_akzeptiert_nur_modbus_ohne_passwort(monkeypatch):
    flow, recorder = make_flow(monkeypatch, modbus_ok=True, api_ok=False)
    await flow.async_step_user({**USER_INPUT, "password": ""})
    assert flow._has_modbus and not flow._has_web_api
    assert recorder.form["step_id"] == "sources"
    assert recorder.form.get("errors") in (None, {})


async def test_flow_meldet_falsches_passwort_als_fehler(monkeypatch):
    """Ein gesetztes Passwort, das nicht funktioniert, ist ein echter Fehler."""
    flow, recorder = make_flow(monkeypatch, modbus_ok=True, api_ok=False)
    await flow.async_step_user(dict(USER_INPUT))
    assert recorder.form["step_id"] == "user"
    assert recorder.form["errors"]["base"] == "cannot_connect_api"


async def test_flow_akzeptiert_nur_web_api(monkeypatch):
    flow, recorder = make_flow(monkeypatch, modbus_ok=False, api_ok=True)
    await flow.async_step_user(dict(USER_INPUT))
    assert not flow._has_modbus and flow._has_web_api
    assert recorder.form["step_id"] == "sources"


async def test_flow_lehnt_ab_wenn_keine_quelle_antwortet(monkeypatch):
    flow, recorder = make_flow(monkeypatch, modbus_ok=False, api_ok=False)
    await flow.async_step_user({**USER_INPUT, "password": ""})
    assert recorder.form["step_id"] == "user"
    assert recorder.form["errors"]["base"] == "no_source"


async def test_flow_ueberspringt_regelung_ohne_modbus(monkeypatch):
    flow, recorder = make_flow(monkeypatch, modbus_ok=False, api_ok=True)
    await flow.async_step_user(dict(USER_INPUT))
    await flow.async_step_sources({"entity_scope": SCOPE_ALL})
    assert recorder.entry is not None
    assert recorder.entry["data"]["use_modbus"] is False
    assert recorder.entry["data"]["use_web_api"] is True
    assert recorder.entry["data"]["entity_scope"] == SCOPE_ALL


async def test_flow_fragt_die_regelung_ab_wenn_modbus_da_ist(monkeypatch):
    flow, recorder = make_flow(monkeypatch, modbus_ok=True, api_ok=True)
    await flow.async_step_user(dict(USER_INPUT))
    await flow.async_step_sources({"entity_scope": SCOPE_ALL})
    assert recorder.entry is None
    assert recorder.form["step_id"] == "control"


async def test_flow_merkt_sich_die_nennleistung_als_vorgabe(monkeypatch):
    flow, _recorder = make_flow(monkeypatch, modbus_ok=True, api_ok=True)
    await flow.async_step_user(dict(USER_INPUT))
    assert flow._detected_nominal_power == 7000.0


def test_config_flow_version_wurde_erhoeht():
    from custom_components.steca_modbus.config_flow import StecaConfigFlow

    assert StecaConfigFlow.VERSION == 2


# ── Modbus write path vs. SunSpec read path ─────────────────────────────────
#
# The two are separate: the feed-in limit is written to the fixed registers
# 40217/40221, which works even when the SunSpec model chain cannot be read.

MODBUS_CONFIG = {"host": "192.0.2.10", "port": 1502, "unit_id": 71}


@pytest.fixture
def patched_modbus(monkeypatch):
    import custom_components.steca_modbus as pkg

    def install(*, tcp_ok=True, models=None, discover_raises=None):
        # Reader and writer share one connection, so the hub is patched too
        # and cleanup is asserted on it rather than on the writer.
        hub = AsyncMock()
        writer = AsyncMock()
        writer.hub = hub
        if not tcp_ok:
            writer.async_test = AsyncMock(side_effect=ConnectionError("no route"))
        reader = AsyncMock()
        reader.hub = hub
        reader.models = models or {}
        if discover_raises is not None:
            reader.async_discover = AsyncMock(side_effect=discover_raises)
        else:
            reader.async_discover = AsyncMock(return_value=models or {})
        monkeypatch.setattr(pkg, "ModbusHub", lambda **kw: hub)
        monkeypatch.setattr(pkg, "ModbusWriter", lambda **kw: writer)
        monkeypatch.setattr(pkg, "SunSpecReader", lambda **kw: reader)
        return writer, reader, hub

    return install


async def test_modbus_unerreichbar_ergibt_keinen_schreibpfad(patched_modbus):
    from custom_components.steca_modbus import _async_setup_modbus

    _writer, _reader, hub = patched_modbus(tcp_ok=False)
    sunspec, control = await _async_setup_modbus(object(), MODBUS_CONFIG, 10)
    assert sunspec is None and control is None
    # The shared connection is what has to be released
    hub.async_close.assert_awaited()


async def test_modbus_erreichbar_ohne_sunspec_behaelt_die_regelung(patched_modbus):
    """Die Schreibregister 40217/40221 brauchen die Modellkette nicht."""
    from custom_components.steca_modbus import _async_setup_modbus

    _writer, reader, _hub = patched_modbus(models={})
    sunspec, control = await _async_setup_modbus(object(), MODBUS_CONFIG, 10)
    assert sunspec is None
    assert control is not None
    reader.async_close.assert_awaited()


async def test_gescheiterter_registerscan_behaelt_die_regelung(patched_modbus):
    from custom_components.steca_modbus import _async_setup_modbus

    _writer, _reader, _hub = patched_modbus(discover_raises=ConnectionError("timeout"))
    sunspec, control = await _async_setup_modbus(object(), MODBUS_CONFIG, 10)
    assert sunspec is None
    assert control is not None


def test_runtime_unterscheidet_modbus_und_sunspec():
    runtime = StecaRuntimeData(control=object(), sunspec_coordinator=None)
    assert runtime.has_modbus is True
    assert runtime.has_sunspec is False
    # Write platforms follow the write path, not the register chain.
    assert set(platforms_for(runtime.has_modbus)) >= set(WRITE_PLATFORMS)
