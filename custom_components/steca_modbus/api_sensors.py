"""Katalog aller Web-API-Prozessdaten (pykoplenti).

Grundlage ist die tatsächliche Modulstruktur des Geräts aus den
Diagnosedaten der offiziellen "Kostal Plenticore"-Integration
(`data.client.available_process_data`). Die Benennung orientiert sich an
der offiziellen Integration, ist aber eingedeutscht.

Verhalten wie bei der offiziellen Integration: Es werden Definitionen für
*alle* Prozessdaten vorgehalten, aber nur ein Kernsatz ist nach der
Einrichtung aktiv (`enabled_default=True`). Der Rest erscheint in Home
Assistant als "deaktivierte Entitäten" und lässt sich per Klick
einschalten. Das hält Entitätenliste und Recorder-Last klein, ohne Werte
zu verstecken.

Angelegt werden ausschließlich Sensoren, die das Gerät laut Discovery
wirklich meldet – fehlt ein Prozessdatum, entsteht dafür auch keine Entity
(kein "unavailable"-Rauschen).
"""
from __future__ import annotations

from dataclasses import dataclass, field

MODULE_LOCAL = "devices:local"
MODULE_AC = "devices:local:ac"
MODULE_PV1 = "devices:local:pv1"
MODULE_PV2 = "devices:local:pv2"
MODULE_PV3 = "devices:local:pv3"
MODULE_BATTERY = "devices:local:battery"
MODULE_EVENT = "scb:event"
MODULE_STAT = "scb:statistic:EnergyFlow"
MODULE_UPDATE = "scb:update"
MODULE_EXPORT = "scb:export"
MODULE_VIRT = "_virt_"


@dataclass(frozen=True)
class ApiSensorDef:
    """Definition eines Web-API-Sensors."""

    module_id: str
    data_id: str
    name: str
    unit: str | None = None
    device_class: str | None = None
    state_class: str | None = None
    icon: str | None = None
    diagnostic: bool = False
    enabled_default: bool = False
    # Faktor auf den Rohwert (die Statistik-Endpunkte liefern Wh, wir
    # zeigen kWh – wie die offizielle Integration).
    factor: float | None = None
    # Nachkommastellen fuer die Anzeige
    precision: int = 1

    @property
    def key(self) -> str:
        """Eindeutiger, stabiler Schluessel (auch fuer die unique_id)."""
        return f"{self.module_id}/{self.data_id}"


_W = ("W", "power", "measurement")
_V = ("V", "voltage", "measurement")
_A = ("A", "current", "measurement")
_HZ = ("Hz", "frequency", "measurement")
_PCT = ("%", None, "measurement")
_KWH = ("kWh", "energy", "total_increasing")

# Statistik-Endpunkte liefern Wh -> kWh
_WH_TO_KWH = 0.001


def _p(module_id, data_id, name, spec=_W, **kw):
    unit, device_class, state_class = spec
    return ApiSensorDef(
        module_id=module_id,
        data_id=data_id,
        name=name,
        unit=unit,
        device_class=device_class,
        state_class=state_class,
        **kw,
    )


def _energy(module_id, data_id, name, **kw):
    return ApiSensorDef(
        module_id=module_id,
        data_id=data_id,
        name=name,
        unit="kWh",
        device_class="energy",
        state_class="total_increasing",
        factor=_WH_TO_KWH,
        precision=2,
        **kw,
    )


def _percent(module_id, data_id, name, **kw):
    return ApiSensorDef(
        module_id=module_id,
        data_id=data_id,
        name=name,
        unit="%",
        state_class="measurement",
        icon="mdi:chart-donut",
        **kw,
    )


# ── devices:local – Leistungsfluesse ─────────────────────────────────────────
_LOCAL: tuple[ApiSensorDef, ...] = (
    _p(MODULE_LOCAL, "Dc_P", "Solarleistung (DC gesamt)", enabled_default=True),
    _p(MODULE_LOCAL, "Grid_P", "Netzleistung (WR-intern)", enabled_default=True),
    _p(MODULE_LOCAL, "Home_P", "Hausverbrauch", enabled_default=True),
    _p(MODULE_LOCAL, "HomePv_P", "Hausverbrauch aus PV"),
    _p(MODULE_LOCAL, "HomeGrid_P", "Hausverbrauch aus Netz"),
    _p(MODULE_LOCAL, "HomeBat_P", "Hausverbrauch aus Batterie"),
    _p(MODULE_LOCAL, "HomeOwn_P", "Hausverbrauch aus Eigenerzeugung"),
    _p(MODULE_LOCAL, "PV2Bat_P", "PV in Batterie"),
    _p(MODULE_LOCAL, "Bat2Grid_P", "Batterie ins Netz"),
    _p(MODULE_LOCAL, "Grid2Bat_P", "Netz in Batterie"),
    _p(MODULE_LOCAL, "Grid_Q", "Netz-Blindleistung", ("var", "reactive_power", "measurement")),
    _p(MODULE_LOCAL, "Grid_S", "Netz-Scheinleistung", ("VA", "apparent_power", "measurement")),
    _p(MODULE_LOCAL, "Grid_L1_P", "Netzleistung L1"),
    _p(MODULE_LOCAL, "Grid_L2_P", "Netzleistung L2"),
    _p(MODULE_LOCAL, "Grid_L3_P", "Netzleistung L3"),
    _p(MODULE_LOCAL, "Grid_L1_I", "Netzstrom L1", _A),
    _p(MODULE_LOCAL, "Grid_L2_I", "Netzstrom L2", _A),
    _p(MODULE_LOCAL, "Grid_L3_I", "Netzstrom L3", _A),
    # Einspeisebegrenzung – fuer die Regelung relevant
    _p(MODULE_LOCAL, "LimitEvuAbs", "Aktive Einspeisegrenze (W)", enabled_default=True),
    ApiSensorDef(
        MODULE_LOCAL, "LimitEvuRel", "Aktive Einspeisegrenze (%)",
        unit="%", state_class="measurement", enabled_default=True,
    ),
    ApiSensorDef(
        MODULE_LOCAL, "Inverter:State", "Wechselrichter-Status",
        icon="mdi:state-machine", diagnostic=True, enabled_default=True,
    ),
    ApiSensorDef(
        MODULE_LOCAL, "EM_State", "Energiemanager-Status",
        icon="mdi:state-machine", diagnostic=True,
    ),
    ApiSensorDef(
        MODULE_LOCAL, "Iso_R", "Isolationswiderstand",
        unit="Ω", state_class="measurement", diagnostic=True,
    ),
    ApiSensorDef(
        MODULE_LOCAL, "WorkTime", "Betriebsstunden",
        unit="s", state_class="total_increasing", diagnostic=True,
    ),
    ApiSensorDef(MODULE_LOCAL, "DigitalIn", "Digitaleingang", diagnostic=True),
)

# ── devices:local:ac – AC-Seite ──────────────────────────────────────────────
_AC: tuple[ApiSensorDef, ...] = (
    _p(MODULE_AC, "P", "AC-Leistung", enabled_default=True),
    _p(MODULE_AC, "InvOut_P", "WR-Ausgangsleistung"),
    _p(MODULE_AC, "InvIn_P", "WR-Eingangsleistung"),
    _p(MODULE_AC, "Q", "AC-Blindleistung", ("var", "reactive_power", "measurement")),
    _p(MODULE_AC, "S", "AC-Scheinleistung", ("VA", "apparent_power", "measurement")),
    _p(MODULE_AC, "Frequency", "Netzfrequenz", _HZ, enabled_default=True),
    ApiSensorDef(
        MODULE_AC, "CosPhi", "Leistungsfaktor (cos phi)",
        state_class="measurement", device_class="power_factor",
    ),
    _p(MODULE_AC, "L1_P", "AC-Leistung L1"),
    _p(MODULE_AC, "L2_P", "AC-Leistung L2"),
    _p(MODULE_AC, "L3_P", "AC-Leistung L3"),
    _p(MODULE_AC, "L1_U", "AC-Spannung L1", _V),
    _p(MODULE_AC, "L2_U", "AC-Spannung L2", _V),
    _p(MODULE_AC, "L3_U", "AC-Spannung L3", _V),
    _p(MODULE_AC, "L1_I", "AC-Strom L1", _A),
    _p(MODULE_AC, "L2_I", "AC-Strom L2", _A),
    _p(MODULE_AC, "L3_I", "AC-Strom L3", _A),
    _p(MODULE_AC, "ResidualCDc_I", "DC-Fehlerstrom", _A, diagnostic=True),
)

# ── devices:local:pvX – DC-Strings ───────────────────────────────────────────
def _pv_block(module_id: str, nummer: int, enabled: bool) -> tuple[ApiSensorDef, ...]:
    return (
        _p(module_id, "P", f"DC{nummer} Leistung", enabled_default=enabled),
        _p(module_id, "U", f"DC{nummer} Spannung", _V, enabled_default=enabled),
        _p(module_id, "I", f"DC{nummer} Strom", _A, enabled_default=enabled),
    )


_PV = _pv_block(MODULE_PV1, 1, True) + _pv_block(MODULE_PV2, 2, True) + _pv_block(
    MODULE_PV3, 3, False
)

# ── devices:local:battery – nur falls Speicher vorhanden ─────────────────────
_BATTERY: tuple[ApiSensorDef, ...] = (
    _p(MODULE_BATTERY, "P", "Batterieleistung"),
    _p(MODULE_BATTERY, "I", "Batteriestrom", _A),
    _p(MODULE_BATTERY, "U", "Batteriespannung", _V),
    ApiSensorDef(
        MODULE_BATTERY, "SoC", "Batterie-Ladezustand",
        unit="%", device_class="battery", state_class="measurement",
    ),
    ApiSensorDef(
        MODULE_BATTERY, "Cycles", "Batterie-Ladezyklen",
        state_class="total_increasing", icon="mdi:recycle", diagnostic=True,
    ),
)

# ── scb:event – Fehler/Warnungen ─────────────────────────────────────────────
_EVENT: tuple[ApiSensorDef, ...] = (
    ApiSensorDef(
        MODULE_EVENT, "ErrMc", "Fehlercode (ErrMc)",
        icon="mdi:alert-circle-outline", diagnostic=True, enabled_default=True,
    ),
    ApiSensorDef(
        MODULE_EVENT, "ErrSFH", "Fehlercode (ErrSFH)",
        icon="mdi:alert-circle-outline", diagnostic=True,
    ),
    ApiSensorDef(
        MODULE_EVENT, "Event:ActiveErrorCnt", "Aktive Fehler",
        icon="mdi:alert", diagnostic=True, enabled_default=True, precision=0,
    ),
    ApiSensorDef(
        MODULE_EVENT, "Event:ActiveWarningCnt", "Aktive Warnungen",
        icon="mdi:alert-outline", diagnostic=True, precision=0,
    ),
)

# ── scb:update / scb:export – Diagnose ───────────────────────────────────────
_SYSTEM: tuple[ApiSensorDef, ...] = (
    ApiSensorDef(MODULE_UPDATE, "Update:Status", "Update-Status", diagnostic=True),
    ApiSensorDef(MODULE_UPDATE, "Update:Version", "Update-Version", diagnostic=True),
    ApiSensorDef(MODULE_UPDATE, "Update:Progress", "Update-Fortschritt", unit="%", diagnostic=True),
    ApiSensorDef(MODULE_UPDATE, "Update:StatusTime", "Update-Zeitstempel", diagnostic=True),
    ApiSensorDef(
        MODULE_EXPORT, "PortalConActive", "Portal-Verbindung aktiv",
        icon="mdi:cloud-check-outline", diagnostic=True,
    ),
)


# ── Statistiken (Wh -> kWh) ──────────────────────────────────────────────────
def _stat_block(
    basis: str,
    label: str,
    *,
    module_id: str = MODULE_STAT,
    total_enabled: bool = False,
    day_enabled: bool = False,
):
    """Erzeugt Day/Month/Year/Total für einen Statistik-Endpunkt."""
    return (
        _energy(module_id, f"{basis}:Day", f"{label} Tag", enabled_default=day_enabled),
        _energy(module_id, f"{basis}:Month", f"{label} Monat"),
        _energy(module_id, f"{basis}:Year", f"{label} Jahr"),
        _energy(module_id, f"{basis}:Total", f"{label} Gesamt", enabled_default=total_enabled),
    )


_STATISTIK: tuple[ApiSensorDef, ...] = (
    # Ertrag – der wichtigste Block, Tag + Gesamt aktiv
    *_stat_block("Statistic:Yield", "Ertrag", total_enabled=True, day_enabled=True),
    *_stat_block("Statistic:EnergyPv1", "Ertrag PV1", total_enabled=True),
    *_stat_block("Statistic:EnergyPv2", "Ertrag PV2", total_enabled=True),
    *_stat_block("Statistic:EnergyPv3", "Ertrag PV3"),
    # Hausverbrauch
    *_stat_block("Statistic:EnergyHome", "Hausverbrauch", total_enabled=True),
    *_stat_block("Statistic:EnergyHomePv", "Hausverbrauch aus PV", total_enabled=True),
    *_stat_block("Statistic:EnergyHomeGrid", "Hausverbrauch aus Netz", total_enabled=True),
    *_stat_block("Statistic:EnergyHomeBat", "Hausverbrauch aus Batterie"),
    # Batterie
    *_stat_block("Statistic:EnergyChargePv", "Batterieladung aus PV"),
    *_stat_block("Statistic:EnergyChargeGrid", "Batterieladung aus Netz"),
    *_stat_block("Statistic:EnergyChargeInvIn", "Batterieladung aus WR-Eingang"),
    *_stat_block("Statistic:EnergyDischarge", "Batterieentladung"),
    *_stat_block("Statistic:EnergyDischargeGrid", "Batterieentladung ins Netz"),
    # Quoten
    *[
        _percent(MODULE_STAT, f"Statistic:Autarky:{z}", f"Autarkie {label}")
        for z, label in (("Day", "Tag"), ("Month", "Monat"), ("Year", "Jahr"), ("Total", "Gesamt"))
    ],
    *[
        _percent(
            MODULE_STAT,
            f"Statistic:OwnConsumptionRate:{z}",
            f"Eigenverbrauchsquote {label}",
        )
        for z, label in (("Day", "Tag"), ("Month", "Monat"), ("Year", "Jahr"), ("Total", "Gesamt"))
    ],
    # CO2-Einsparung: Die Einheit ist geraeteseitig nicht eindeutig
    # dokumentiert (Portal zeigt kg, die Rohwerte legen g nahe). Deshalb
    # bewusst OHNE Einheitenangabe – lieber keine Einheit als eine falsche.
    *[
        ApiSensorDef(
            MODULE_STAT, f"Statistic:CO2Saving:{z}", f"CO2-Einsparung {label}",
            state_class="total_increasing", icon="mdi:molecule-co2",
        )
        for z, label in (("Day", "Tag"), ("Month", "Monat"), ("Year", "Jahr"), ("Total", "Gesamt"))
    ],
    _energy(MODULE_STAT, "Statistic:EnergyHomeOwn:Total", "Eigenverbrauch Gesamt"),
)

# ── _virt_ – von pykoplenti berechnete Werte ─────────────────────────────────
# Der Wechselrichter meldet die ins Netz eingespeiste Energie nicht direkt;
# pykoplenti stellt sie als virtuelles Prozessdatum bereit.
_VIRTUELL: tuple[ApiSensorDef, ...] = (
    _p(MODULE_VIRT, "pv_P", "Summe aller PV-DC-Eingänge", enabled_default=True),
    *_stat_block(
        "Statistic:EnergyGrid",
        "Netzeinspeisung",
        module_id=MODULE_VIRT,
        total_enabled=True,
        day_enabled=True,
    ),
)


API_SENSOR_CATALOG: tuple[ApiSensorDef, ...] = (
    _LOCAL + _AC + _PV + _BATTERY + _EVENT + _SYSTEM + _STATISTIK + _VIRTUELL
)


def catalog_by_module() -> dict[str, list[ApiSensorDef]]:
    """Gruppiert den Katalog nach Modul."""
    out: dict[str, list[ApiSensorDef]] = {}
    for definition in API_SENSOR_CATALOG:
        out.setdefault(definition.module_id, []).append(definition)
    return out


def matching_definitions(
    available_by_module: dict[str, list[str]],
) -> list[ApiSensorDef]:
    """Filtert den Katalog auf das, was das Gerät tatsächlich meldet."""
    return [
        d
        for d in API_SENSOR_CATALOG
        if d.data_id in available_by_module.get(d.module_id, [])
    ]
