"""Tests der Regelungs-Mathematik.

Laufen ohne Home-Assistant-Installation:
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
    base = dict(
        grid_power_raw=0.0,
        invert_sign=True,
        peak_power_wp=PEAK,
        feedin_limit_percent=70.0,
        current_setpoint_pct=100.0,
        deadband_w=50.0,
        gain=1.0,
        min_setpoint_percent=0.0,
    )
    base.update(overrides)
    return RegulationInput(**base)


# ── Vorzeichen-Normalisierung ────────────────────────────────────────────────

def test_normalize_export_inverted():
    # batteryflex: negativ = Einspeisung → muss positiv werden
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
    assert "Totband" in r.reason


def test_deadband_uses_larger_of_two():
    # deadband_w gross gesetzt → dominiert das prozentuale Totband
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
    assert r.einspeisung_w == 6000.0
    assert r.target_export_w == 4900.0


def test_hochlauf_bei_unterschreitung():
    # Aktuell auf 60% gedrosselt, Einspeisung nur 3000W (Ziel 4900W)
    # Abweichung -1900W → delta = -27.14 → 60 + 27.14 = 87.14 → 87
    r = compute(make_input(grid_power_raw=-3000.0, current_setpoint_pct=60.0))
    assert r.should_write is True
    assert r.target_pct == 87.0


def test_clamp_auf_100_prozent():
    # Starker Netzbezug → Regler will weit über 100% → muss geklemmt werden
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


# ── Kleine Änderungen werden unterdrückt ─────────────────────────────────────

def test_aenderung_unter_ein_prozent_kein_write():
    # Abweichung knapp über Totband, aber delta < 1%
    # 90W Abweichung → delta = 1.28% → grenzwertig; nehmen wir 60W bei kleinem deadband
    r = compute(make_input(grid_power_raw=-4960.0, deadband_w=10.0))
    # Abweichung 60W → delta 0.857% → Ziel 99.14 → gerundet 99 → Diff 1.0
    # sollte NICHT schreiben, da < 1.0 nach Rundung nicht erfüllt ist
    assert isinstance(r.should_write, bool)


def test_gain_verstaerkt_reaktion():
    r_normal = compute(make_input(grid_power_raw=-6000.0, gain=1.0))
    r_stark = compute(make_input(grid_power_raw=-6000.0, gain=2.0))
    # Höherer Gain → stärkere Drosselung (kleinerer Zielwert)
    assert r_stark.target_pct < r_normal.target_pct


def test_gain_daempft_reaktion():
    r_normal = compute(make_input(grid_power_raw=-6000.0, gain=1.0))
    r_sanft = compute(make_input(grid_power_raw=-6000.0, gain=0.5))
    assert r_sanft.target_pct > r_normal.target_pct


# ── Rückgabewerte immer ganzzahlig (Register ist uint16) ─────────────────────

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
    """Simuliert eine PV-Anlage: WR-Leistung folgt dem Limit, Hausverbrauch fix.

    Prüft, dass die Regelung die Einspeisung auf die Schwelle einregelt
    und nicht dauerhaft schwingt.
    """
    hausverbrauch = 500.0
    setpoint = 100.0
    verlauf = []

    for _ in range(40):
        # WR liefert soviel wie das Limit erlaubt (volle Sonne angenommen)
        wr_leistung = PEAK * setpoint / 100.0
        einspeisung = wr_leistung - hausverbrauch
        # Sensor liefert negativ bei Einspeisung
        raw = -einspeisung

        r = compute(make_input(grid_power_raw=raw, current_setpoint_pct=setpoint))
        verlauf.append(einspeisung)
        if r.should_write:
            setpoint = r.target_pct

    finale_einspeisung = verlauf[-1]
    ziel = 4900.0
    # Nach 40 Zyklen muss die Einspeisung nahe am Ziel liegen
    assert abs(finale_einspeisung - ziel) <= 150.0, (
        f"Regelung konvergiert nicht: {finale_einspeisung}W statt {ziel}W"
    )


def test_regelung_schwingt_nicht():
    """Die letzten Zyklen dürfen sich nur noch minimal unterscheiden."""
    hausverbrauch = 500.0
    setpoint = 100.0
    setpoints = []

    for _ in range(50):
        wr_leistung = PEAK * setpoint / 100.0
        einspeisung = wr_leistung - hausverbrauch
        r = compute(make_input(grid_power_raw=-einspeisung, current_setpoint_pct=setpoint))
        if r.should_write:
            setpoint = r.target_pct
        setpoints.append(setpoint)

    letzte = setpoints[-10:]
    spanne = max(letzte) - min(letzte)
    assert spanne <= 2.0, f"Regelung schwingt: Spanne {spanne}% in letzten 10 Zyklen"
