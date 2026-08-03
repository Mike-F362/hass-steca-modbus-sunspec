"""Werte, die sowohl über SunSpec/Modbus als auch über die Web-API kommen.

Für diese Größen gibt es bewusst nur EINE Entity statt zweier konkurrierender.
Vorrang hat Modbus/SunSpec (schnelleres Intervall, direkt vom Wechselrichter);
die Web-API dient als Rückfallebene, falls das SunSpec-Modell auf dem Gerät
fehlt oder ein Register keinen Wert liefert.

Beide Quellen werden auf dieselbe Einheit normiert (`sunspec_factor` /
`api_factor`), damit ein Quellenwechsel keinen Sprung im Verlauf erzeugt.

Nicht überlappende Werte bleiben eigenständige Sensoren:
- nur Web-API: alle Statistiken (Tag/Monat/Jahr), Autarkie, Eigenverbrauch,
  Hausverbrauch, Netzbezug/-einspeisung, Update-/Portalstatus
- nur SunSpec: Innen-/Kühlkörpertemperatur, Ereignis-Bitfelder,
  Typenschilddaten (Modell 120), Common-Block (Modell 1)
"""
from __future__ import annotations

from dataclasses import dataclass

from .api_sensors import (
    MODULE_AC,
    MODULE_LOCAL,
    MODULE_PV1,
    MODULE_PV2,
    MODULE_STAT,
)


@dataclass(frozen=True)
class CombinedSensorDef:
    """Ein Messwert mit zwei möglichen Quellen."""

    key: str
    name: str
    unit: str | None = None
    device_class: str | None = None
    state_class: str | None = "measurement"
    icon: str | None = None
    enabled_default: bool = True
    diagnostic: bool = False
    precision: int = 1

    # Quelle 1 (Vorrang): SunSpec-Modell + Feld
    sunspec_model: int | None = None
    sunspec_field: str | None = None
    # Bei Modell 160: Index des MPP-Trackers im Wiederholblock
    sunspec_module_index: int | None = None
    sunspec_factor: float = 1.0

    # Quelle 2 (Fallback): modul-qualifizierter Web-API-Schlüssel
    api_key: str | None = None
    api_factor: float = 1.0


_W = ("W", "power")
_V = ("V", "voltage")
_A = ("A", "current")

_WH_TO_KWH = 0.001


def _q(module_id: str, data_id: str) -> str:
    return f"{module_id}/{data_id}"


def _ac(
    key: str,
    name: str,
    sunspec_field: str,
    api_data_id: str,
    spec=_W,
    *,
    enabled_default: bool = True,
    api_module: str = MODULE_AC,
) -> CombinedSensorDef:
    unit, device_class = spec
    return CombinedSensorDef(
        key=key,
        name=name,
        unit=unit,
        device_class=device_class,
        enabled_default=enabled_default,
        sunspec_model=103,
        sunspec_field=sunspec_field,
        api_key=_q(api_module, api_data_id),
    )


COMBINED_SENSORS: tuple[CombinedSensorDef, ...] = (
    # ── Leistung ─────────────────────────────────────────────────────────
    _ac("ac_power", "WR Ausgangsleistung AC", "W", "P"),
    _ac("ac_va", "AC-Scheinleistung", "VA", "S", ("VA", "apparent_power"),
        enabled_default=False),
    _ac("ac_var", "AC-Blindleistung", "VAr", "Q", ("var", "reactive_power"),
        enabled_default=False),
    CombinedSensorDef(
        key="dc_power",
        name="DC-Eingangsleistung",
        unit="W",
        device_class="power",
        sunspec_model=103,
        sunspec_field="DCW",
        api_key=_q(MODULE_LOCAL, "Dc_P"),
    ),
    # ── Netzgrößen ───────────────────────────────────────────────────────
    _ac("frequency", "Netzfrequenz", "Hz", "Frequency", ("Hz", "frequency")),
    CombinedSensorDef(
        key="power_factor",
        name="Leistungsfaktor (cos phi)",
        device_class="power_factor",
        enabled_default=False,
        sunspec_model=103,
        sunspec_field="PF",
        api_key=_q(MODULE_AC, "CosPhi"),
        precision=3,
    ),
    # ── Spannungen / Ströme je Phase ─────────────────────────────────────
    _ac("voltage_l1", "AC-Spannung L1", "PhVphA", "L1_U", _V, enabled_default=False),
    _ac("voltage_l2", "AC-Spannung L2", "PhVphB", "L2_U", _V, enabled_default=False),
    _ac("voltage_l3", "AC-Spannung L3", "PhVphC", "L3_U", _V, enabled_default=False),
    _ac("current_l1", "AC-Strom L1", "AphA", "L1_I", _A, enabled_default=False),
    _ac("current_l2", "AC-Strom L2", "AphB", "L2_I", _A, enabled_default=False),
    _ac("current_l3", "AC-Strom L3", "AphC", "L3_I", _A, enabled_default=False),
    # ── Gesamtertrag: beide Quellen liefern Wh, angezeigt wird kWh ───────
    CombinedSensorDef(
        key="yield_total",
        name="Gesamtertrag",
        unit="kWh",
        device_class="energy",
        state_class="total_increasing",
        precision=2,
        sunspec_model=103,
        sunspec_field="WH",
        sunspec_factor=_WH_TO_KWH,
        api_key=_q(MODULE_STAT, "Statistic:Yield:Total"),
        api_factor=_WH_TO_KWH,
    ),
)


def _dc_string(nummer: int, tracker_index: int, api_module: str):
    """DC-String: SunSpec-Modell 160 (Tracker) vs. Web-API devices:local:pvN."""
    return (
        CombinedSensorDef(
            key=f"dc{nummer}_power",
            name=f"DC{nummer} Leistung",
            unit="W",
            device_class="power",
            sunspec_model=160,
            sunspec_field="DCW",
            sunspec_module_index=tracker_index,
            api_key=_q(api_module, "P"),
        ),
        CombinedSensorDef(
            key=f"dc{nummer}_voltage",
            name=f"DC{nummer} Spannung",
            unit="V",
            device_class="voltage",
            sunspec_model=160,
            sunspec_field="DCV",
            sunspec_module_index=tracker_index,
            api_key=_q(api_module, "U"),
        ),
        CombinedSensorDef(
            key=f"dc{nummer}_current",
            name=f"DC{nummer} Strom",
            unit="A",
            device_class="current",
            sunspec_model=160,
            sunspec_field="DCA",
            sunspec_module_index=tracker_index,
            api_key=_q(api_module, "I"),
        ),
    )


COMBINED_SENSORS = COMBINED_SENSORS + _dc_string(1, 0, MODULE_PV1) + _dc_string(
    2, 1, MODULE_PV2
)

# Web-API-Schlüssel, die von einem kombinierten Sensor bereits abgedeckt sind
# und deshalb keinen zusätzlichen eigenen Sensor bekommen.
COVERED_API_KEYS: frozenset[str] = frozenset(
    d.api_key for d in COMBINED_SENSORS if d.api_key
)

# SunSpec-Felder, die von einem kombinierten Sensor abgedeckt sind:
# {model_id: {feldname}} bzw. für Modell 160 der Wiederholblock.
COVERED_SUNSPEC_FIELDS: dict[int, frozenset[str]] = {}
for _d in COMBINED_SENSORS:
    if _d.sunspec_model is not None and _d.sunspec_field:
        COVERED_SUNSPEC_FIELDS.setdefault(_d.sunspec_model, set()).add(_d.sunspec_field)
COVERED_SUNSPEC_FIELDS = {k: frozenset(v) for k, v in COVERED_SUNSPEC_FIELDS.items()}
