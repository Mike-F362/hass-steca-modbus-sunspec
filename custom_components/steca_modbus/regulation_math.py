"""Pure control arithmetic, deliberately free of Home Assistant imports.

Diese Trennung erlaubt es, die komplette Regellogik mit normalen pytest-Tests
or a running Home Assistant (see tests/test_regulation_math.py).
"""

from __future__ import annotations

from dataclasses import dataclass


class RegulationError(ValueError):
    """Invalid control parameters, e.g. a plant power of zero."""


@dataclass(frozen=True)
class RegulationInput:
    """One snapshot of everything the control law needs."""

    grid_power_raw: float  # Rohwert des Netz-Sensors
    invert_sign: bool  # True: negativ = Einspeisung
    peak_power_wp: float  # WR-/Anlagen-Nennleistung
    feedin_limit_percent: float
    current_setpoint_pct: float
    deadband_w: float
    gain: float
    min_setpoint_percent: float


@dataclass(frozen=True)
class RegulationResult:
    """What the control law decided for this cycle."""

    should_write: bool
    target_pct: float
    export_w: float
    target_export_w: float
    deviation_w: float
    deadband_used_w: float
    reason: str


def normalize_export(raw: float, invert_sign: bool) -> float:
    """Normalisiert den Sensorwert auf: positiv = Einspeisung ins Netz."""
    return -raw if invert_sign else raw


def target_export_w(peak_power_wp: float, feedin_limit_percent: float) -> float:
    """Return the export limit in watts for a plant rating and a threshold."""
    return peak_power_wp * feedin_limit_percent / 100.0


def compute(inp: RegulationInput) -> RegulationResult:
    """Berechnet den neuen Sollwert.

    Formel entspricht der erprobten HA-Automation:
        deviation = export_w - target
        delta_pct  = deviation / peak_power_wp * 100 * gain
        ziel_pct   = aktuell - delta_pct   (geklemmt auf [min, 100])

    Totband: max(peak_power_wp * 1.2 %, deadband_w)
    """
    if inp.peak_power_wp <= 0:
        raise RegulationError(
            "Anlagenleistung (peak_power_wp) muss > 0 sein, ist "
            f"{inp.peak_power_wp}. Bitte in den Integrations-Optionen setzen."
        )

    export_w = normalize_export(inp.grid_power_raw, inp.invert_sign)
    target_w = target_export_w(inp.peak_power_wp, inp.feedin_limit_percent)
    deviation = export_w - target_w

    deadband = max(inp.peak_power_wp * 0.012, inp.deadband_w)

    if abs(deviation) <= deadband:
        return RegulationResult(
            should_write=False,
            target_pct=inp.current_setpoint_pct,
            export_w=export_w,
            target_export_w=target_w,
            deviation_w=deviation,
            deadband_used_w=deadband,
            reason=f"within deadband (|{deviation:.0f} W| <= {deadband:.0f} W)",
        )

    delta = deviation / inp.peak_power_wp * 100.0 * inp.gain
    unclamped = inp.current_setpoint_pct - delta
    target = max(float(inp.min_setpoint_percent), min(100.0, unclamped))

    # Runden auf ganze Prozent – das Register akzeptiert nur uint16 ohne Nachkomma
    target = float(round(target))

    if abs(target - inp.current_setpoint_pct) < 1.0:
        return RegulationResult(
            should_write=False,
            target_pct=inp.current_setpoint_pct,
            export_w=export_w,
            target_export_w=target_w,
            deviation_w=deviation,
            deadband_used_w=deadband,
            reason=(
                f"change < 1% (currently {inp.current_setpoint_pct:.0f}%, "
                f"berechnet {target:.0f}%)"
            ),
        )

    return RegulationResult(
        should_write=True,
        target_pct=target,
        export_w=export_w,
        target_export_w=target_w,
        deviation_w=deviation,
        deadband_used_w=deadband,
        reason=(
            f"feed-in {export_w:.0f} W vs target {target_w:.0f} W "
            f"(deviation {deviation:+.0f} W) -> {inp.current_setpoint_pct:.0f}% "
            f"→ {target:.0f}%"
        ),
    )
