"""Integration tests: real HA instance, real config entry, real entities."""

from datetime import timedelta
from unittest.mock import AsyncMock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

import custom_components.steca_modbus as integration
from custom_components.steca_modbus.const import DOMAIN
from custom_components.steca_modbus.modbus_reader import ModelLocation


def _unique_ids(hass, entry) -> set[str]:
    registry = er.async_get(hass)
    return {
        e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }


def _entity_ids(hass, entry) -> list[str]:
    registry = er.async_get(hass)
    return [
        e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    ]


# ── Setup and unload ─────────────────────────────────────────────────────────


async def test_setup_loads_entry(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    entry = await setup_integration(config_data)
    assert entry.state is ConfigEntryState.LOADED


async def test_unload_closes_web_api_and_writer(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    entry = await setup_integration(config_data)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    mock_api.async_close.assert_awaited()
    mock_writer.async_close.assert_awaited()


async def test_unload_closes_sunspec_reader(
    hass,
    mock_api,
    mock_writer,
    mock_sunspec_reader_with_models,
    config_data,
    setup_integration,
):
    entry = await setup_integration(config_data)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    mock_sunspec_reader_with_models.async_close.assert_awaited()


# ── Web API sensors ──────────────────────────────────────────────────────────


async def test_ac_power_comes_from_web_api_without_sunspec(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    entry = await setup_integration(config_data)

    state = hass.states.get(entity_id_for(entry, "sensor", "kombi_ac_power"))

    assert float(state.state) == 3200.0
    assert state.attributes["source"].startswith("Web API")
    assert state.attributes["priority"] == "Modbus/SunSpec"


async def test_error_code_sensor_reports_errmc(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    entry = await setup_integration(config_data)

    state = hass.states.get(entity_id_for(entry, "sensor", "api_scb_event_ErrMc"))

    # Web API values all pass through the numeric scaling, so the code
    # arrives as a float.
    assert float(state.state) == 0


async def test_statistics_sensors_follow_reported_process_data(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    """Every process datum the device reports gets its own sensor."""
    entry = await setup_integration(config_data)

    unique_ids = _unique_ids(hass, entry)

    assert f"{entry.entry_id}_api_devices_local_LimitEvuAbs" in unique_ids
    assert f"{entry.entry_id}_api_devices_local_ac_InvOut_P" in unique_ids


async def test_ac_power_id_override_reaches_the_reader(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    await setup_integration(dict(config_data, ac_power_id="devices:local:ac/InvOut_P"))

    call_kwargs = integration.KostalApiReader.call_args.kwargs
    assert call_kwargs["ac_power_id_override"] == "devices:local:ac/InvOut_P"


async def test_web_api_and_sunspec_poll_at_separate_intervals(
    hass,
    mock_api,
    mock_writer,
    mock_sunspec_reader_with_models,
    config_data,
    setup_integration,
):
    entry = await setup_integration(config_data)
    runtime = hass.data[DOMAIN][entry.entry_id]

    assert runtime.coordinator.update_interval == timedelta(seconds=30)
    assert runtime.sunspec_coordinator.update_interval == timedelta(seconds=10)


async def test_missing_api_interval_falls_back_to_default(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    cfg = dict(config_data)
    cfg.pop("api_scan_interval")

    entry = await setup_integration(cfg)

    runtime = hass.data[DOMAIN][entry.entry_id]
    assert runtime.coordinator.update_interval == timedelta(seconds=30)


# ── Regulation entities ──────────────────────────────────────────────────────


async def test_target_export_is_peak_power_times_threshold(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    entry = await setup_integration(config_data)

    state = hass.states.get(entity_id_for(entry, "sensor", "target_export_w"))

    # 7000 Wp * 70 % = 4900 W
    assert float(state.state) == 4900.0


async def test_applied_limit_starts_at_100_without_writing(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    """No initial curtailment - the inverter starts unthrottled."""
    entry = await setup_integration(config_data)

    state = hass.states.get(entity_id_for(entry, "sensor", "modbus_setpoint"))

    assert float(state.state) == 100.0
    mock_writer.set_limit.assert_not_called()


# ── Device ───────────────────────────────────────────────────────────────────


async def test_all_entities_belong_to_one_device(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    entry = await setup_integration(config_data)

    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)

    assert len(devices) == 1
    device = devices[0]
    assert device.manufacturer == "Steca / Kostal"
    assert device.sw_version == "01.29"
    assert len(entities) > 5
    assert all(e.device_id == device.id for e in entities)


async def test_device_info_comes_from_sunspec_common_block(
    hass,
    mock_api,
    mock_writer,
    mock_sunspec_reader_with_models,
    config_data,
    setup_integration,
):
    """Manufacturer/model/serial number should come from the device itself."""
    entry = await setup_integration(config_data)

    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)

    assert device.manufacturer == "Steca"
    assert device.model == "coolcept-flex 7013"
    assert device.serial_number == "SN_TEST_0001"


# ── Entity scope ─────────────────────────────────────────────────────────────


async def test_diagnostic_sensor_is_disabled_in_default_scope(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    entry = await setup_integration(dict(config_data, entity_scope="default"))

    entity_id = entity_id_for(entry, "sensor", "available_ids")

    assert er.async_get(hass).async_get(entity_id).disabled_by is not None


async def test_diagnostic_sensor_is_enabled_in_scope_all(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    entry = await setup_integration(dict(config_data, entity_scope="all"))

    entity_id = entity_id_for(entry, "sensor", "available_ids")

    assert er.async_get(hass).async_get(entity_id).disabled_by is None


async def test_scope_minimal_creates_fewer_entities_than_all(
    hass,
    mock_api,
    mock_writer,
    mock_sunspec_reader_with_models,
    config_data,
    setup_integration,
):
    entry_all = await setup_integration(dict(config_data, entity_scope="all"))
    count_all = len(_entity_ids(hass, entry_all))
    assert await hass.config_entries.async_remove(entry_all.entry_id)
    await hass.async_block_till_done()

    entry_minimal = await setup_integration(dict(config_data, entity_scope="minimal"))

    assert len(_entity_ids(hass, entry_minimal)) < count_all


async def test_scope_verbose_creates_scale_factors_and_battery_model(
    hass,
    mock_api,
    mock_writer,
    mock_sunspec_reader_with_models,
    config_data,
    setup_integration,
):
    entry = await setup_integration(dict(config_data, entity_scope="verbose"))

    unique_ids = _unique_ids(hass, entry)

    assert f"{entry.entry_id}_sunspec_103_W_SF" in unique_ids
    assert any(u.startswith(f"{entry.entry_id}_sunspec_802_") for u in unique_ids)


async def test_narrowing_the_scope_removes_surplus_entities(
    hass,
    mock_api,
    mock_writer,
    mock_sunspec_reader_with_models,
    config_data,
    setup_integration,
):
    """Shrinking the scope -> the registry must not keep orphans."""
    entry = await setup_integration(dict(config_data, entity_scope="verbose"))
    before = len(_entity_ids(hass, entry))

    hass.config_entries.async_update_entry(entry, options={"entity_scope": "minimal"})
    await hass.async_block_till_done()

    assert len(_entity_ids(hass, entry)) < before


# ── Each source optional on its own ──────────────────────────────────────────


async def test_without_modbus_no_write_entities_exist(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    """Modbus unreachable -> switch/number are never created in the first place."""
    mock_writer.async_test = AsyncMock(side_effect=ConnectionError("no route"))

    entry = await setup_integration(config_data)

    assert entry.state is ConfigEntryState.LOADED
    domains = {entity_id.split(".")[0] for entity_id in _entity_ids(hass, entry)}
    assert "switch" not in domains
    assert "number" not in domains


async def test_without_web_api_sunspec_sensors_remain(
    hass, mock_writer, mock_sunspec_reader_with_models, config_data, setup_integration
):
    """No password -> web API off, SunSpec sensors remain."""
    cfg = dict(config_data)
    cfg.pop("password")

    entry = await setup_integration(cfg)

    assert entry.state is ConfigEntryState.LOADED
    runtime = hass.data[DOMAIN][entry.entry_id]
    assert runtime.coordinator is None
    assert runtime.sunspec_coordinator is not None
    unique_ids = _unique_ids(hass, entry)
    assert any("_sunspec_103_" in u for u in unique_ids)
    assert not any("_api_" in u for u in unique_ids)


async def test_without_any_source_setup_is_retried(
    hass, mock_writer, config_data, setup_integration
):
    mock_writer.async_test = AsyncMock(side_effect=ConnectionError("no route"))
    cfg = dict(config_data)
    cfg.pop("password")

    entry = await setup_integration(cfg)

    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_failed_sunspec_scan_keeps_web_api_sensors(
    hass,
    mock_api,
    mock_writer,
    mock_sunspec_reader,
    config_data,
    setup_integration,
    entity_id_for,
):
    """No SunSpec -> the integration must still load cleanly."""
    mock_sunspec_reader.async_discover = AsyncMock(
        side_effect=ConnectionError("Modbus unreachable")
    )

    entry = await setup_integration(config_data)

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(entity_id_for(entry, "sensor", "kombi_ac_power"))


# ── SunSpec ──────────────────────────────────────────────────────────────────


async def test_sunspec_sensors_are_created_per_model_and_tracker(
    hass,
    mock_api,
    mock_writer,
    mock_sunspec_reader_with_models,
    config_data,
    setup_integration,
):
    entry = await setup_integration(config_data)

    unique_ids = _unique_ids(hass, entry)

    prefix = entry.entry_id
    assert f"{prefix}_sunspec_1_Mn" in unique_ids
    assert f"{prefix}_sunspec_103_St" in unique_ids
    # Model 160: one set of sensors per MPP tracker; the DC voltages are
    # combined sensors fed by the trackers.
    assert f"{prefix}_sunspec_160_0_DCSt" in unique_ids
    assert f"{prefix}_sunspec_160_1_DCSt" in unique_ids
    assert f"{prefix}_kombi_dc1_voltage" in unique_ids
    assert f"{prefix}_kombi_dc2_voltage" in unique_ids


async def test_sunspec_takes_precedence_over_web_api(
    hass,
    mock_api,
    mock_writer,
    mock_sunspec_reader_with_models,
    config_data,
    setup_integration,
    entity_id_for,
):
    """If both sources deliver, Modbus/SunSpec wins."""
    entry = await setup_integration(config_data)

    state = hass.states.get(entity_id_for(entry, "sensor", "kombi_ac_power"))

    # SunSpec model 103 reports 2288 W, the web API 3200 W
    assert float(state.state) == 2288.0
    assert state.attributes["source"].startswith("SunSpec")
    assert state.attributes["value_web_api"] == 3200.0


async def test_ac_power_falls_back_to_web_api_without_sunspec_value(
    hass,
    mock_api,
    mock_writer,
    mock_sunspec_reader_with_models,
    config_data,
    setup_integration,
    entity_id_for,
):
    """SunSpec model 103 present but field W empty -> the web API delivers."""
    readings = mock_sunspec_reader_with_models.async_read_all.return_value
    readings[103] = {**readings[103], "W": None}

    entry = await setup_integration(config_data)

    state = hass.states.get(entity_id_for(entry, "sensor", "kombi_ac_power"))
    assert float(state.state) == 3200.0
    assert state.attributes["source"].startswith("Web API")


async def test_ac_power_is_unknown_when_no_source_delivers(
    hass,
    fake_api_data,
    mock_api,
    mock_writer,
    mock_sunspec_reader_with_models,
    config_data,
    setup_integration,
    entity_id_for,
):
    readings = mock_sunspec_reader_with_models.async_read_all.return_value
    readings[103] = {**readings[103], "W": None}
    mock_api.async_get_data = AsyncMock(
        return_value=fake_api_data({"devices:local:ac/P": None})
    )

    entry = await setup_integration(config_data)

    state = hass.states.get(entity_id_for(entry, "sensor", "kombi_ac_power"))
    assert state.state == "unknown"
    assert state.attributes["source"] == "no source available"


# ── Rediscovery ──────────────────────────────────────────────────────────────


async def test_rediscover_service_is_registered(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    await setup_integration(config_data)

    assert hass.services.has_service(DOMAIN, "rediscover")


async def test_rediscover_button_exists(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    entry = await setup_integration(config_data)

    assert entity_id_for(entry, "button", "rediscover") is not None


async def test_rediscover_picks_up_newly_found_models(
    hass, mock_api, mock_writer, mock_sunspec_reader, config_data, setup_integration
):
    """Without SunSpec models at first, with them after rediscovery."""
    entry = await setup_integration(config_data)
    assert not any("_sunspec_" in u for u in _unique_ids(hass, entry))

    models = {103: ModelLocation(103, 40072, 50)}
    mock_sunspec_reader.models = models
    mock_sunspec_reader.chain = dict(models)
    mock_sunspec_reader.async_discover = AsyncMock(return_value=models)
    mock_sunspec_reader.async_read_all = AsyncMock(return_value={103: {"W": 2288}})

    await hass.services.async_call(
        DOMAIN, "rediscover", {"config_entry_id": entry.entry_id}, blocking=True
    )
    await hass.async_block_till_done()

    assert any("_sunspec_103_" in u for u in _unique_ids(hass, entry))
