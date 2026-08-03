"""Proportionalregler für die dynamische Einspeisebegrenzung.

Die eigentliche Rechenlogik liegt in regulation_math.py (dort auch getestet).
Diese Klasse kümmert sich nur um HA-Anbindung: Trigger, Throttling, Schreiben.

Startverhalten: WR läuft ungedrosselt (100 %). Erst wenn die gemessene
Einspeisung die Schwelle überschreitet, wird gedrosselt.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import timedelta

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)

from .coordinator import StecaCoordinator
from .regulation_math import RegulationError, RegulationInput, compute, target_export_w

_LOGGER = logging.getLogger(__name__)


@dataclass
class ControllerConfig:
    grid_sensor_entity_id: str
    invert_grid_sign: bool
    peak_power_wp: float
    feedin_limit_percent: float
    deadband_w: float
    gain: float
    min_setpoint_percent: int
    control_interval: int


class FeedInController:
    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: StecaCoordinator,
        config: ControllerConfig,
    ) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self.config = config
        self._last_run: float = 0.0
        self._unsub_state = None
        self._unsub_timer = None
        # Letzte Diagnose-Info, wird von Sensoren als Attribut angezeigt
        self.last_reason: str = "noch kein Regelzyklus gelaufen"

    @property
    def target_export_w(self) -> float:
        if self.config.peak_power_wp <= 0:
            return 0.0
        return target_export_w(
            self.config.peak_power_wp, self.config.feedin_limit_percent
        )

    async def async_start(self) -> None:
        if self.config.peak_power_wp <= 0:
            _LOGGER.error(
                "Anlagenleistung ist %s Wp – die Regelung ist damit deaktiviert. "
                "Bitte unter Einstellungen → Geräte & Dienste → Konfigurieren "
                "einen Wert > 0 eintragen.",
                self.config.peak_power_wp,
            )
            self.last_reason = "Anlagenleistung (Wp) ist 0 – Regelung inaktiv"
        else:
            _LOGGER.info(
                "FeedInController gestartet. Sensor=%s, Schwelle=%.0fW "
                "(%.0f%% von %.0fWp), Totband=%.0fW, Gain=%.2f, Zyklus=%ss. "
                "WR startet ungedrosselt (100%%).",
                self.config.grid_sensor_entity_id,
                self.target_export_w,
                self.config.feedin_limit_percent,
                self.config.peak_power_wp,
                max(self.config.peak_power_wp * 0.012, self.config.deadband_w),
                self.config.gain,
                self.config.control_interval,
            )

        if not self.hass.states.get(self.config.grid_sensor_entity_id):
            _LOGGER.warning(
                "Netz-Sensor %s existiert (noch) nicht. Die Regelung bleibt "
                "wirkungslos, bis der Sensor Werte liefert.",
                self.config.grid_sensor_entity_id,
            )

        self._unsub_state = async_track_state_change_event(
            self.hass, [self.config.grid_sensor_entity_id], self._on_grid_update
        )
        self._unsub_timer = async_track_time_interval(
            self.hass, self._on_timer, timedelta(seconds=self.config.control_interval)
        )

    async def async_stop(self) -> None:
        if self._unsub_state:
            self._unsub_state()
            self._unsub_state = None
        if self._unsub_timer:
            self._unsub_timer()
            self._unsub_timer = None

    @callback
    def _on_grid_update(self, _event) -> None:
        self.hass.async_create_task(self._run_cycle())

    @callback
    def _on_timer(self, _now) -> None:
        self.hass.async_create_task(self._run_cycle())

    async def async_set_feedin_limit_percent(self, percent: float) -> None:
        """Live-Änderung der Schwelle über das Dashboard-Entity."""
        self.config.feedin_limit_percent = percent
        _LOGGER.info("Einspeisegrenze auf %.0f%% geändert", percent)
        await self._run_cycle(force=True)

    def _read_grid_sensor(self) -> float | None:
        state = self.hass.states.get(self.config.grid_sensor_entity_id)
        if state is None:
            self.last_reason = f"Sensor {self.config.grid_sensor_entity_id} nicht gefunden"
            return None
        if state.state in ("unknown", "unavailable", "", None):
            self.last_reason = f"Sensor liefert '{state.state}'"
            return None
        try:
            return float(state.state)
        except (TypeError, ValueError):
            self.last_reason = f"Sensorwert nicht numerisch: '{state.state}'"
            return None

    def _notify(self) -> None:
        """Entities über neuen Regelungs-Status informieren."""
        notify = getattr(self.coordinator, "async_update_listeners", None)
        if callable(notify):
            notify()

    async def _run_cycle(self, force: bool = False) -> None:
        if not self.coordinator.regulation_enabled:
            self.last_reason = "Regelung per Schalter deaktiviert"
            self._notify()
            return

        now = time.monotonic()
        min_interval = max(1.0, self.config.control_interval / 2)
        if not force and (now - self._last_run) < min_interval:
            return
        self._last_run = now

        raw = self._read_grid_sensor()
        if raw is None:
            _LOGGER.debug("Regelzyklus übersprungen: %s", self.last_reason)
            self._notify()
            return

        try:
            result = compute(
                RegulationInput(
                    grid_power_raw=raw,
                    invert_sign=self.config.invert_grid_sign,
                    peak_power_wp=self.config.peak_power_wp,
                    feedin_limit_percent=self.config.feedin_limit_percent,
                    current_setpoint_pct=self.coordinator.current_setpoint_pct,
                    deadband_w=self.config.deadband_w,
                    gain=self.config.gain,
                    min_setpoint_percent=float(self.config.min_setpoint_percent),
                )
            )
        except RegulationError as err:
            self.last_reason = str(err)
            _LOGGER.error("Regelung nicht möglich: %s", err)
            self._notify()
            return

        self.last_reason = result.reason
        self._notify()

        if not result.should_write:
            _LOGGER.debug("Kein Schreibvorgang: %s", result.reason)
            return

        _LOGGER.info("Abregelung: %s", result.reason)
        try:
            await self.coordinator.async_set_limit(result.target_pct)
        except Exception as err:  # noqa: BLE001
            self.last_reason = f"Schreibfehler: {err}"
            _LOGGER.exception("Fehler beim Setzen des Limits")
        finally:
            self._notify()
