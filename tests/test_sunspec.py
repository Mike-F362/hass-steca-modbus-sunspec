"""Tests der SunSpec-Registerdekodierung.

Die Registerwerte in test_modell_103_echte_registerwerte() stammen aus einem
echten Scan des Geräts (test_scripts/test_123.py, Modell 103 ab Register
40072). Sie sind der Regressionsschutz für Skalierungsfaktoren, Vorzeichen
und NaN-Behandlung.
"""
import pytest

from custom_components.steca_modbus.modbus_reader import _decode_points
from custom_components.steca_modbus.sunspec_models import (
    MODEL_1,
    MODEL_103,
    MODEL_160,
    MODEL_802,
)


def _nan_words(point_type):
    """SunSpec-Sentinel ('nicht implementiert') je Datentyp."""
    return {
        "uint16": [0xFFFF], "enum16": [0xFFFF], "bitfield16": [0xFFFF],
        "int16": [0x8000], "sunssf": [0x8000],
        "uint32": [0xFFFF, 0xFFFF], "int32": [0x8000, 0x0000],
        "bitfield32": [0xFFFF, 0xFFFF], "acc32": [0, 0],
    }.get(point_type, [0])


def _string_words(text, n_words):
    raw = text.encode("ascii").ljust(n_words * 2, b"\x00")
    return [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2)]


# ── Modell 103: echte Werte vom Gerät ────────────────────────────────────────

def test_modell_103_echte_registerwerte():
    regs = [0] * MODEL_103.fixed_length
    for offset, value in {
        0: 785, 1: 253, 2: 262, 3: 268, 4: 65534,        # A, AphA-C, A_SF=-2
        5: 65535, 6: 65535, 7: 65535,                    # PPVph* = NaN
        8: 2316, 9: 2299, 10: 2308, 11: 65535,           # PhVph*, V_SF=-1
        12: 2288, 13: 0,                                 # W, W_SF=0
        14: 5001, 15: 65534,                             # Hz, Hz_SF=-2
        16: 1846, 17: 0,                                 # VA, VA_SF=0
        18: 495, 19: 0,                                  # VAr, VAr_SF=0
        20: 1000, 21: 65533,                             # PF, PF_SF=-3
        25: 65535, 27: 65535,                            # DCA, DCV = NaN
        29: 1874, 30: 0,                                 # DCW, DCW_SF=0
        31: 567, 32: 502, 33: 535, 34: 0, 35: 65535,     # Temperaturen, Tmp_SF=-1
        36: 4, 37: 0,                                    # St=MPPT, StVnd
    }.items():
        regs[offset] = value

    result, _ = _decode_points(MODEL_103.points, regs)

    assert result["A"] == pytest.approx(7.85)
    assert result["AphA"] == pytest.approx(2.53)
    assert result["PhVphA"] == pytest.approx(231.6)
    assert result["PhVphB"] == pytest.approx(229.9)
    assert result["PhVphC"] == pytest.approx(230.8)
    assert result["W"] == 2288
    assert result["Hz"] == pytest.approx(50.01)
    assert result["VA"] == 1846
    assert result["VAr"] == 495
    assert result["PF"] == pytest.approx(1.0)
    assert result["DCW"] == 1874
    assert result["TmpCab"] == pytest.approx(56.7)
    assert result["TmpSnk"] == pytest.approx(50.2)
    assert result["St"] == "MPPT"
    # Nicht implementierte Register muessen None sein, nicht 6553.5
    assert result["PPVphAB"] is None
    assert result["DCA"] is None
    assert result["DCV"] is None


def test_modell_103_w_ist_die_ac_wirkleistung():
    """Dieses Feld dient als SunSpec-Fallback fuer die AC-Ausgangsleistung."""
    punkt = next(p for p in MODEL_103.points if p.key == "W")
    assert punkt.device_class == "power"
    assert punkt.unit == "W"
    assert punkt.sf == "W_SF"


def test_negative_wirkleistung_wird_als_int16_gelesen():
    """W ist int16 – Bezug aus dem Netz muss negativ herauskommen."""
    regs = [0] * MODEL_103.fixed_length
    regs[12] = 0xFFFF & -500   # W = -500
    regs[13] = 0               # W_SF = 0
    result, _ = _decode_points(MODEL_103.points, regs)
    assert result["W"] == -500


# ── Modell 1: Strings ────────────────────────────────────────────────────────

def test_modell_1_strings():
    regs = [0] * MODEL_1.fixed_length
    for i, w in enumerate(_string_words("Steca", 16)):
        regs[0 + i] = w
    for i, w in enumerate(_string_words("SCB", 16)):
        regs[16 + i] = w
    for i, w in enumerate(_string_words("01.29", 8)):
        regs[40 + i] = w
    for i, w in enumerate(_string_words("SN12345", 16)):
        regs[48 + i] = w
    regs[64] = 71

    result, _ = _decode_points(MODEL_1.points, regs)
    assert result["Mn"] == "Steca"
    assert result["Md"] == "SCB"
    assert result["Vr"] == "01.29"
    assert result["SN"] == "SN12345"
    assert result["DA"] == 71


# ── Modell 802: kein Speicher verbaut ────────────────────────────────────────

def test_modell_802_alles_nan_ergibt_none():
    """Der Steca hat keinen Speicher – der Block darf nichts vortaeuschen."""
    regs = [0] * MODEL_802.fixed_length
    for point in MODEL_802.points:
        for i, w in enumerate(_nan_words(point.type)):
            regs[point.offset + i] = w

    result, _ = _decode_points(MODEL_802.points, regs)
    assert result["SoC"] is None
    assert result["W"] is None
    assert result["V"] is None
    assert result["ChaSt"] is None


def test_modell_802_ist_standardmaessig_deaktiviert():
    assert MODEL_802.enabled_default is False
    assert MODEL_802.diagnostic is True


# ── Modell 160: Wiederholbloecke ─────────────────────────────────────────────

def test_modell_160_skalierungsfaktor_kommt_aus_dem_fixblock():
    fixed = [0] * MODEL_160.fixed_length
    fixed[1] = 0xFFFF   # DCV_SF = -1
    fixed[6] = 2        # N = 2 Tracker

    data, fixed_raw = _decode_points(MODEL_160.points, fixed)
    assert data["N"] == 2

    modul = [1] + [0] * 8 + [120, 3800, 456, 0, 0, 0, 0, 33, 4, 0, 0]
    result, _ = _decode_points(
        MODEL_160.repeating_points, modul, sf_overrides=fixed_raw
    )
    # 3800 * 10^-1 = 380.0 V – der SF steht im Fixblock, nicht im Wiederholblock
    assert result["DCV"] == pytest.approx(380.0)
    assert result["DCSt"] == "MPPT"


def test_modell_160_fehlerhafter_tracker_wird_none():
    """Einzelne nicht lesbare Register duerfen den Block nicht sprengen."""
    fixed = [0] * MODEL_160.fixed_length
    fixed[6] = 1
    _data, fixed_raw = _decode_points(MODEL_160.points, fixed)

    result, _ = _decode_points(
        MODEL_160.repeating_points, [None] * 20, sf_overrides=fixed_raw
    )
    assert result["DCV"] is None
    assert result["DCW"] is None


# ── Allgemein ────────────────────────────────────────────────────────────────

def test_zu_kurzer_registerblock_ergibt_none_statt_absturz():
    result, _ = _decode_points(MODEL_103.points, [0, 0, 0])
    assert result["TmpCab"] is None
    assert result["St"] is None
