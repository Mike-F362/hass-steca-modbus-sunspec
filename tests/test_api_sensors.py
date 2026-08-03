"""Tests des Web-API-Sensorkatalogs.

Prüft, dass der Katalog in sich stimmig ist und auf dem echten Gerät die
erwarteten Entities ergibt (Gegenstück zu den Sensoren, die die offizielle
Kostal-Integration anlegt).
"""
import pytest

from custom_components.steca_modbus.api_sensors import (
    API_SENSOR_CATALOG,
    MODULE_AC,
    MODULE_LOCAL,
    MODULE_STAT,
    MODULE_VIRT,
    matching_definitions,
)
from custom_components.steca_modbus.combined_sensors import COVERED_API_KEYS
from tests.test_kostal_api import REAL_PROCESS_DATA

GUELTIGE_DEVICE_CLASSES = {
    None, "power", "energy", "temperature", "frequency", "current", "voltage",
    "apparent_power", "reactive_power", "power_factor", "battery",
}
GUELTIGE_STATE_CLASSES = {None, "measurement", "total_increasing", "total"}


# ── Katalog-Konsistenz ───────────────────────────────────────────────────────

def test_schluessel_sind_eindeutig():
    keys = [d.key for d in API_SENSOR_CATALOG]
    doppelt = {k for k in keys if keys.count(k) > 1}
    assert not doppelt, f"doppelte Schluessel: {sorted(doppelt)}"


def test_namen_sind_eindeutig():
    namen = [d.name for d in API_SENSOR_CATALOG]
    doppelt = {n for n in namen if namen.count(n) > 1}
    assert not doppelt, f"doppelte Namen: {sorted(doppelt)}"


@pytest.mark.parametrize("definition", API_SENSOR_CATALOG, ids=lambda d: d.key)
def test_device_und_state_class_sind_gueltig(definition):
    assert definition.device_class in GUELTIGE_DEVICE_CLASSES
    assert definition.state_class in GUELTIGE_STATE_CLASSES


@pytest.mark.parametrize("definition", API_SENSOR_CATALOG, ids=lambda d: d.key)
def test_energie_sensoren_sind_konsistent(definition):
    """Energie -> kWh, total_increasing und Wh-Umrechnung."""
    if definition.device_class != "energy":
        return
    assert definition.unit == "kWh"
    assert definition.state_class == "total_increasing"
    assert definition.factor == pytest.approx(0.001)


@pytest.mark.parametrize("definition", API_SENSOR_CATALOG, ids=lambda d: d.key)
def test_leistungssensoren_sind_konsistent(definition):
    if definition.device_class != "power":
        return
    assert definition.unit == "W"
    assert definition.state_class == "measurement"


def test_key_setzt_sich_aus_modul_und_id_zusammen():
    d = next(d for d in API_SENSOR_CATALOG if d.data_id == "P" and d.module_id == MODULE_AC)
    assert d.key == "devices:local:ac/P"


# ── Verhalten am echten Gerät ────────────────────────────────────────────────

def test_katalog_deckt_das_echte_geraet_weitgehend_ab():
    passend = matching_definitions(REAL_PROCESS_DATA)
    verfuegbar = sum(len(v) for v in REAL_PROCESS_DATA.values())
    # Nicht jedes Prozessdatum braucht einen Sensor, aber der Grossteil
    assert len(passend) > verfuegbar * 0.85, (
        f"nur {len(passend)} von {verfuegbar} Prozessdaten abgedeckt"
    )


def test_pv3_und_batterie_entfallen_am_echten_geraet():
    """Das Geraet hat nur 2 Strings und keinen Speicher."""
    keys = {d.key for d in matching_definitions(REAL_PROCESS_DATA)}
    assert not any("pv3" in k for k in keys)
    assert not any("battery" in k for k in keys)


def test_die_im_screenshot_sichtbaren_sensoren_existieren():
    """Gegenprobe zu den Entities der offiziellen Kostal-Integration."""
    keys = {d.key for d in matching_definitions(REAL_PROCESS_DATA)}
    erwartet = [
        f"{MODULE_AC}/P",                                  # AC Power
        f"{MODULE_LOCAL}/Dc_P",                            # Solar Power
        f"{MODULE_LOCAL}/Grid_P",                          # Grid Power
        f"{MODULE_LOCAL}/Inverter:State",                  # Inverter State
        f"{MODULE_VIRT}/pv_P",                             # Sum power of all PV DC
        "devices:local:pv1/P", "devices:local:pv1/U", "devices:local:pv1/I",
        "devices:local:pv2/P", "devices:local:pv2/U", "devices:local:pv2/I",
        f"{MODULE_STAT}/Statistic:EnergyPv1:Day",
        f"{MODULE_STAT}/Statistic:EnergyPv1:Total",
        f"{MODULE_STAT}/Statistic:EnergyPv2:Year",
        f"{MODULE_STAT}/Statistic:Yield:Day",
        f"{MODULE_STAT}/Statistic:Yield:Total",
        f"{MODULE_VIRT}/Statistic:EnergyGrid:Total",       # Energy to Grid
    ]
    fehlend = [k for k in erwartet if k not in keys]
    assert not fehlend, f"fehlende Sensoren: {fehlend}"


def test_kernsatz_ist_aktiv_der_rest_deaktiviert():
    """Wie die offizielle Integration: wenige aktiv, Rest zuschaltbar."""
    passend = matching_definitions(REAL_PROCESS_DATA)
    aktiv = [d for d in passend if d.enabled_default]
    assert 10 <= len(aktiv) <= 40, (
        f"{len(aktiv)} aktive Sensoren - Kernsatz sollte ueberschaubar bleiben"
    )
    assert len(aktiv) < len(passend), "es muss auch deaktivierte geben"


def test_ueberlappende_werte_sind_als_belegt_markiert():
    """Kombinierte Sensoren duerfen nicht zusaetzlich als API-Sensor erscheinen."""
    assert f"{MODULE_AC}/P" in COVERED_API_KEYS
    assert f"{MODULE_LOCAL}/Dc_P" in COVERED_API_KEYS
    assert "devices:local:pv1/U" in COVERED_API_KEYS
    # Statistiken gibt es nur in der Web-API -> nicht belegt
    assert f"{MODULE_STAT}/Statistic:EnergyPv1:Day" not in COVERED_API_KEYS


def test_keine_doppelten_entities_zwischen_katalog_und_kombiniert():
    """Nach Abzug der kombinierten Sensoren bleibt jede Groesse einmalig."""
    passend = matching_definitions(REAL_PROCESS_DATA)
    rein_api = [d for d in passend if d.key not in COVERED_API_KEYS]
    keys = [d.key for d in rein_api]
    assert len(keys) == len(set(keys))
    # Die AC-Leistung darf nur noch als kombinierter Sensor existieren
    assert f"{MODULE_AC}/P" not in keys
