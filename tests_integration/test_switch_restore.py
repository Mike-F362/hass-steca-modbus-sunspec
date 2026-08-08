"""Regression tests: the curtailment switch must never disappear.

Hintergrund: `async_added_to_hass()` stellt den letzten Zustand wieder her.
If the switch was last OFF, restoring it triggered a real Modbus write.
When that write failed (inverter not yet reachable at HA start), adding the
entity aborted - the switch was then missing from the UI entirely.
"""

from unittest.mock import AsyncMock

from homeassistant.core import State
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache,
)

DOMAIN = "steca_modbus"
GRID = "sensor.batteryflex_net_power"
SWITCH = "switch.steca_test_dynamische_einspeiseregelung"


async def _setup(hass, config_data):
    entry = MockConfigEntry(domain=DOMAIN, data=config_data, title="Steca Test")
    entry.add_to_hass(hass)
    hass.states.async_set(GRID, "-1000")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_schalter_existiert_nach_setup(hass, mock_api, mock_writer, config_data):
    await _setup(hass, config_data)
    assert hass.states.get(SWITCH) is not None


async def test_schalter_bleibt_bei_restore_aus(
    hass, mock_api, mock_writer, config_data
):
    """Last state OFF -> the switch must still exist and show OFF."""
    mock_restore_cache(hass, (State(SWITCH, "off"),))
    await _setup(hass, config_data)

    state = hass.states.get(SWITCH)
    assert state is not None
    assert state.state == "off"


async def test_schalter_bleibt_wenn_modbus_beim_restore_fehlschlaegt(
    hass, mock_api, mock_writer, config_data
):
    """Core case: Modbus unreachable while restoring the OFF state."""
    mock_writer.disable = AsyncMock(side_effect=OSError("Modbus unreachable"))
    mock_restore_cache(hass, (State(SWITCH, "off"),))

    await _setup(hass, config_data)

    state = hass.states.get(SWITCH)
    assert state is not None, "Schalter ist verschwunden!"
    assert state.state == "off"


async def test_schalter_bleibt_wenn_modbus_beim_einschalten_fehlschlaegt(
    hass, mock_api, mock_writer, config_data
):
    mock_restore_cache(hass, (State(SWITCH, "on"),))
    mock_writer.disable = AsyncMock(side_effect=OSError("weg"))
    await _setup(hass, config_data)

    assert hass.states.get(SWITCH) is not None

    # Switching off fails at the inverter - the entity must survive anyway
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": SWITCH}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH) is not None


async def test_regelung_bleibt_nach_restore_aus_deaktiviert(
    hass, mock_api, mock_writer, config_data
):
    """Even if the write fails: internally the controller must stay OFF."""
    mock_writer.disable = AsyncMock(side_effect=OSError("weg"))
    mock_restore_cache(hass, (State(SWITCH, "off"),))
    entry = await _setup(hass, config_data)

    coordinator = hass.data[DOMAIN][entry.entry_id].coordinator
    assert coordinator.regulation_enabled is False
