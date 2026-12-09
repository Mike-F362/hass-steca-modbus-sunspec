"""Regression tests: the curtailment switch must never disappear.

Background: `async_added_to_hass()` restores the last state. If the switch
was last OFF, restoring it triggered a real Modbus write. When that write
failed (inverter not yet reachable at HA start), adding the entity aborted -
the switch was then missing from the UI entirely.

The entity_id is fixed up front because the restore cache is keyed by it;
it follows from the device name ("Steca Test") plus the switch name.
"""

from unittest.mock import AsyncMock

from homeassistant.core import State
from pytest_homeassistant_custom_component.common import mock_restore_cache

from custom_components.steca_modbus.const import DOMAIN

SWITCH = "switch.steca_test_dynamic_feed_in_regulation"


async def test_switch_exists_after_setup(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    await setup_integration(config_data)

    assert hass.states.get(SWITCH) is not None


async def test_switch_restores_off_state(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    """Last state OFF -> the switch must still exist and show OFF."""
    mock_restore_cache(hass, (State(SWITCH, "off"),))

    await setup_integration(config_data)

    assert hass.states.get(SWITCH).state == "off"
    mock_writer.disable.assert_awaited_once()


async def test_switch_survives_failed_write_while_restoring_off(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    """Core case: Modbus unreachable while restoring the OFF state."""
    mock_writer.disable = AsyncMock(side_effect=OSError("Modbus unreachable"))
    mock_restore_cache(hass, (State(SWITCH, "off"),))

    await setup_integration(config_data)

    state = hass.states.get(SWITCH)
    assert state is not None, "the switch disappeared"
    assert state.state == "off"


async def test_switch_survives_failed_write_while_turning_off(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    mock_restore_cache(hass, (State(SWITCH, "on"),))
    mock_writer.disable = AsyncMock(side_effect=OSError("Modbus unreachable"))
    await setup_integration(config_data)

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": SWITCH}, blocking=True
    )
    await hass.async_block_till_done()

    assert hass.states.get(SWITCH).state == "off"


async def test_regulation_stays_off_after_failed_restore_write(
    hass, mock_api, mock_writer, config_data, setup_integration
):
    """Even if the write fails: internally the controller must stay OFF."""
    mock_writer.disable = AsyncMock(side_effect=OSError("Modbus unreachable"))
    mock_restore_cache(hass, (State(SWITCH, "off"),))

    entry = await setup_integration(config_data)

    control = hass.data[DOMAIN][entry.entry_id].control
    assert control.regulation_enabled is False
