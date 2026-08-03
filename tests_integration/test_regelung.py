"""End-to-End-Tests des Regelverhaltens in einer echten HA-Instanz."""
import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

DOMAIN = "steca_modbus"
GRID = "sensor.batteryflex_net_power"


async def _setup(hass, config_data, grid_value="-1000"):
    entry = MockConfigEntry(domain=DOMAIN, data=config_data, title="Steca Test")
    entry.add_to_hass(hass)
    hass.states.async_set(GRID, grid_value)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _controller(hass, entry):
    return hass.data[DOMAIN][entry.entry_id].controller


async def test_drosselt_bei_ueberschreitung(hass, mock_api, mock_writer, config_data):
    """6000W Einspeisung bei Ziel 4900W → Drosselung auf 84%."""
    entry = await _setup(hass, config_data)
    mock_writer.set_limit.reset_mock()

    hass.states.async_set(GRID, "-6000")
    await _controller(hass, entry)._run_cycle(force=True)
    await hass.async_block_till_done()

    mock_writer.set_limit.assert_awaited_once_with(84)


async def test_keine_drosselung_innerhalb_totband(
    hass, mock_api, mock_writer, config_data
):
    entry = await _setup(hass, config_data)
    mock_writer.set_limit.reset_mock()

    hass.states.async_set(GRID, "-4950")  # nur 50W über Ziel, Totband 84W
    await _controller(hass, entry)._run_cycle(force=True)
    await hass.async_block_till_done()

    mock_writer.set_limit.assert_not_awaited()


async def test_schalter_aus_deaktiviert_am_wr(
    hass, mock_api, mock_writer, config_data
):
    """Schalter AUS muss 40217=100 und 40221=0 schreiben."""
    await _setup(hass, config_data)

    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.steca_test_dynamische_einspeiseregelung"},
        blocking=True,
    )
    await hass.async_block_till_done()

    mock_writer.disable.assert_awaited_once()


async def test_schalter_aus_verhindert_regelung(
    hass, mock_api, mock_writer, config_data
):
    entry = await _setup(hass, config_data)

    await hass.services.async_call(
        "switch",
        "turn_off",
        {"entity_id": "switch.steca_test_dynamische_einspeiseregelung"},
        blocking=True,
    )
    await hass.async_block_till_done()
    mock_writer.set_limit.reset_mock()

    hass.states.async_set(GRID, "-6500")
    await _controller(hass, entry)._run_cycle(force=True)
    await hass.async_block_till_done()

    mock_writer.set_limit.assert_not_awaited()


async def test_schwelle_via_number_aendern(hass, mock_api, mock_writer, config_data):
    """Schwelle im UI ändern → sofortige Neuberechnung, kein Absturz."""
    await _setup(hass, config_data, grid_value="-6000")
    mock_writer.set_limit.reset_mock()

    await hass.services.async_call(
        "number",
        "set_value",
        {
            "entity_id": "number.steca_test_einspeisegrenze_schwelle",
            "value": 50,
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    # Ziel jetzt 3500W statt 4900W → stärkere Drosselung als 84%
    mock_writer.set_limit.assert_awaited_once()
    assert mock_writer.set_limit.await_args.args[0] < 84


async def test_schwelle_aendern_mit_peak_null_kein_absturz(
    hass, mock_api, mock_writer, config_data
):
    """Regressionstest: 'Division durch null' beim Ändern der Schwelle.

    Mit erkannter Geräte-Nennleistung (7000 W) greift der Fallback, die
    Regelung arbeitet normal weiter – vor allem wirft sie nicht.
    """
    bad = dict(config_data, peak_power_wp=0.0)
    await _setup(hass, bad, grid_value="-6000")
    mock_writer.set_limit.reset_mock()

    await hass.services.async_call(
        "number",
        "set_value",
        {
            "entity_id": "number.steca_test_einspeisegrenze_schwelle",
            "value": 60,
        },
        blocking=True,
    )
    await hass.async_block_till_done()

    # Kein Crash; dank Fallback auf 7000 W wird korrekt gedrosselt
    status = hass.states.get("sensor.steca_test_regelungs_status")
    assert "peak_power_wp" not in status.state
    mock_writer.set_limit.assert_awaited_once()


async def test_regelungsstatus_zeigt_totband(hass, mock_api, mock_writer, config_data):
    entry = await _setup(hass, config_data)

    hass.states.async_set(GRID, "-4950")
    await _controller(hass, entry)._run_cycle(force=True)
    await hass.async_block_till_done()

    status = hass.states.get("sensor.steca_test_regelungs_status")
    assert "Totband" in status.state


async def test_regelungsstatus_bei_unavailable_sensor(
    hass, mock_api, mock_writer, config_data
):
    entry = await _setup(hass, config_data)

    hass.states.async_set(GRID, "unavailable")
    await _controller(hass, entry)._run_cycle(force=True)
    await hass.async_block_till_done()

    status = hass.states.get("sensor.steca_test_regelungs_status")
    assert "unavailable" in status.state


async def test_manuelles_limit_schreibt(hass, mock_api, mock_writer, config_data):
    await _setup(hass, config_data)
    mock_writer.set_limit.reset_mock()

    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.steca_test_wr_limit_manuell", "value": 42},
        blocking=True,
    )
    await hass.async_block_till_done()

    mock_writer.set_limit.assert_awaited_once_with(42)


async def test_null_prozent_ist_erlaubt(hass, mock_api, mock_writer, config_data):
    """0 % muss schreibbar sein (vollständige Abregelung)."""
    await _setup(hass, config_data)
    mock_writer.set_limit.reset_mock()

    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.steca_test_wr_limit_manuell", "value": 0},
        blocking=True,
    )
    await hass.async_block_till_done()

    mock_writer.set_limit.assert_awaited_once_with(0)


async def test_peak_power_null_faellt_auf_nennleistung_zurueck(
    hass, mock_api, mock_writer, config_data
):
    """Regressionstest: peak_power_wp=0 darf die Regelung nicht lahmlegen.

    Statt einer Division durch Null wird die vom Gerät gemeldete
    Nennwirkleistung (7000 W) verwendet.
    """
    bad = dict(config_data, peak_power_wp=0.0)
    entry = await _setup(hass, bad, grid_value="-1000")

    controller = _controller(hass, entry)
    assert controller.config.peak_power_wp == 7000.0

    # Ziel-Einspeisegrenze wird damit korrekt berechnet: 7000 * 70 % = 4900 W
    ziel = hass.states.get("sensor.steca_test_ziel_einspeisegrenze")
    assert float(ziel.state) == 4900.0

    # und die Regelung greift tatsächlich
    mock_writer.set_limit.reset_mock()
    hass.states.async_set(GRID, "-6000")
    await controller._run_cycle(force=True)
    await hass.async_block_till_done()
    mock_writer.set_limit.assert_awaited_once_with(84)


async def test_peak_power_null_ohne_geraetewert_bleibt_inaktiv(
    hass, mock_api, mock_writer, config_data
):
    """Kein Gerätewert verfügbar → Regelung inaktiv, aber kein Absturz."""
    mock_api.nominal_power_w = None
    bad = dict(config_data, peak_power_wp=0.0)
    entry = await _setup(hass, bad, grid_value="-6000")

    await _controller(hass, entry)._run_cycle(force=True)
    await hass.async_block_till_done()

    mock_writer.set_limit.assert_not_awaited()
    status = hass.states.get("sensor.steca_test_regelungs_status")
    assert "peak_power_wp" in status.state
