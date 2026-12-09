"""End-to-end tests of the regulation behaviour in a real HA instance."""

from custom_components.steca_modbus.const import DOMAIN

GRID = "sensor.grid_net_power"


def _controller(hass, entry):
    return hass.data[DOMAIN][entry.entry_id].controller


async def _report_grid_power(hass, grid_value: str) -> None:
    """Change the grid sensor; the controller reacts to the state change."""
    hass.states.async_set(GRID, grid_value)
    await hass.async_block_till_done()


async def _set_number(hass, entity_id: str, value: float) -> None:
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": entity_id, "value": value},
        blocking=True,
    )
    await hass.async_block_till_done()


async def _turn_off(hass, entity_id: str) -> None:
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": entity_id}, blocking=True
    )
    await hass.async_block_till_done()


# ── Control loop ─────────────────────────────────────────────────────────────


async def test_curtails_when_export_exceeds_target(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    """6000 W feed-in at a 4900 W target -> curtail to 84 %."""
    await setup_integration(config_data)
    mock_writer.set_limit.reset_mock()

    await _report_grid_power(hass, "-6000")

    mock_writer.set_limit.assert_awaited_once_with(84)


async def test_no_curtailment_within_deadband(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    await setup_integration(config_data)
    mock_writer.set_limit.reset_mock()

    await _report_grid_power(hass, "-4950")  # 50 W above target, deadband 84 W

    mock_writer.set_limit.assert_not_awaited()


async def test_status_reports_deadband(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    entry = await setup_integration(config_data)

    await _report_grid_power(hass, "-4950")

    status = hass.states.get(entity_id_for(entry, "sensor", "regulation_status"))
    assert "deadband" in status.state


async def test_status_reports_unavailable_grid_sensor(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    entry = await setup_integration(config_data)

    await _report_grid_power(hass, "unavailable")

    status = hass.states.get(entity_id_for(entry, "sensor", "regulation_status"))
    assert "unavailable" in status.state


# ── Switch ───────────────────────────────────────────────────────────────────


async def test_switch_off_disables_curtailment_on_inverter(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    """Switch OFF must write 40217=100 and 40221=0."""
    entry = await setup_integration(config_data)

    await _turn_off(hass, entity_id_for(entry, "switch", "regulation_switch"))

    mock_writer.disable.assert_awaited_once()


async def test_switch_off_stops_the_control_loop(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    entry = await setup_integration(config_data)
    await _turn_off(hass, entity_id_for(entry, "switch", "regulation_switch"))
    mock_writer.set_limit.reset_mock()

    await _report_grid_power(hass, "-6500")

    mock_writer.set_limit.assert_not_awaited()


# ── Number entities ──────────────────────────────────────────────────────────


async def test_changing_threshold_recalculates_at_once(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    """Change the threshold in the UI -> immediate recalculation, no crash."""
    entry = await setup_integration(config_data, grid_value="-6000")
    mock_writer.set_limit.reset_mock()

    await _set_number(hass, entity_id_for(entry, "number", "feedin_limit"), 50)

    # Target is now 3500 W instead of 4900 W -> stronger curtailment than 84%
    mock_writer.set_limit.assert_awaited_once()
    assert mock_writer.set_limit.await_args.args[0] < 84


async def test_manual_limit_is_written(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    entry = await setup_integration(config_data)
    mock_writer.set_limit.reset_mock()

    await _set_number(hass, entity_id_for(entry, "number", "manual_setpoint"), 42)

    mock_writer.set_limit.assert_awaited_once_with(42)


async def test_manual_limit_of_zero_percent_is_allowed(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    """0 % must be writable (complete curtailment)."""
    entry = await setup_integration(config_data)
    mock_writer.set_limit.reset_mock()

    await _set_number(hass, entity_id_for(entry, "number", "manual_setpoint"), 0)

    mock_writer.set_limit.assert_awaited_once_with(0)


# ── Plant power of zero ──────────────────────────────────────────────────────


async def test_zero_peak_power_falls_back_to_nominal_power(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    """Regression test: peak_power_wp=0 must not stall the controller.

    Instead of dividing by zero, the nominal power reported by the device
    (7000 W) is used.
    """
    entry = await setup_integration(dict(config_data, peak_power_wp=0.0))

    assert _controller(hass, entry).config.peak_power_wp == 7000.0
    # 7000 W * 70 % = 4900 W
    target = hass.states.get(entity_id_for(entry, "sensor", "target_export_w"))
    assert float(target.state) == 4900.0


async def test_zero_peak_power_with_nominal_fallback_still_curtails(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    await setup_integration(dict(config_data, peak_power_wp=0.0))
    mock_writer.set_limit.reset_mock()

    await _report_grid_power(hass, "-6000")

    mock_writer.set_limit.assert_awaited_once_with(84)


async def test_changing_threshold_with_zero_peak_power_does_not_crash(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    """Regression test: "division by zero" when changing the threshold."""
    entry = await setup_integration(
        dict(config_data, peak_power_wp=0.0), grid_value="-6000"
    )
    mock_writer.set_limit.reset_mock()

    await _set_number(hass, entity_id_for(entry, "number", "feedin_limit"), 60)

    status = hass.states.get(entity_id_for(entry, "sensor", "regulation_status"))
    assert "peak_power_wp" not in status.state
    mock_writer.set_limit.assert_awaited_once()


async def test_zero_peak_power_without_device_value_stays_inactive(
    hass, mock_api, mock_writer, config_data, setup_integration, entity_id_for
):
    """No device value available -> controller inactive, but no crash."""
    mock_api.nominal_power_w = None
    entry = await setup_integration(
        dict(config_data, peak_power_wp=0.0), grid_value="-1000"
    )

    await _report_grid_power(hass, "-6000")

    mock_writer.set_limit.assert_not_awaited()
    status = hass.states.get(entity_id_for(entry, "sensor", "regulation_status"))
    assert "peak_power_wp" in status.state
