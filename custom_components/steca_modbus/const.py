"""Constants for the Steca/Kostal integration.

Architektur:
- Lesen:    pykoplenti Web-API  → InvOut_P, LimitEvuAbs, LimitEvuRel, Grid_P
- Schreiben: Modbus TCP         → Register 40217 (WMaxLimPct) + 40221 (Ena)
- Setpoint: kept in Home Assistant only - register 40217 is write-only

Modbus addresses verified against the device (test_scripts/probe_write.py):
    40217  WMaxLimPct   – Prozentwert 0–100 (SF=0), schreiben, nicht lesbar
    40221  WMaxLimPct_Ena – 1=aktiv, 0=inaktiv

Disable-Sequenz: 40217=100, dann 40221=0
Enable-Sequenz:  40217=<wert>, dann 40221=1
"""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "steca_modbus"

# Platforms that always exist. Number/Switch are only added when Modbus is
# available, because without Modbus there is nothing to write to - see
# __init__.async_setup_entry / platforms_for().
BASE_PLATFORMS = [Platform.SENSOR, Platform.BUTTON]
WRITE_PLATFORMS = [Platform.NUMBER, Platform.SWITCH]
# Every platform this integration can possibly forward to. Used on unload so
# that a config entry set up with a different source combination still tears
# down cleanly.
PLATFORMS = BASE_PLATFORMS + WRITE_PLATFORMS

# --- Data sources (both independently optional) ------------------------
# Which of the two read paths this entry uses. Determined by the config flow
# probe and re-evaluated by the rediscover service.
CONF_USE_MODBUS = "use_modbus"
CONF_USE_WEB_API = "use_web_api"

# --- Service / action names -------------------------------------------
SERVICE_REDISCOVER = "rediscover"

# --- Verbindung Modbus ------------------------------------------------
CONF_UNIT_ID = "unit_id"
# Abfrageintervall Modbus/SunSpec. Der Name bleibt "scan_interval", damit
# existing config entries keep working unchanged.
CONF_SCAN_INTERVAL = "scan_interval"
# Separate, longer interval for the web API: a REST round trip per module is
# far more expensive than one Modbus register block, and most of what it
# returns are statistics that change slowly.
CONF_API_SCAN_INTERVAL = "api_scan_interval"

DEFAULT_PORT = 1502
DEFAULT_UNIT_ID = 71
DEFAULT_SCAN_INTERVAL = 10  # Modbus/SunSpec
DEFAULT_API_SCAN_INTERVAL = 30  # Web-API (pykoplenti)
DEFAULT_NAME = "Steca Wechselrichter"

# --- Verbindung Web-API -----------------------------------------------
CONF_PASSWORD = "password"
# Optional: pin the process-data id for AC active power by hand when
# auto-detection does not work on a device (empty = automatic).
CONF_AC_POWER_ID = "ac_power_id"

# Qualified process-data ids ("module/id") seen in any earlier discovery run.
# Stored on the config entry, not user-editable. The device does not always
# advertise every datum - scb:event/ErrMc only appears once an error has
# occurred - so discovery has to be cumulative, otherwise such an entity would
# be created once and pruned on the next reload.
CONF_KNOWN_IDS = "known_process_data_ids"

# Hinweis: Die Modbus-Schreibregister (40217 / 40221) sind in
# modbus_writer.py definiert – dort sind sie der einzige Verwender.

# --- Entity scope ------------------------------------------------------
# How many entities the integration creates and enables. The actual rules
# live in entity_scope.py (single decision table); these are only the names.
CONF_ENTITY_SCOPE = "entity_scope"

# How the inverter orders the two registers of a 32-bit value. "auto" reads
# it off the device; see modbus_reader.WORD_ORDERS.
CONF_WORD_ORDER = "word_order"
DEFAULT_WORD_ORDER = "auto"

SCOPE_MINIMAL = "minimal"
SCOPE_DEFAULT = "default"
SCOPE_ALL = "all"
SCOPE_VERBOSE = "verbose"

# Order matters: it is the order shown in the config/options flow dropdown.
ENTITY_SCOPES = (SCOPE_MINIMAL, SCOPE_DEFAULT, SCOPE_ALL, SCOPE_VERBOSE)

# "all" is the normal case the user asked for - everything the device really
# delivers is active. "verbose" is a diagnostic mode and never a default.
DEFAULT_ENTITY_SCOPE = SCOPE_ALL

# --- Regelungs-Konfiguration -----------------------------------------
CONF_GRID_SENSOR = "grid_sensor_entity_id"
CONF_INVERT_GRID_SIGN = "invert_grid_sign"
CONF_PEAK_POWER_WP = "peak_power_wp"
CONF_FEEDIN_LIMIT_PERCENT = "feedin_limit_percent"
CONF_DEADBAND_W = "deadband_w"
CONF_GAIN = "gain"
CONF_MIN_SETPOINT_PERCENT = "min_setpoint_percent"
CONF_CONTROL_INTERVAL = "control_interval"

DEFAULT_INVERT_GRID_SIGN = True  # batteryflex liefert negativ = Einspeisung
DEFAULT_FEEDIN_LIMIT_PERCENT = 70
DEFAULT_DEADBAND_W = 50
DEFAULT_GAIN = 1.0
DEFAULT_MIN_SETPOINT_PERCENT = 0
DEFAULT_CONTROL_INTERVAL = 10
