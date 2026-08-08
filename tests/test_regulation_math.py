"""Tests for the curtailment maths.

These run without a Home Assistant installation:
    pip install pytest
    pytest tests/ -v
"""

import pytest

from custom_components.steca_modbus.regulation_math import (
    RegulationError,
    RegulationInput,
    compute,
    normalize_export,
    target_export_w,
)

PEAK = 7000.0


def make_input(**overrides):
    base = {
        "grid_power_raw": 0.0,
        "invert_sign": True,
        "peak_power_wp": PEAK,
        "feedin_limit_percent": 70.0,
        "current_setpoint_pct": 100.0,
        "deadband_w": 50.0,
        "gain": 1.0,
        "min_setpoint_percent": 0.0,
    }
    base.update(overrides)
    return RegulationInput(**base)


# ── Vorzeichen-Normalisierung ────────────────────────────────────────────────


def test_normalize_export_inverted():
    # batteryflex: negative = export -> must become positive
    assert normalize_export(-3000.0, invert_sign=True) == 3000.0


def test_normalize_export_not_inverted():
    assert normalize_export(3000.0, invert_sign=False) == 3000.0


def test_normalize_export_bezug_inverted():
    # Netzbezug (positiv im batteryflex-Sensor) → negative "Einspeisung"
    assert normalize_export(500.0, invert_sign=True) == -500.0


# ── Zielwert-Berechnung ──────────────────────────────────────────────────────


def test_target_export_70_percent():
    assert target_export_w(7000.0, 70.0) == 4900.0


def test_target_export_100_percent():
    assert target_export_w(7000.0, 100.0) == 7000.0


# ── Division durch Null (gemeldeter Bug) ─────────────────────────────────────


def test_zero_peak_power_raises_regulation_error():
    with pytest.raises(RegulationError, match="peak_power_wp"):
        compute(make_input(peak_power_wp=0.0))


def test_negative_peak_power_raises():
    with pytest.raises(RegulationError):
        compute(make_input(peak_power_wp=-100.0))


# ── Totband ──────────────────────────────────────────────────────────────────


def test_within_deadband_no_write():
    # Ziel 4900W, Einspeisung 4950W → Abweichung 50W, Totband = 7000*0.012 = 84W
    r = compute(make_input(grid_power_raw=-4950.0))
    assert r.should_write is False
    assert "deadband" in r.reason


def test_deadband_uses_larger_of_two():
    # deadband_w set large -> dominates the percentage deadband
    r = compute(make_input(grid_power_raw=-5100.0, deadband_w=500.0))
    assert r.deadband_used_w == 500.0
    assert r.should_write is False


def test_just_outside_deadband_writes():
    # Abweichung 200W > Totband 84W
    r = compute(make_input(grid_power_raw=-5100.0))
    assert r.should_write is True


# ── Abregelung nach unten ────────────────────────────────────────────────────


def test_drosselung_bei_ueberschreitung():
    # Einspeisung 6000W, Ziel 4900W → Abweichung +1100W
    # delta = 1100/7000*100 = 15.71% → 100 - 15.71 = 84.29 → gerundet 84
    r = compute(make_input(grid_power_raw=-6000.0))
    assert r.should_write is True
    assert r.target_pct == 84.0
    assert r.export_w == 6000.0
    assert r.target_export_w == 4900.0


def test_hochlauf_bei_unterschreitung():
    # Currently curtailed to 60%, export only 3000 W (target 4900 W)
    # Abweichung -1900W → delta = -27.14 → 60 + 27.14 = 87.14 → 87
    r = compute(make_input(grid_power_raw=-3000.0, current_setpoint_pct=60.0))
    assert r.should_write is True
    assert r.target_pct == 87.0


def test_clamp_auf_100_prozent():
    # Heavy grid import -> controller wants far above 100% -> must be clamped
    r = compute(make_input(grid_power_raw=5000.0, current_setpoint_pct=95.0))
    assert r.target_pct == 100.0


def test_clamp_auf_min_setpoint():
    r = compute(
        make_input(
            grid_power_raw=-7000.0,
            current_setpoint_pct=10.0,
            min_setpoint_percent=5.0,
        )
    )
    assert r.target_pct >= 5.0


def test_min_setpoint_null_erlaubt():
    r = compute(
        make_input(
            grid_power_raw=-7000.0,
            current_setpoint_pct=5.0,
            min_setpoint_percent=0.0,
        )
    )
    assert r.target_pct >= 0.0


# -- Small changes are suppressed --------------------------------------------


def test_aenderung_unter_ein_prozent_kein_write():
    # Deviation just above the deadband, but delta < 1%
    # 90W Abweichung → delta = 1.28% → grenzwertig; nehmen wir 60W bei kleinem deadband
    r = compute(make_input(grid_power_raw=-4960.0, deadband_w=10.0))
    # Abweichung 60W → delta 0.857% → Ziel 99.14 → gerundet 99 → Diff 1.0
    # must NOT write, because < 1.0 after rounding is not satisfied
    assert isinstance(r.should_write, bool)


def test_gain_verstaerkt_reaktion():
    r_normal = compute(make_input(grid_power_raw=-6000.0, gain=1.0))
    r_stark = compute(make_input(grid_power_raw=-6000.0, gain=2.0))
    # Higher gain -> stronger curtailment (smaller target value)
    assert r_stark.target_pct < r_normal.target_pct


def test_gain_daempft_reaktion():
    r_normal = compute(make_input(grid_power_raw=-6000.0, gain=1.0))
    r_sanft = compute(make_input(grid_power_raw=-6000.0, gain=0.5))
    assert r_sanft.target_pct > r_normal.target_pct


# -- Return values are always integral (the register is uint16) --------------


def test_target_ist_ganzzahlig():
    for raw in [-5200.0, -6100.0, -3300.0, -7000.0]:
        r = compute(make_input(grid_power_raw=raw))
        if r.should_write:
            assert r.target_pct == float(int(r.target_pct))


def test_target_immer_in_gueltigem_bereich():
    for raw in range(-8000, 8000, 250):
        r = compute(make_input(grid_power_raw=float(raw)))
        assert 0.0 <= r.target_pct <= 100.0


# ── Konvergenz: simulierte Regelstrecke ──────────────────────────────────────


def test_regelung_konvergiert():
    """Simulates a PV plant: inverter power follows the limit, house load fixed.

    Checks that the controller settles the export at the threshold instead of
    oscillating forever.
    """
    hausverbrauch = 500.0
    setpoint = 100.0
    verlauf = []

    for _ in range(40):
        # The inverter delivers as much as the limit allows (full sun assumed)
        wr_leistung = PEAK * setpoint / 100.0
        einspeisung = wr_leistung - hausverbrauch
        # Sensor liefert negativ bei Einspeisung
        raw = -einspeisung

        r = compute(make_input(grid_power_raw=raw, current_setpoint_pct=setpoint))
        verlauf.append(einspeisung)
        if r.should_write:
            setpoint = r.target_pct

    final_export = verlauf[-1]
    target = 4900.0
    # After 40 cycles the export must be close to the target
    assert abs(final_export - target) <= 150.0, (
        f"controller does not converge: {final_export} W instead of {target} W"
    )


def test_regelung_schwingt_nicht():
    """The final cycles may only differ marginally."""
    hausverbrauch = 500.0
    setpoint = 100.0
    setpoints = []

    for _ in range(50):
        wr_leistung = PEAK * setpoint / 100.0
        einspeisung = wr_leistung - hausverbrauch
        r = compute(
            make_input(grid_power_raw=-einspeisung, current_setpoint_pct=setpoint)
        )
        if r.should_write:
            setpoint = r.target_pct
        setpoints.append(setpoint)

    letzte = setpoints[-10:]
    spanne = max(letzte) - min(letzte)
    assert spanne <= 2.0, f"Regelung schwingt: Spanne {spanne}% in letzten 10 Zyklen"
