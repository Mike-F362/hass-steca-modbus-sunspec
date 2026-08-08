"""Integrationstests: echte HA-Instanz, echter Config-Flow, echte Entities."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

DOMAIN = "steca_modbus"


async def _setup(hass: HomeAssistant, config_data) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data=config_data, title="Steca Test")
    entry.add_to_hass(hass)
    hass.states.async_set("sensor.batteryflex_net_power", "-1000")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_setup_erfolgreich(hass, mock_api, mock_writer, config_data):
    entry = await _setup(hass, config_data)
    assert entry.state is ConfigEntryState.LOADED


async def test_api_sensoren_werden_angelegt(hass, mock_api, mock_writer, config_data):
    """Without SunSpec the web API provides the AC power value."""
    await _setup(hass, config_data)

    ac = hass.states.get("sensor.steca_test_wr_ausgangsleistung_ac")
    assert ac is not None
    assert float(ac.state) == 3200.0
    assert "Web-API" in ac.attributes["quelle"]
    assert ac.attributes["vorrang"] == "Modbus/SunSpec"


async def test_errmc_sensor(hass, mock_api, mock_writer, config_data):
    await _setup(hass, config_data)
    err = hass.states.get("sensor.steca_test_fehlercode_errmc")
    assert err is not None
    assert err.state == "0"


async def test_ziel_einspeisegrenze_berechnet(hass, mock_api, mock_writer, config_data):
    await _setup(hass, config_data)
    ziel = hass.states.get("sensor.steca_test_ziel_einspeisegrenze")
    assert ziel is not None
    # 7000 Wp * 70 % = 4900 W
    assert float(ziel.state) == 4900.0


async def test_wr_limit_startet_bei_100(hass, mock_api, mock_writer, config_data):
    """No initial curtailment - the inverter starts unthrottled."""
    await _setup(hass, config_data)
    limit = hass.states.get("sensor.steca_test_wr_limit_modbus_gesetzt")
    assert float(limit.state) == 100.0
    mock_writer.set_limit.assert_not_called()


async def test_alle_entities_haben_ein_geraet(hass, mock_api, mock_writer, config_data):
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass, config_data)

    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)

    devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    assert len(devices) == 1
    device = devices[0]
    assert device.manufacturer == "Steca / Kostal"
    assert device.sw_version == "01.29"

    entities = er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    assert len(entities) > 5
    assert all(e.device_id == device.id for e in entities)


async def test_unload(hass, mock_api, mock_writer, config_data):
    entry = await _setup(hass, config_data)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    mock_api.async_close.assert_awaited()
    mock_writer.async_close.assert_awaited()


async def test_diagnose_sensor_listet_verfuegbare_ids(
    hass, mock_api, mock_writer, config_data
):
    """The diagnostic sensor exists; whether it is enabled depends on scope."""
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass, dict(config_data, entity_scope="default"))
    ent_reg = er.async_get(hass)

    entities = er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    diag = [e for e in entities if e.unique_id.endswith("_available_ids")]
    assert len(diag) == 1
    # Stufe "default" = kuratierter Satz -> Diagnose bleibt ausgeblendet
    assert diag[0].disabled_by is not None


async def test_diagnose_sensor_ist_in_stufe_all_aktiv(
    hass, mock_api, mock_writer, config_data
):
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass, dict(config_data, entity_scope="all"))
    ent_reg = er.async_get(hass)

    diag = [
        e
        for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
        if e.unique_id.endswith("_available_ids")
    ]
    assert len(diag) == 1
    assert diag[0].disabled_by is None


# ── Entity-Umfang ────────────────────────────────────────────────────────────


async def test_umfang_minimal_legt_deutlich_weniger_an(
    hass, mock_api, mock_writer, mock_sunspec_reader_mit_modellen, config_data
):
    from homeassistant.helpers import entity_registry as er

    entry_all = await _setup(hass, dict(config_data, entity_scope="all"))
    ent_reg = er.async_get(hass)
    viele = len(er.async_entries_for_config_entry(ent_reg, entry_all.entry_id))
    assert await hass.config_entries.async_remove(entry_all.entry_id)
    await hass.async_block_till_done()

    entry_min = await _setup(hass, dict(config_data, entity_scope="minimal"))
    wenige = len(er.async_entries_for_config_entry(ent_reg, entry_min.entry_id))
    assert wenige < viele


async def test_umfang_verbose_legt_skalierungsfaktoren_an(
    hass, mock_api, mock_writer, mock_sunspec_reader_mit_modellen, config_data
):
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass, dict(config_data, entity_scope="verbose"))
    ent_reg = er.async_get(hass)
    unique_ids = {
        e.unique_id for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    }
    assert any(u.endswith("_sunspec_103_W_SF") for u in unique_ids)
    assert any("_sunspec_802_" in u for u in unique_ids)


async def test_umfangswechsel_entfernt_ueberzaehlige_entities(
    hass, mock_api, mock_writer, mock_sunspec_reader_mit_modellen, config_data
):
    """Shrinking the scope -> the registry must not keep orphans."""
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass, dict(config_data, entity_scope="verbose"))
    ent_reg = er.async_get(hass)
    vorher = len(er.async_entries_for_config_entry(ent_reg, entry.entry_id))

    hass.config_entries.async_update_entry(entry, options={"entity_scope": "minimal"})
    await hass.async_block_till_done()

    nachher = len(er.async_entries_for_config_entry(ent_reg, entry.entry_id))
    assert nachher < vorher


# -- Dynamic setup: each source optional on its own --------------------------


async def test_ohne_modbus_gibt_es_keine_schreib_entities(
    hass, mock_api, mock_writer, config_data
):
    """Modbus unreachable -> switch/number are never created in the first place."""
    from unittest.mock import AsyncMock

    from homeassistant.helpers import entity_registry as er

    mock_writer.async_test = AsyncMock(side_effect=ConnectionError("no route"))
    entry = await _setup(hass, config_data)

    assert entry.state is ConfigEntryState.LOADED
    ent_reg = er.async_get(hass)
    domains = {
        e.entity_id.split(".")[0]
        for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    }
    assert "switch" not in domains
    assert "number" not in domains


async def test_ohne_web_api_laedt_die_integration_trotzdem(
    hass, mock_writer, mock_sunspec_reader_mit_modellen, config_data
):
    """No password -> web API off, SunSpec sensors remain."""
    from homeassistant.helpers import entity_registry as er

    cfg = dict(config_data)
    cfg.pop("password", None)
    entry = await _setup(hass, cfg)

    assert entry.state is ConfigEntryState.LOADED
    runtime = hass.data[DOMAIN][entry.entry_id]
    assert runtime.coordinator is None
    assert runtime.sunspec_coordinator is not None

    ent_reg = er.async_get(hass)
    unique_ids = {
        e.unique_id for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    }
    assert any("_sunspec_103_" in u for u in unique_ids)
    assert not any("_api_" in u for u in unique_ids)


async def test_ohne_jede_quelle_scheitert_das_setup(
    hass, mock_writer, mock_sunspec_reader, config_data
):
    from unittest.mock import AsyncMock

    mock_writer.async_test = AsyncMock(side_effect=ConnectionError("no route"))
    cfg = dict(config_data)
    cfg.pop("password", None)

    entry = await _setup(hass, cfg)
    assert entry.state is not ConfigEntryState.LOADED


# ── Re-Discovery ─────────────────────────────────────────────────────────────


async def test_rediscover_service_ist_registriert(
    hass, mock_api, mock_writer, config_data
):
    await _setup(hass, config_data)
    assert hass.services.has_service(DOMAIN, "rediscover")


async def test_rediscover_button_existiert(hass, mock_api, mock_writer, config_data):
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass, config_data)
    ent_reg = er.async_get(hass)
    buttons = [
        e
        for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
        if e.entity_id.startswith("button.")
    ]
    assert len(buttons) == 1


async def test_rediscover_nimmt_neu_gefundene_entities_auf(
    hass, mock_api, mock_writer, mock_sunspec_reader, config_data
):
    """Without SunSpec models at first, with them after rediscovery."""
    from unittest.mock import AsyncMock

    from homeassistant.helpers import entity_registry as er

    from custom_components.steca_modbus.modbus_reader import ModelLocation

    entry = await _setup(hass, config_data)
    ent_reg = er.async_get(hass)
    vorher = {
        e.unique_id for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    }
    assert not any("_sunspec_" in u for u in vorher)

    models = {103: ModelLocation(103, 40072, 50)}
    mock_sunspec_reader.models = models
    mock_sunspec_reader.async_discover = AsyncMock(return_value=models)
    mock_sunspec_reader.async_read_all = AsyncMock(return_value={103: {"W": 2288}})

    await hass.services.async_call(
        DOMAIN, "rediscover", {"config_entry_id": entry.entry_id}, blocking=True
    )
    await hass.async_block_till_done()

    nachher = {
        e.unique_id for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    }
    assert any("_sunspec_103_" in u for u in nachher)


async def test_ac_power_id_override_wird_durchgereicht(
    hass, mock_api, mock_writer, config_data
):
    """The configured AC power ID must reach the reader."""
    import custom_components.steca_modbus as integration

    cfg = dict(config_data, ac_power_id="devices:local:ac/InvOut_P")
    await _setup(hass, cfg)

    # KostalApiReader wurde mit dem Override konstruiert
    call_kwargs = integration.KostalApiReader.call_args.kwargs
    assert call_kwargs["ac_power_id_override"] == "devices:local:ac/InvOut_P"


# ── SunSpec ──────────────────────────────────────────────────────────────────


async def test_setup_ueberlebt_fehlgeschlagenen_sunspec_scan(
    hass, mock_api, mock_writer, mock_sunspec_reader, config_data
):
    """No SunSpec -> the integration must still load cleanly."""
    from unittest.mock import AsyncMock

    mock_sunspec_reader.async_discover = AsyncMock(
        side_effect=ConnectionError("Modbus unreachable")
    )
    entry = await _setup(hass, config_data)

    assert entry.state is ConfigEntryState.LOADED
    # Web API sensors keep running unaffected
    assert hass.states.get("sensor.steca_test_wr_ausgangsleistung_ac") is not None


async def test_sunspec_sensoren_werden_angelegt(
    hass, mock_api, mock_writer, mock_sunspec_reader_mit_modellen, config_data
):
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass, config_data)
    ent_reg = er.async_get(hass)
    entities = er.async_entries_for_config_entry(ent_reg, entry.entry_id)

    unique_ids = [e.unique_id for e in entities]
    assert any("_sunspec_103_W" in u for u in unique_ids)
    assert any("_sunspec_1_Mn" in u for u in unique_ids)
    # Model 160: one set of sensors per MPP tracker
    assert any("_sunspec_160_0_DCV" in u for u in unique_ids)
    assert any("_sunspec_160_1_DCV" in u for u in unique_ids)


async def test_geraeteinfo_kommt_aus_sunspec_common_block(
    hass, mock_api, mock_writer, mock_sunspec_reader_mit_modellen, config_data
):
    """Manufacturer/model/serial number should come from the device itself."""
    from homeassistant.helpers import device_registry as dr

    entry = await _setup(hass, config_data)
    dev_reg = dr.async_get(hass)
    device = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)[0]

    assert device.manufacturer == "Steca"
    assert device.model == "coolcept-flex 7013"
    assert device.serial_number == "SN12345"


async def test_modbus_hat_vorrang_vor_web_api(
    hass, mock_api, mock_writer, mock_sunspec_reader_mit_modellen, config_data
):
    """Liefern beide Quellen, gewinnt Modbus/SunSpec."""
    from unittest.mock import AsyncMock

    mock_api.async_get_data = AsyncMock(
        return_value={
            "ac_power": 3200.0,
            "devices:local:ac/P": 3200.0,  # Web-API liefert 3200
            "LimitEvuAbs": 7049.0,
            "LimitEvuRel": 100.0,
            "Grid_P": -1100.0,
            "Dc_P": 3400.0,
            "ErrMc": 0,
        }
    )
    await _setup(hass, config_data)

    ac = hass.states.get("sensor.steca_test_wr_ausgangsleistung_ac")
    assert ac is not None
    # SunSpec model 103 reports 2288 -> that must win
    assert float(ac.state) == 2288.0
    assert "SunSpec" in ac.attributes["quelle"]
    assert ac.attributes["wert_web_api"] == 3200.0


async def test_ac_power_faellt_auf_sunspec_zurueck(
    hass, mock_api, mock_writer, mock_sunspec_reader_mit_modellen, config_data
):
    """Web API without a value -> SunSpec model 103 (field W) delivers."""
    from unittest.mock import AsyncMock

    mock_api.async_get_data = AsyncMock(
        return_value={
            "ac_power": None,  # Web-API liefert nichts
            "LimitEvuAbs": 7049.0,
            "LimitEvuRel": 100.0,
            "Grid_P": -1100.0,
            "Dc_P": 3400.0,
            "ErrMc": 0,
        }
    )
    await _setup(hass, config_data)

    ac = hass.states.get("sensor.steca_test_wr_ausgangsleistung_ac")
    assert ac is not None
    assert float(ac.state) == 2288.0
    assert "SunSpec" in ac.attributes["quelle"]


async def test_getrennte_abfrageintervalle(
    hass, mock_api, mock_writer, mock_sunspec_reader_mit_modellen, config_data
):
    """Modbus 10 s, Web-API 30 s – zwei unabhaengige Coordinator."""
    from datetime import timedelta

    entry = await _setup(hass, config_data)
    runtime = hass.data["steca_modbus"][entry.entry_id]

    assert runtime.coordinator.update_interval == timedelta(seconds=30)
    assert runtime.sunspec_coordinator.update_interval == timedelta(seconds=10)


async def test_bestandskonfiguration_ohne_api_intervall(
    hass, mock_api, mock_writer, config_data
):
    """Old entries do not know api_scan_interval -> default 30 s."""
    from datetime import timedelta

    cfg = dict(config_data)
    cfg.pop("api_scan_interval", None)
    entry = await _setup(hass, cfg)
    runtime = hass.data["steca_modbus"][entry.entry_id]

    assert runtime.coordinator.update_interval == timedelta(seconds=30)


async def test_statistik_sensoren_werden_angelegt(
    hass, mock_api, mock_writer, config_data
):
    """The energy statistics of the Kostal integration must be available."""
    from homeassistant.helpers import entity_registry as er

    entry = await _setup(hass, config_data)
    ent_reg = er.async_get(hass)
    unique_ids = {
        e.unique_id for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id)
    }

    # mock_api only reports devices:local + devices:local:ac, hence the
    # dort vorhandenen Werte pruefen
    assert any("LimitEvuAbs" in u for u in unique_ids)
    assert any("InvOut_P" in u for u in unique_ids)


async def test_sunspec_reader_wird_beim_unload_geschlossen(
    hass, mock_api, mock_writer, mock_sunspec_reader_mit_modellen, config_data
):
    entry = await _setup(hass, config_data)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    mock_sunspec_reader_mit_modellen.async_close.assert_awaited()
