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

from .limit_control import LimitControl
from .modbus_writer import WriteNotSupported
from .regulation_math import RegulationError, RegulationInput, compute, target_export_w

_LOGGER = logging.getLogger(__name__)

# A failing write used to be retried every control cycle, which produced one
# full traceback per cycle in the log (the user saw a wall of identical
# "Schreibfehler Register 40217=97" entries). Consecutive failures now back
# off exponentially between these bounds, and the traceback is logged once.
_BACKOFF_START_S = 30.0
_BACKOFF_MAX_S = 900.0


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
        control: LimitControl,
        config: ControllerConfig,
    ) -> None:
        self.hass = hass
        # Write path (Modbus). Named `control` since v1.8.0 - it used to be
        # the web API coordinator, which no longer always exists.
        self.control = control
        self.config = config
        self._last_run: float = 0.0
        self._unsub_state = None
        self._unsub_timer = None
        # Letzte Diagnose-Info, wird von Sensoren als Attribut angezeigt
        self.last_reason: str = "noch kein Regelzyklus gelaufen"
        # Write failure handling. `write_failures` counts consecutive
        # failures, `_retry_after` is a monotonic deadline before which no
        # further write is attempted, and `write_blocked` latches when the
        # device has told us it cannot be written at all.
        self.write_failures: int = 0
        self.write_blocked: bool = False
        self._retry_after: float = 0.0
        self._logged_trace: bool = False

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
        notify = getattr(self.control, "async_update_listeners", None)
        if callable(notify):
            notify()

    async def _run_cycle(self, force: bool = False) -> None:
        if not self.control.regulation_enabled:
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
                    current_setpoint_pct=self.control.current_setpoint_pct,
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

        # The device has permanently refused writes - keep regulating the
        # numbers for diagnostics but stop hammering the Modbus interface.
        if self.write_blocked:
            self.last_reason = (
                f"{result.reason} – nicht geschrieben: Wechselrichter nimmt "
                f"keine Sollwerte über Modbus an"
            )
            self._notify()
            return

        # Still inside the backoff window after a previous failure.
        if now < self._retry_after:
            wartend = int(self._retry_after - now)
            self.last_reason = (
                f"{result.reason} – Schreibversuch ausgesetzt, erneuter "
                f"Versuch in {wartend}s ({self.write_failures} Fehler in Folge)"
            )
            self._notify()
            return

        _LOGGER.info("Abregelung: %s", result.reason)
        try:
            await self.control.async_set_limit(result.target_pct)
        except WriteNotSupported as err:
            # Permanent: every known strategy was rejected.
            self.write_blocked = True
            self.last_reason = f"Schreiben nicht möglich: {err}"
            _LOGGER.error(
                "Curtailment disabled - the inverter does not accept setpoint "
                "writes: %s",
                err,
            )
        except Exception as err:  # noqa: BLE001
            self._on_write_failure(err, result.reason, now)
        else:
            self._on_write_success()
        finally:
            self._notify()

    def _on_write_failure(self, err: Exception, reason: str, now: float) -> None:
        """Count the failure, widen the backoff, log without flooding."""
        self.write_failures += 1
        delay = min(_BACKOFF_START_S * (2 ** (self.write_failures - 1)), _BACKOFF_MAX_S)
        self._retry_after = now + delay
        self.last_reason = (
            f"Schreibfehler ({self.write_failures}. in Folge): {err} – "
            f"nächster Versuch in {int(delay)}s"
        )

        if not self._logged_trace:
            # Full context exactly once, so the cause stays diagnosable.
            self._logged_trace = True
            _LOGGER.exception(
                "Failed to set the power limit (%s). Further identical "
                "failures are logged as warnings with increasing backoff. "
                "Run test_scripts/probe_write.py to find out which write "
                "strategy this inverter accepts.",
                reason,
            )
        else:
            _LOGGER.warning(
                "Failed to set the power limit (%s consecutive): %s - "
                "retrying in %ss",
                self.write_failures,
                err,
                int(delay),
            )

    def _on_write_success(self) -> None:
        """Reset the failure state after a write got through."""
        if self.write_failures:
            _LOGGER.info(
                "Power limit write succeeded again after %s failed attempts",
                self.write_failures,
            )
        self.write_failures = 0
        self._retry_after = 0.0
        self._logged_trace = False
