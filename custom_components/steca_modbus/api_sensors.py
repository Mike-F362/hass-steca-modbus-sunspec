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

from dataclasses import dataclass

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
    _p(MODULE_LOCAL, "Dc_P", "Solar power (DC total)", enabled_default=True),
    _p(MODULE_LOCAL, "Grid_P", "Grid power (inverter)", enabled_default=True),
    _p(MODULE_LOCAL, "Home_P", "Home consumption", enabled_default=True),
    _p(MODULE_LOCAL, "HomePv_P", "Home consumption from PV"),
    _p(MODULE_LOCAL, "HomeGrid_P", "Home consumption from grid"),
    _p(MODULE_LOCAL, "HomeBat_P", "Home consumption from battery"),
    _p(MODULE_LOCAL, "HomeOwn_P", "Home consumption from own generation"),
    _p(MODULE_LOCAL, "PV2Bat_P", "PV to battery"),
    _p(MODULE_LOCAL, "Bat2Grid_P", "Battery to grid"),
    _p(MODULE_LOCAL, "Grid2Bat_P", "Grid to battery"),
    _p(
        MODULE_LOCAL,
        "Grid_Q",
        "Grid reactive power",
        ("var", "reactive_power", "measurement"),
    ),
    _p(
        MODULE_LOCAL,
        "Grid_S",
        "Grid apparent power",
        ("VA", "apparent_power", "measurement"),
    ),
    _p(MODULE_LOCAL, "Grid_L1_P", "Grid power L1"),
    _p(MODULE_LOCAL, "Grid_L2_P", "Grid power L2"),
    _p(MODULE_LOCAL, "Grid_L3_P", "Grid power L3"),
    _p(MODULE_LOCAL, "Grid_L1_I", "Grid current L1", _A),
    _p(MODULE_LOCAL, "Grid_L2_I", "Grid current L2", _A),
    _p(MODULE_LOCAL, "Grid_L3_I", "Grid current L3", _A),
    # Einspeisebegrenzung – fuer die Regelung relevant
    _p(MODULE_LOCAL, "LimitEvuAbs", "Active feed-in limit (W)", enabled_default=True),
    ApiSensorDef(
        MODULE_LOCAL,
        "LimitEvuRel",
        "Active feed-in limit (%)",
        unit="%",
        state_class="measurement",
        enabled_default=True,
    ),
    ApiSensorDef(
        MODULE_LOCAL,
        "Inverter:State",
        "Inverter state",
        icon="mdi:state-machine",
        diagnostic=True,
        enabled_default=True,
    ),
    ApiSensorDef(
        MODULE_LOCAL,
        "EM_State",
        "Energy manager state",
        icon="mdi:state-machine",
        diagnostic=True,
    ),
    ApiSensorDef(
        MODULE_LOCAL,
        "Iso_R",
        "Insulation resistance",
        unit="Ω",
        state_class="measurement",
        diagnostic=True,
    ),
    ApiSensorDef(
        MODULE_LOCAL,
        "WorkTime",
        "Operating time",
        unit="s",
        state_class="total_increasing",
        diagnostic=True,
    ),
    ApiSensorDef(MODULE_LOCAL, "DigitalIn", "Digital input", diagnostic=True),
)

# ── devices:local:ac – AC-Seite ──────────────────────────────────────────────
_AC: tuple[ApiSensorDef, ...] = (
    _p(MODULE_AC, "P", "AC power", enabled_default=True),
    _p(MODULE_AC, "InvOut_P", "Inverter output power"),
    _p(MODULE_AC, "InvIn_P", "Inverter input power"),
    _p(MODULE_AC, "Q", "AC reactive power", ("var", "reactive_power", "measurement")),
    _p(MODULE_AC, "S", "AC apparent power", ("VA", "apparent_power", "measurement")),
    _p(MODULE_AC, "Frequency", "Grid frequency", _HZ, enabled_default=True),
    ApiSensorDef(
        MODULE_AC,
        "CosPhi",
        "Power factor (cos phi)",
        state_class="measurement",
        device_class="power_factor",
    ),
    _p(MODULE_AC, "L1_P", "AC power L1"),
    _p(MODULE_AC, "L2_P", "AC power L2"),
    _p(MODULE_AC, "L3_P", "AC power L3"),
    _p(MODULE_AC, "L1_U", "AC voltage L1", _V),
    _p(MODULE_AC, "L2_U", "AC voltage L2", _V),
    _p(MODULE_AC, "L3_U", "AC voltage L3", _V),
    _p(MODULE_AC, "L1_I", "AC current L1", _A),
    _p(MODULE_AC, "L2_I", "AC current L2", _A),
    _p(MODULE_AC, "L3_I", "AC current L3", _A),
    _p(MODULE_AC, "ResidualCDc_I", "DC residual current", _A, diagnostic=True),
)


# ── devices:local:pvX – DC-Strings ───────────────────────────────────────────
def _pv_block(module_id: str, number: int, enabled: bool) -> tuple[ApiSensorDef, ...]:
    return (
        _p(module_id, "P", f"DC{number} power", enabled_default=enabled),
        _p(module_id, "U", f"DC{number} voltage", _V, enabled_default=enabled),
        _p(module_id, "I", f"DC{number} current", _A, enabled_default=enabled),
    )


_PV = (
    _pv_block(MODULE_PV1, 1, True)
    + _pv_block(MODULE_PV2, 2, True)
    + _pv_block(MODULE_PV3, 3, False)
)

# ── devices:local:battery – nur falls Speicher vorhanden ─────────────────────
_BATTERY: tuple[ApiSensorDef, ...] = (
    _p(MODULE_BATTERY, "P", "Battery power"),
    _p(MODULE_BATTERY, "I", "Battery current", _A),
    _p(MODULE_BATTERY, "U", "Battery voltage", _V),
    ApiSensorDef(
        MODULE_BATTERY,
        "SoC",
        "Battery state of charge",
        unit="%",
        device_class="battery",
        state_class="measurement",
    ),
    ApiSensorDef(
        MODULE_BATTERY,
        "Cycles",
        "Battery cycles",
        state_class="total_increasing",
        icon="mdi:recycle",
        diagnostic=True,
    ),
)

# ── scb:event – Fehler/Warnungen ─────────────────────────────────────────────
_EVENT: tuple[ApiSensorDef, ...] = (
    ApiSensorDef(
        MODULE_EVENT,
        "ErrMc",
        "Error code (ErrMc)",
        icon="mdi:alert-circle-outline",
        diagnostic=True,
        enabled_default=True,
    ),
    ApiSensorDef(
        MODULE_EVENT,
        "ErrSFH",
        "Error code (ErrSFH)",
        icon="mdi:alert-circle-outline",
        diagnostic=True,
    ),
    ApiSensorDef(
        MODULE_EVENT,
        "Event:ActiveErrorCnt",
        "Active errors",
        icon="mdi:alert",
        diagnostic=True,
        enabled_default=True,
        precision=0,
    ),
    ApiSensorDef(
        MODULE_EVENT,
        "Event:ActiveWarningCnt",
        "Active warnings",
        icon="mdi:alert-outline",
        diagnostic=True,
        precision=0,
    ),
)

# ── scb:update / scb:export – Diagnose ───────────────────────────────────────
_SYSTEM: tuple[ApiSensorDef, ...] = (
    ApiSensorDef(MODULE_UPDATE, "Update:Status", "Update status", diagnostic=True),
    ApiSensorDef(MODULE_UPDATE, "Update:Version", "Update version", diagnostic=True),
    ApiSensorDef(
        MODULE_UPDATE, "Update:Progress", "Update progress", unit="%", diagnostic=True
    ),
    ApiSensorDef(
        MODULE_UPDATE, "Update:StatusTime", "Update timestamp", diagnostic=True
    ),
    ApiSensorDef(
        MODULE_EXPORT,
        "PortalConActive",
        "Portal connection active",
        icon="mdi:cloud-check-outline",
        diagnostic=True,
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
        _energy(module_id, f"{basis}:Day", f"{label} day", enabled_default=day_enabled),
        _energy(module_id, f"{basis}:Month", f"{label} month"),
        _energy(module_id, f"{basis}:Year", f"{label} year"),
        _energy(
            module_id, f"{basis}:Total", f"{label} total", enabled_default=total_enabled
        ),
    )


_STATISTIK: tuple[ApiSensorDef, ...] = (
    # Ertrag – der wichtigste Block, Tag + Gesamt aktiv
    *_stat_block("Statistic:Yield", "Yield", total_enabled=True, day_enabled=True),
    *_stat_block("Statistic:EnergyPv1", "Yield PV1", total_enabled=True),
    *_stat_block("Statistic:EnergyPv2", "Yield PV2", total_enabled=True),
    *_stat_block("Statistic:EnergyPv3", "Yield PV3"),
    # Hausverbrauch
    *_stat_block("Statistic:EnergyHome", "Home consumption", total_enabled=True),
    *_stat_block(
        "Statistic:EnergyHomePv", "Home consumption from PV", total_enabled=True
    ),
    *_stat_block(
        "Statistic:EnergyHomeGrid", "Home consumption from grid", total_enabled=True
    ),
    *_stat_block("Statistic:EnergyHomeBat", "Home consumption from battery"),
    # Batterie
    *_stat_block("Statistic:EnergyChargePv", "Battery charge from PV"),
    *_stat_block("Statistic:EnergyChargeGrid", "Battery charge from grid"),
    *_stat_block("Statistic:EnergyChargeInvIn", "Battery charge from inverter input"),
    *_stat_block("Statistic:EnergyDischarge", "Battery discharge"),
    *_stat_block("Statistic:EnergyDischargeGrid", "Battery discharge to grid"),
    # Quoten
    *[
        _percent(MODULE_STAT, f"Statistic:Autarky:{z}", f"Autarky {label}")
        for z, label in (
            ("Day", "day"),
            ("Month", "month"),
            ("Year", "year"),
            ("Total", "total"),
        )
    ],
    *[
        _percent(
            MODULE_STAT,
            f"Statistic:OwnConsumptionRate:{z}",
            f"Own consumption rate {label}",
        )
        for z, label in (
            ("Day", "day"),
            ("Month", "month"),
            ("Year", "year"),
            ("Total", "total"),
        )
    ],
    # CO2-Einsparung: Die Einheit ist geraeteseitig nicht eindeutig
    # dokumentiert (Portal zeigt kg, die Rohwerte legen g nahe). Deshalb
    # bewusst OHNE Einheitenangabe – lieber keine Einheit als eine falsche.
    *[
        ApiSensorDef(
            MODULE_STAT,
            f"Statistic:CO2Saving:{z}",
            f"CO2 saving {label}",
            state_class="total_increasing",
            icon="mdi:molecule-co2",
        )
        for z, label in (
            ("Day", "day"),
            ("Month", "month"),
            ("Year", "year"),
            ("Total", "total"),
        )
    ],
    _energy(MODULE_STAT, "Statistic:EnergyHomeOwn:Total", "Own consumption total"),
)

# ── _virt_ – von pykoplenti berechnete Werte ─────────────────────────────────
# Der Wechselrichter meldet die ins Netz eingespeiste Energie nicht direkt;
# pykoplenti stellt sie als virtuelles Prozessdatum bereit.
_VIRTUELL: tuple[ApiSensorDef, ...] = (
    _p(MODULE_VIRT, "pv_P", "Sum of all PV DC inputs", enabled_default=True),
    *_stat_block(
        "Statistic:EnergyGrid",
        "Energy to grid",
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
