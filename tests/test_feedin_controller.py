"""Tests des Reglers inkl. HA-Anbindung (Sensor lesen, Throttling, Schreiben).

Home Assistant wird minimal gestubbt, damit die Tests ohne HA-Installation laufen.
"""
from unittest.mock import AsyncMock

import pytest

from custom_components.steca_modbus.feedin_controller import (
    ControllerConfig,
    FeedInController,
)


# ── Test-Doubles ─────────────────────────────────────────────────────────────
class FakeState:
    def __init__(self, state):
        self.state = state


class FakeStates:
    def __init__(self):
        self._data = {}

    def set(self, entity_id, value):
        self._data[entity_id] = FakeState(str(value))

    def remove(self, entity_id):
        self._data.pop(entity_id, None)

    def get(self, entity_id):
        return self._data.get(entity_id)


class FakeHass:
    def __init__(self):
        self.states = FakeStates()

    def async_create_task(self, coro):
        coro.close()


class FakeCoordinator:
    def __init__(self):
        self.current_setpoint_pct = 100.0
        self.regulation_enabled = True
        self.async_set_limit = AsyncMock(side_effect=self._set)

    async def _set(self, pct):
        self.current_setpoint_pct = float(round(pct))


SENSOR = "sensor.batteryflex_net_power"


def make_controller(**cfg_overrides):
    hass = FakeHass()
    coord = FakeCoordinator()
    cfg = dict(
        grid_sensor_entity_id=SENSOR,
        invert_grid_sign=True,
        peak_power_wp=7000.0,
        feedin_limit_percent=70.0,
        deadband_w=50.0,
        gain=1.0,
        min_setpoint_percent=0,
        control_interval=10,
    )
    cfg.update(cfg_overrides)
    ctrl = FeedInController(hass, coord, ControllerConfig(**cfg))
    return ctrl, hass, coord


# ── Tests ────────────────────────────────────────────────────────────────────

async def test_drosselt_bei_ueberschreitung():
    ctrl, hass, coord = make_controller()
    hass.states.set(SENSOR, -6000)  # 6000W Einspeisung, Ziel 4900W
    await ctrl._run_cycle(force=True)
    coord.async_set_limit.assert_awaited_once()
    assert coord.current_setpoint_pct == 84.0


async def test_kein_schreiben_innerhalb_totband():
    ctrl, hass, coord = make_controller()
    hass.states.set(SENSOR, -4950)  # nur 50W über Ziel, Totband 84W
    await ctrl._run_cycle(force=True)
    coord.async_set_limit.assert_not_awaited()


async def test_kein_schreiben_wenn_regelung_deaktiviert():
    ctrl, hass, coord = make_controller()
    coord.regulation_enabled = False
    hass.states.set(SENSOR, -6000)
    await ctrl._run_cycle(force=True)
    coord.async_set_limit.assert_not_awaited()
    assert "deaktiviert" in ctrl.last_reason


async def test_kein_absturz_bei_fehlendem_sensor():
    ctrl, hass, coord = make_controller()
    hass.states.remove(SENSOR)
    await ctrl._run_cycle(force=True)
    coord.async_set_limit.assert_not_awaited()
    assert "nicht gefunden" in ctrl.last_reason


async def test_kein_absturz_bei_unavailable():
    ctrl, hass, coord = make_controller()
    hass.states.set(SENSOR, "unavailable")
    await ctrl._run_cycle(force=True)
    coord.async_set_limit.assert_not_awaited()
    assert "unavailable" in ctrl.last_reason


async def test_kein_absturz_bei_nicht_numerischem_wert():
    ctrl, hass, coord = make_controller()
    hass.states.set(SENSOR, "kaputt")
    await ctrl._run_cycle(force=True)
    coord.async_set_limit.assert_not_awaited()
    assert "nicht numerisch" in ctrl.last_reason


async def test_peak_power_null_wirft_keine_exception():
    """Gemeldeter Bug: 'Division durch null' beim Ändern der Schwelle."""
    ctrl, hass, coord = make_controller(peak_power_wp=0.0)
    hass.states.set(SENSOR, -6000)
    await ctrl._run_cycle(force=True)  # darf NICHT werfen
    coord.async_set_limit.assert_not_awaited()
    assert "peak_power_wp" in ctrl.last_reason


async def test_schwelle_aendern_mit_peak_null_wirft_nicht():
    """Exakt der gemeldete Ablauf: numerische Schwelle im UI ändern."""
    ctrl, hass, coord = make_controller(peak_power_wp=0.0)
    hass.states.set(SENSOR, -3000)
    await ctrl.async_set_feedin_limit_percent(60.0)  # darf NICHT werfen
    assert ctrl.config.feedin_limit_percent == 60.0


async def test_schwelle_aendern_loest_sofort_regelung_aus():
    ctrl, hass, coord = make_controller()
    hass.states.set(SENSOR, -6000)
    await ctrl.async_set_feedin_limit_percent(50.0)
    # Ziel jetzt 3500W statt 4900W → stärkere Drosselung
    coord.async_set_limit.assert_awaited_once()
    assert coord.current_setpoint_pct < 84.0


async def test_throttling_blockt_zu_schnelle_zyklen():
    ctrl, hass, coord = make_controller(control_interval=10)
    hass.states.set(SENSOR, -6000)
    await ctrl._run_cycle()          # erster Lauf: geht durch
    assert coord.async_set_limit.await_count == 1
    hass.states.set(SENSOR, -6500)
    await ctrl._run_cycle()          # sofort danach: geblockt
    assert coord.async_set_limit.await_count == 1


async def test_force_umgeht_throttling():
    ctrl, hass, coord = make_controller(control_interval=10)
    hass.states.set(SENSOR, -6000)
    await ctrl._run_cycle()
    hass.states.set(SENSOR, -6800)
    await ctrl._run_cycle(force=True)
    assert coord.async_set_limit.await_count == 2


async def test_schreibfehler_wird_abgefangen():
    ctrl, hass, coord = make_controller()
    coord.async_set_limit = AsyncMock(side_effect=OSError("Modbus weg"))
    hass.states.set(SENSOR, -6000)
    await ctrl._run_cycle(force=True)  # darf NICHT werfen
    assert "Schreibfehler" in ctrl.last_reason


async def test_target_export_w_bei_peak_null():
    ctrl, _, _ = make_controller(peak_power_wp=0.0)
    assert ctrl.target_export_w == 0.0


async def test_hochlauf_wenn_einspeisung_faellt():
    ctrl, hass, coord = make_controller()
    coord.current_setpoint_pct = 50.0
    hass.states.set(SENSOR, -1000)  # weit unter Ziel
    await ctrl._run_cycle(force=True)
    assert coord.current_setpoint_pct > 50.0


async def test_netzbezug_fuehrt_zu_hochlauf():
    ctrl, hass, coord = make_controller()
    coord.current_setpoint_pct = 60.0
    hass.states.set(SENSOR, 800)  # positiv = Bezug bei invert_sign=True
    await ctrl._run_cycle(force=True)
    assert coord.current_setpoint_pct > 60.0
