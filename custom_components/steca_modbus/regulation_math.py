"""Reine Regelungs-Mathematik – bewusst ohne Home-Assistant-Abhängigkeiten.

Diese Trennung erlaubt es, die komplette Regellogik mit normalen pytest-Tests
zu prüfen, ohne eine HA-Instanz hochzufahren (siehe tests/test_regulation_math.py).
"""
from __future__ import annotations

from dataclasses import dataclass


class RegulationError(ValueError):
    """Ungültige Regelungsparameter (z. B. Anlagenleistung 0)."""


@dataclass(frozen=True)
class RegulationInput:
    grid_power_raw: float      # Rohwert des Netz-Sensors
    invert_sign: bool          # True: negativ = Einspeisung
    peak_power_wp: float       # WR-/Anlagen-Nennleistung
    feedin_limit_percent: float
    current_setpoint_pct: float
    deadband_w: float
    gain: float
    min_setpoint_percent: float


@dataclass(frozen=True)
class RegulationResult:
    should_write: bool
    target_pct: float
    einspeisung_w: float
    target_export_w: float
    abweichung_w: float
    deadband_used_w: float
    reason: str


def normalize_export(raw: float, invert_sign: bool) -> float:
    """Normalisiert den Sensorwert auf: positiv = Einspeisung ins Netz."""
    return -raw if invert_sign else raw


def target_export_w(peak_power_wp: float, feedin_limit_percent: float) -> float:
    return peak_power_wp * feedin_limit_percent / 100.0


def compute(inp: RegulationInput) -> RegulationResult:
    """Berechnet den neuen Sollwert.

    Formel entspricht der erprobten HA-Automation:
        abweichung = einspeisung - ziel
        delta_pct  = abweichung / peak_power_wp * 100 * gain
        ziel_pct   = aktuell - delta_pct   (geklemmt auf [min, 100])

    Totband: max(peak_power_wp * 1.2 %, deadband_w)
    """
    if inp.peak_power_wp <= 0:
        raise RegulationError(
            "Anlagenleistung (peak_power_wp) muss > 0 sein, ist "
            f"{inp.peak_power_wp}. Bitte in den Integrations-Optionen setzen."
        )

    einspeisung = normalize_export(inp.grid_power_raw, inp.invert_sign)
    ziel_w = target_export_w(inp.peak_power_wp, inp.feedin_limit_percent)
    abweichung = einspeisung - ziel_w

    deadband = max(inp.peak_power_wp * 0.012, inp.deadband_w)

    if abs(abweichung) <= deadband:
        return RegulationResult(
            should_write=False,
            target_pct=inp.current_setpoint_pct,
            einspeisung_w=einspeisung,
            target_export_w=ziel_w,
            abweichung_w=abweichung,
            deadband_used_w=deadband,
            reason=f"innerhalb Totband (|{abweichung:.0f}W| <= {deadband:.0f}W)",
        )

    delta = abweichung / inp.peak_power_wp * 100.0 * inp.gain
    unclamped = inp.current_setpoint_pct - delta
    target = max(float(inp.min_setpoint_percent), min(100.0, unclamped))

    # Runden auf ganze Prozent – das Register akzeptiert nur uint16 ohne Nachkomma
    target = float(round(target))

    if abs(target - inp.current_setpoint_pct) < 1.0:
        return RegulationResult(
            should_write=False,
            target_pct=inp.current_setpoint_pct,
            einspeisung_w=einspeisung,
            target_export_w=ziel_w,
            abweichung_w=abweichung,
            deadband_used_w=deadband,
            reason=(
                f"Änderung < 1% (aktuell {inp.current_setpoint_pct:.0f}%, "
                f"berechnet {target:.0f}%)"
            ),
        )

    return RegulationResult(
        should_write=True,
        target_pct=target,
        einspeisung_w=einspeisung,
        target_export_w=ziel_w,
        abweichung_w=abweichung,
        deadband_used_w=deadband,
        reason=(
            f"Einspeisung {einspeisung:.0f}W vs Ziel {ziel_w:.0f}W "
            f"(Abw. {abweichung:+.0f}W) → {inp.current_setpoint_pct:.0f}% "
            f"→ {target:.0f}%"
        ),
    )
