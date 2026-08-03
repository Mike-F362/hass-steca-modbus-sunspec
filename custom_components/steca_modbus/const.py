"""Konstanten für die Steca/Kostal-Integration.

Architektur:
- Lesen:    pykoplenti Web-API  → InvOut_P, LimitEvuAbs, LimitEvuRel, Grid_P
- Schreiben: Modbus TCP         → Register 40217 (WMaxLimPct) + 40221 (Ena)
- Setpoint: nur im HA-State     → Register 40217 liefert immer 0 zurück

Empirisch bestätigte Modbus-Adressen (Wireshark-Trace, Solarwatt EM):
    40217  WMaxLimPct   – Prozentwert 0–100 (SF=0), schreiben, nicht lesbar
    40221  WMaxLimPct_Ena – 1=aktiv, 0=inaktiv

Disable-Sequenz: 40217=100, dann 40221=0
Enable-Sequenz:  40217=<wert>, dann 40221=1
"""
from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "steca_modbus"
PLATFORMS = [Platform.SENSOR, Platform.NUMBER, Platform.SWITCH]

# --- Verbindung Modbus ------------------------------------------------
CONF_UNIT_ID = "unit_id"
# Abfrageintervall Modbus/SunSpec. Der Name bleibt "scan_interval", damit
# bestehende Konfigurationseinträge unverändert weiterfunktionieren.
CONF_SCAN_INTERVAL = "scan_interval"
# Eigenes, längeres Intervall für die Web-API: die REST-Schnittstelle ist
# deutlich teurer als ein Modbus-Registerblock und liefert überwiegend
# Statistikwerte, die sich langsam ändern.
CONF_API_SCAN_INTERVAL = "api_scan_interval"

DEFAULT_PORT = 1502
DEFAULT_UNIT_ID = 71
DEFAULT_SCAN_INTERVAL = 10       # Modbus/SunSpec
DEFAULT_API_SCAN_INTERVAL = 30   # Web-API (pykoplenti)
DEFAULT_NAME = "Steca Wechselrichter"

# --- Verbindung Web-API -----------------------------------------------
CONF_PASSWORD = "password"
# Optional: Prozessdaten-ID für die AC-Wirkleistung manuell festlegen,
# falls die Auto-Erkennung auf dem Gerät nicht greift (leer = automatisch).
CONF_AC_POWER_ID = "ac_power_id"

# Hinweis: Die Modbus-Schreibregister (40217 / 40221) sind in
# modbus_writer.py definiert – dort sind sie der einzige Verwender.

# --- Regelungs-Konfiguration -----------------------------------------
CONF_GRID_SENSOR = "grid_sensor_entity_id"
CONF_INVERT_GRID_SIGN = "invert_grid_sign"
CONF_PEAK_POWER_WP = "peak_power_wp"
CONF_FEEDIN_LIMIT_PERCENT = "feedin_limit_percent"
CONF_DEADBAND_W = "deadband_w"
CONF_GAIN = "gain"
CONF_MIN_SETPOINT_PERCENT = "min_setpoint_percent"
CONF_CONTROL_INTERVAL = "control_interval"

DEFAULT_INVERT_GRID_SIGN = True   # batteryflex liefert negativ = Einspeisung
DEFAULT_FEEDIN_LIMIT_PERCENT = 70
DEFAULT_DEADBAND_W = 50
DEFAULT_GAIN = 1.0
DEFAULT_MIN_SETPOINT_PERCENT = 0
DEFAULT_CONTROL_INTERVAL = 10
