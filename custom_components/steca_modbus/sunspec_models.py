"""SunSpec-Modelldefinitionen (Register-Layouts) für die per Scan gefundenen
Modelltabellen des Steca-Wechselrichters.

Quellen:
- Modell 1   (Common):    SunSpec Common Model Specification (Standard-Layout)
- Modell 103 (Inverter):  test_scripts/sunspec_profiles.py (live am Gerät
                           verifiziert, siehe test_scripts/test_123.py)
- Modell 120 (Nameplate): test_scripts/STP60_SHP75_STPS60-SunSpec_Modbus-TI-en-15.pdf,
                           Abschnitt 5.2.5 "Table IC 120"
- Modell 160 (MPPT):      offizielle SunSpec-Modelldefinition
                           (github.com/sunspec/models, smdx_00160.xml) sowie
                           test_scripts/sunspec-implementation-technical-note_.pdf
                           (SolarEdge, Abschnitt "Multiple MPPT Inverter
                           Extension Model") zur Kreuzvalidierung
- Modell 802 (Battery):   offizielle SunSpec-Modelldefinition
                           (github.com/sunspec/models, smdx_00802.xml)

Modell 123 (Immediate Controls) wird hier bewusst NICHT aufgenommen: Es ist
am Gerät nicht zuverlässig lesbar und wird bereits von const.py/modbus_writer.py
(rein schreibend über die empirisch bestätigten Register 40217/40221)
abgedeckt.

Alle Offsets sind Wort-Offsets relativ zum ersten Datenregister eines
Modells, also relativ zu der Adresse, die unmittelbar auf das L-Register
(Länge) folgt - identisch zur Zählweise in test_123.py (current_register
nach `current_register += 2`).
"""

from __future__ import annotations

from dataclasses import dataclass, field

# --- SunSpec "nicht implementiert" Sentinel-Werte pro Typ ------------------
_NAN_UINT16 = 0xFFFF
_NAN_INT16 = -0x8000
_NAN_UINT32 = 0xFFFFFFFF
_NAN_INT32 = -0x80000000
_NAN_SUNSSF = -0x8000


@dataclass(frozen=True)
class SunSpecPoint:
    """Ein einzelnes SunSpec-Register (bzw. Registerpaar/-block)."""

    key: str
    offset: int
    type: str  # uint16, int16, acc16, enum16, bitfield16, sunssf,
    #             uint32, int32, acc32, bitfield32, float32, string, count, pad
    length: int = 1
    sf: str | None = None  # Name des zugehörigen Skalierungsfaktor-Punkts
    name: str = ""
    description: str = ""
    unit: str | None = None
    device_class: str | None = None
    diagnostic: bool = False
    enabled_default: bool = True
    symbols: dict[int, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SunSpecModel:
    """Layout eines SunSpec-Modells (Fixblock + optionaler Wiederholblock)."""

    model_id: int
    key: str
    name: str
    fixed_length: int
    points: tuple[SunSpecPoint, ...]
    repeating_points: tuple[SunSpecPoint, ...] = ()
    repeating_length: int = 0
    count_field: str | None = None  # Punkt im Fixblock, der die Anzahl N der
    # Wiederholblöcke enthält (z. B. "N" bei Modell 160)
    diagnostic: bool = False
    enabled_default: bool = True


# ============================================================================
# Modell 1 - Common Model (Hersteller/Modell/Version/Seriennummer)
# ============================================================================
MODEL_1 = SunSpecModel(
    model_id=1,
    key="common",
    name="SunSpec Common Model",
    fixed_length=66,
    points=(
        SunSpecPoint(
            "Mn",
            0,
            "string",
            16,
            name="Manufacturer",
            description="Herstellername",
            diagnostic=True,
        ),
        SunSpecPoint(
            "Md",
            16,
            "string",
            16,
            name="Model",
            description="Modellbezeichnung",
            diagnostic=True,
        ),
        SunSpecPoint(
            "Opt",
            32,
            "string",
            8,
            name="Options",
            description="Optionsfeld / Firmware-Variante",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "Vr",
            40,
            "string",
            8,
            name="Firmware version",
            description="Versionsangabe",
            diagnostic=True,
        ),
        SunSpecPoint(
            "SN",
            48,
            "string",
            16,
            name="Serial number",
            description="Geräte-Seriennummer",
            diagnostic=True,
        ),
        SunSpecPoint(
            "DA",
            64,
            "uint16",
            1,
            name="Device address",
            description="Modbus-Geräteadresse (Unit-ID)",
            diagnostic=True,
            enabled_default=False,
        ),
    ),
)


# ============================================================================
# Modell 103 - Inverter (Three Phase), Integer + Skalierungsfaktor
# Live am Gerät verifiziert (siehe Ausgabe test_123.py, Register 40072ff.)
# ============================================================================
MODEL_103 = SunSpecModel(
    model_id=103,
    key="inverter_103",
    name="SunSpec Inverter (Integer, dreiphasig)",
    fixed_length=50,
    points=(
        SunSpecPoint(
            "A",
            0,
            "uint16",
            sf="A_SF",
            name="AC current total",
            unit="A",
            device_class="current",
        ),
        SunSpecPoint(
            "AphA",
            1,
            "uint16",
            sf="A_SF",
            name="AC current phase L1",
            unit="A",
            device_class="current",
            enabled_default=False,
        ),
        SunSpecPoint(
            "AphB",
            2,
            "uint16",
            sf="A_SF",
            name="AC current phase L2",
            unit="A",
            device_class="current",
            enabled_default=False,
        ),
        SunSpecPoint(
            "AphC",
            3,
            "uint16",
            sf="A_SF",
            name="AC current phase L3",
            unit="A",
            device_class="current",
            enabled_default=False,
        ),
        SunSpecPoint("A_SF", 4, "sunssf"),
        SunSpecPoint(
            "PPVphAB",
            5,
            "uint16",
            sf="V_SF",
            name="AC voltage L1-L2",
            unit="V",
            device_class="voltage",
            enabled_default=False,
        ),
        SunSpecPoint(
            "PPVphBC",
            6,
            "uint16",
            sf="V_SF",
            name="AC voltage L2-L3",
            unit="V",
            device_class="voltage",
            enabled_default=False,
        ),
        SunSpecPoint(
            "PPVphCA",
            7,
            "uint16",
            sf="V_SF",
            name="AC voltage L3-L1",
            unit="V",
            device_class="voltage",
            enabled_default=False,
        ),
        SunSpecPoint(
            "PhVphA",
            8,
            "uint16",
            sf="V_SF",
            name="AC voltage L1-N",
            unit="V",
            device_class="voltage",
        ),
        SunSpecPoint(
            "PhVphB",
            9,
            "uint16",
            sf="V_SF",
            name="AC voltage L2-N",
            unit="V",
            device_class="voltage",
        ),
        SunSpecPoint(
            "PhVphC",
            10,
            "uint16",
            sf="V_SF",
            name="AC voltage L3-N",
            unit="V",
            device_class="voltage",
        ),
        SunSpecPoint("V_SF", 11, "sunssf"),
        SunSpecPoint(
            "W",
            12,
            "int16",
            sf="W_SF",
            name="AC active power",
            unit="W",
            device_class="power",
        ),
        SunSpecPoint("W_SF", 13, "sunssf"),
        SunSpecPoint(
            "Hz",
            14,
            "uint16",
            sf="Hz_SF",
            name="Grid frequency",
            unit="Hz",
            device_class="frequency",
        ),
        SunSpecPoint("Hz_SF", 15, "sunssf"),
        SunSpecPoint(
            "VA",
            16,
            "int16",
            sf="VA_SF",
            name="AC apparent power",
            unit="VA",
            device_class="apparent_power",
            enabled_default=False,
        ),
        SunSpecPoint("VA_SF", 17, "sunssf"),
        SunSpecPoint(
            "VAr",
            18,
            "int16",
            sf="VAr_SF",
            name="AC reactive power",
            unit="var",
            device_class="reactive_power",
            enabled_default=False,
        ),
        SunSpecPoint("VAr_SF", 19, "sunssf"),
        SunSpecPoint(
            "PF",
            20,
            "int16",
            sf="PF_SF",
            name="Power factor",
            unit="%",
            device_class="power_factor",
            enabled_default=False,
        ),
        SunSpecPoint("PF_SF", 21, "sunssf"),
        SunSpecPoint(
            "WH",
            22,
            "acc32",
            2,
            sf="WH_SF",
            name="Total yield",
            unit="Wh",
            device_class="energy",
        ),
        SunSpecPoint("WH_SF", 24, "sunssf"),
        SunSpecPoint(
            "DCA",
            25,
            "uint16",
            sf="DCA_SF",
            name="DC current",
            unit="A",
            device_class="current",
            enabled_default=False,
        ),
        SunSpecPoint("DCA_SF", 26, "sunssf"),
        SunSpecPoint(
            "DCV",
            27,
            "uint16",
            sf="DCV_SF",
            name="DC voltage",
            unit="V",
            device_class="voltage",
            enabled_default=False,
        ),
        SunSpecPoint("DCV_SF", 28, "sunssf"),
        SunSpecPoint(
            "DCW",
            29,
            "int16",
            sf="DCW_SF",
            name="DC power",
            unit="W",
            device_class="power",
        ),
        SunSpecPoint("DCW_SF", 30, "sunssf"),
        SunSpecPoint(
            "TmpCab",
            31,
            "int16",
            sf="Tmp_SF",
            name="Cabinet temperature",
            unit="°C",
            device_class="temperature",
        ),
        SunSpecPoint(
            "TmpSnk",
            32,
            "int16",
            sf="Tmp_SF",
            name="Heat sink temperature",
            unit="°C",
            device_class="temperature",
        ),
        SunSpecPoint(
            "TmpTrns",
            33,
            "int16",
            sf="Tmp_SF",
            name="Transformer temperature",
            unit="°C",
            device_class="temperature",
            enabled_default=False,
        ),
        SunSpecPoint(
            "TmpOt",
            34,
            "int16",
            sf="Tmp_SF",
            name="Other temperature",
            unit="°C",
            device_class="temperature",
            enabled_default=False,
        ),
        SunSpecPoint("Tmp_SF", 35, "sunssf"),
        SunSpecPoint(
            "St",
            36,
            "enum16",
            name="Operating state",
            diagnostic=True,
            symbols={
                1: "OFF",
                2: "SLEEPING",
                3: "STARTING",
                4: "MPPT",
                5: "THROTTLED",
                6: "SHUTTING_DOWN",
                7: "FAULT",
                8: "STANDBY",
            },
        ),
        SunSpecPoint(
            "StVnd",
            37,
            "enum16",
            name="Vendor operating state",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "Evt1",
            38,
            "bitfield32",
            2,
            name="Events 1",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "Evt2",
            40,
            "bitfield32",
            2,
            name="Events 2",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "EvtVnd1",
            42,
            "bitfield32",
            2,
            name="Vendor event 1",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "EvtVnd2",
            44,
            "bitfield32",
            2,
            name="Vendor event 2",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "EvtVnd3",
            46,
            "bitfield32",
            2,
            name="Vendor event 3",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "EvtVnd4",
            48,
            "bitfield32",
            2,
            name="Vendor event 4",
            diagnostic=True,
            enabled_default=False,
        ),
    ),
)


# ============================================================================
# Modell 120 - Inverter Controls Nameplate Ratings
# Quelle: STP60_SHP75_STPS60-SunSpec_Modbus-TI-en-15.pdf, Abschnitt 5.2.5
# ============================================================================
MODEL_120 = SunSpecModel(
    model_id=120,
    key="nameplate",
    name="SunSpec Nameplate Ratings",
    fixed_length=26,
    diagnostic=True,
    points=(
        SunSpecPoint(
            "DERTyp", 0, "enum16", name="DER type", diagnostic=True, symbols={4: "PV"}
        ),
        SunSpecPoint(
            "WRtg",
            1,
            "uint16",
            sf="WRtg_SF",
            name="Active power rating",
            unit="W",
            device_class="power",
            diagnostic=True,
        ),
        SunSpecPoint("WRtg_SF", 2, "sunssf"),
        SunSpecPoint(
            "VARtg",
            3,
            "uint16",
            sf="VARtg_SF",
            name="Apparent power rating",
            unit="VA",
            device_class="apparent_power",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint("VARtg_SF", 4, "sunssf"),
        SunSpecPoint(
            "VArRtgQ1",
            5,
            "int16",
            sf="VArRtg_SF",
            name="Reactive power rating Q1",
            unit="var",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "VArRtgQ2",
            6,
            "int16",
            sf="VArRtg_SF",
            name="Reactive power rating Q2",
            unit="var",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "VArRtgQ3",
            7,
            "int16",
            sf="VArRtg_SF",
            name="Reactive power rating Q3",
            unit="var",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "VArRtgQ4",
            8,
            "int16",
            sf="VArRtg_SF",
            name="Reactive power rating Q4",
            unit="var",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint("VArRtg_SF", 9, "sunssf"),
        SunSpecPoint(
            "ARtg",
            10,
            "uint16",
            sf="ARtg_SF",
            name="Current rating",
            unit="A",
            device_class="current",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint("ARtg_SF", 11, "sunssf"),
        SunSpecPoint(
            "PFRtgQ1",
            12,
            "int16",
            sf="PFRtg_SF",
            name="Min power factor Q1",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "PFRtgQ2",
            13,
            "int16",
            sf="PFRtg_SF",
            name="Min power factor Q2",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "PFRtgQ3",
            14,
            "int16",
            sf="PFRtg_SF",
            name="Min power factor Q3",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "PFRtgQ4",
            15,
            "int16",
            sf="PFRtg_SF",
            name="Min power factor Q4",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint("PFRtg_SF", 16, "sunssf"),
        SunSpecPoint(
            "WHRtg",
            17,
            "uint16",
            sf="WHRtg_SF",
            name="Storage capacity",
            unit="Wh",
            device_class="energy",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint("WHRtg_SF", 18, "sunssf"),
        SunSpecPoint(
            "AhrRtg",
            19,
            "uint16",
            sf="AhrRtg_SF",
            name="Usable amp-hour capacity",
            unit="Ah",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint("AhrRtg_SF", 20, "sunssf"),
        SunSpecPoint(
            "MaxChaRte",
            21,
            "uint16",
            sf="MaxChaRte_SF",
            name="Max charge rate",
            unit="W",
            device_class="power",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint("MaxChaRte_SF", 22, "sunssf"),
        SunSpecPoint(
            "MaxDisChaRte",
            23,
            "uint16",
            sf="MaxDisChaRte_SF",
            name="Max discharge rate",
            unit="W",
            device_class="power",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint("MaxDisChaRte_SF", 24, "sunssf"),
        SunSpecPoint("pad", 25, "pad"),
    ),
)


# ============================================================================
# Modell 160 - Multiple MPPT Inverter Extension
# Quelle: offizielle SunSpec-Modelldefinition (smdx_00160.xml), Fixblock 8
# Register + N Wiederholblöcke à 20 Register (N über Feld "N" im Fixblock)
# ============================================================================
_MPPT_DC_ST_SYMBOLS = {
    1: "OFF",
    2: "SLEEPING",
    3: "STARTING",
    4: "MPPT",
    5: "THROTTLED",
    6: "SHUTTING_DOWN",
    7: "FAULT",
    8: "STANDBY",
    9: "TEST",
}

MODEL_160 = SunSpecModel(
    model_id=160,
    key="mppt",
    name="SunSpec Multiple MPPT Inverter Extension",
    fixed_length=8,
    points=(
        SunSpecPoint("DCA_SF", 0, "sunssf"),
        SunSpecPoint("DCV_SF", 1, "sunssf"),
        SunSpecPoint("DCW_SF", 2, "sunssf"),
        SunSpecPoint("DCWH_SF", 3, "sunssf"),
        SunSpecPoint(
            "Evt",
            4,
            "bitfield32",
            2,
            name="MPPT events (global)",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint("N", 6, "count", name="MPPT module count", diagnostic=True),
        SunSpecPoint(
            "TmsPer",
            7,
            "uint16",
            name="Timestamp period",
            unit="s",
            diagnostic=True,
            enabled_default=False,
        ),
    ),
    count_field="N",
    repeating_length=20,
    repeating_points=(
        SunSpecPoint(
            "ID", 0, "uint16", name="Tracker ID", diagnostic=True, enabled_default=False
        ),
        SunSpecPoint(
            "IDStr",
            1,
            "string",
            8,
            name="Tracker ID string",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "DCA",
            9,
            "uint16",
            sf="DCA_SF",
            name="DC current",
            unit="A",
            device_class="current",
        ),
        SunSpecPoint(
            "DCV",
            10,
            "uint16",
            sf="DCV_SF",
            name="DC voltage",
            unit="V",
            device_class="voltage",
        ),
        SunSpecPoint(
            "DCW",
            11,
            "uint16",
            sf="DCW_SF",
            name="DC power",
            unit="W",
            device_class="power",
        ),
        SunSpecPoint(
            "DCWH",
            12,
            "acc32",
            2,
            sf="DCWH_SF",
            name="DC yield (tracker)",
            unit="Wh",
            device_class="energy",
            enabled_default=False,
        ),
        SunSpecPoint(
            "Tms",
            14,
            "uint32",
            2,
            name="Timestamp",
            diagnostic=True,
            enabled_default=False,
        ),
        SunSpecPoint(
            "Tmp",
            16,
            "int16",
            name="Tracker temperature",
            unit="°C",
            device_class="temperature",
            enabled_default=False,
        ),
        SunSpecPoint(
            "DCSt",
            17,
            "enum16",
            name="Tracker state",
            diagnostic=True,
            symbols=_MPPT_DC_ST_SYMBOLS,
        ),
        SunSpecPoint(
            "DCEvt",
            18,
            "bitfield32",
            2,
            name="Tracker events",
            diagnostic=True,
            enabled_default=False,
        ),
    ),
)


# ============================================================================
# Modell 802 - Battery Base Model
# Quelle: offizielle SunSpec-Modelldefinition (smdx_00802.xml)
# Nach Nutzerentscheid: anlegen, aber standardmäßig deaktiviert (der Steca
# hat vermutlich keinen Batteriespeicher - Modell wird nur vorgehalten).
# ============================================================================
_BATTERY_CHAST_SYMBOLS = {
    1: "OFF",
    2: "EMPTY",
    3: "DISCHARGING",
    4: "CHARGING",
    5: "FULL",
    6: "HOLDING",
    7: "TESTING",
}
_BATTERY_STATE_SYMBOLS = {
    1: "DISCONNECTED",
    2: "INITIALIZING",
    3: "CONNECTED",
    4: "STANDBY",
    5: "SOC_PROTECTION",
    6: "SUSPENDING",
    99: "FAULT",
}

MODEL_802 = SunSpecModel(
    model_id=802,
    key="battery",
    name="SunSpec Battery Base Model",
    fixed_length=62,
    diagnostic=True,
    enabled_default=False,
    points=(
        SunSpecPoint(
            "AHRtg",
            0,
            "uint16",
            sf="AHRtg_SF",
            name="Nameplate capacity (Ah)",
            unit="Ah",
        ),
        SunSpecPoint(
            "WHRtg",
            1,
            "uint16",
            sf="WHRtg_SF",
            name="Nameplate capacity (Wh)",
            unit="Wh",
            device_class="energy",
        ),
        SunSpecPoint(
            "WChaRteMax",
            2,
            "uint16",
            sf="WChaDisChaMax_SF",
            name="Max charge rate",
            unit="W",
            device_class="power",
        ),
        SunSpecPoint(
            "WDisChaRteMax",
            3,
            "uint16",
            sf="WChaDisChaMax_SF",
            name="Max discharge rate",
            unit="W",
            device_class="power",
        ),
        SunSpecPoint(
            "DisChaRte",
            4,
            "uint16",
            sf="DisChaRte_SF",
            name="Self discharge rate",
            unit="%",
        ),
        SunSpecPoint(
            "SoCMax", 5, "uint16", sf="SoC_SF", name="Max state of charge", unit="%"
        ),
        SunSpecPoint(
            "SoCMin", 6, "uint16", sf="SoC_SF", name="Min state of charge", unit="%"
        ),
        SunSpecPoint(
            "SocRsvMax", 7, "uint16", sf="SoC_SF", name="Max reserve", unit="%"
        ),
        SunSpecPoint(
            "SoCRsvMin", 8, "uint16", sf="SoC_SF", name="Min reserve", unit="%"
        ),
        SunSpecPoint(
            "SoC",
            9,
            "uint16",
            sf="SoC_SF",
            name="State of charge (SoC)",
            unit="%",
            device_class="battery",
        ),
        SunSpecPoint(
            "DoD", 10, "uint16", sf="DoD_SF", name="Depth of discharge (DoD)", unit="%"
        ),
        SunSpecPoint(
            "SoH", 11, "uint16", sf="SoH_SF", name="State of health (SoH)", unit="%"
        ),
        SunSpecPoint("NCyc", 12, "uint32", 2, name="Cycle count"),
        SunSpecPoint(
            "ChaSt", 14, "enum16", name="Charge status", symbols=_BATTERY_CHAST_SYMBOLS
        ),
        SunSpecPoint(
            "LocRemCtl",
            15,
            "enum16",
            name="Control mode",
            symbols={0: "REMOTE", 1: "LOCAL"},
        ),
        SunSpecPoint("Hb", 16, "uint16", name="Battery heartbeat"),
        SunSpecPoint("CtrlHb", 17, "uint16", name="Controller heartbeat"),
        SunSpecPoint("AlmRst", 18, "uint16", name="Alarm reset"),
        SunSpecPoint(
            "Typ",
            19,
            "enum16",
            name="Battery type",
            symbols={
                0: "UNKNOWN",
                1: "LEAD_ACID",
                2: "NICKEL_METAL_HYDRATE",
                3: "NICKEL_CADMIUM",
                4: "LITHIUM_ION",
                5: "CARBON_ZINC",
                6: "ZINC_CHLORIDE",
                7: "ALKALINE",
                8: "RECHARGEABLE_ALKALINE",
                9: "SODIUM_SULFUR",
                10: "FLOW",
                99: "OTHER",
            },
        ),
        SunSpecPoint(
            "State",
            20,
            "enum16",
            name="Battery bank state",
            symbols=_BATTERY_STATE_SYMBOLS,
        ),
        SunSpecPoint("StateVnd", 21, "enum16", name="Vendor battery bank state"),
        SunSpecPoint("WarrDt", 22, "uint32", 2, name="Warranty date"),
        SunSpecPoint("Evt1", 24, "bitfield32", 2, name="Battery events 1"),
        SunSpecPoint("Evt2", 26, "bitfield32", 2, name="Battery events 2"),
        SunSpecPoint("EvtVnd1", 28, "bitfield32", 2, name="Vendor event 1"),
        SunSpecPoint("EvtVnd2", 30, "bitfield32", 2, name="Vendor event 2"),
        SunSpecPoint(
            "V",
            32,
            "uint16",
            sf="V_SF",
            name="Battery voltage",
            unit="V",
            device_class="voltage",
        ),
        SunSpecPoint(
            "VMax",
            33,
            "uint16",
            sf="V_SF",
            name="Max battery voltage",
            unit="V",
            device_class="voltage",
        ),
        SunSpecPoint(
            "VMin",
            34,
            "uint16",
            sf="V_SF",
            name="Min battery voltage",
            unit="V",
            device_class="voltage",
        ),
        SunSpecPoint(
            "CellVMax",
            35,
            "uint16",
            sf="CellV_SF",
            name="Max cell voltage",
            unit="V",
            device_class="voltage",
        ),
        SunSpecPoint("CellVMaxStr", 36, "uint16", name="Max cell voltage string"),
        SunSpecPoint("CellVMaxMod", 37, "uint16", name="Max cell voltage module"),
        SunSpecPoint(
            "CellVMin",
            38,
            "uint16",
            sf="CellV_SF",
            name="Min cell voltage",
            unit="V",
            device_class="voltage",
        ),
        SunSpecPoint("CellVMinStr", 39, "uint16", name="Min cell voltage string"),
        SunSpecPoint("CellVMinMod", 40, "uint16", name="Min cell voltage module"),
        SunSpecPoint(
            "CellVAvg",
            41,
            "uint16",
            sf="CellV_SF",
            name="Average cell voltage",
            unit="V",
            device_class="voltage",
        ),
        SunSpecPoint(
            "A",
            42,
            "int16",
            sf="A_SF",
            name="Battery current",
            unit="A",
            device_class="current",
        ),
        SunSpecPoint(
            "AChaMax",
            43,
            "uint16",
            sf="AMax_SF",
            name="Max charge current",
            unit="A",
            device_class="current",
        ),
        SunSpecPoint(
            "ADisChaMax",
            44,
            "uint16",
            sf="AMax_SF",
            name="Max discharge current",
            unit="A",
            device_class="current",
        ),
        SunSpecPoint(
            "W",
            45,
            "int16",
            sf="W_SF",
            name="Battery power",
            unit="W",
            device_class="power",
        ),
        SunSpecPoint(
            "ReqInvState",
            46,
            "enum16",
            name="Inverter state request",
            symbols={0: "NO_REQUEST", 1: "START", 2: "STOP"},
        ),
        SunSpecPoint(
            "ReqW",
            47,
            "int16",
            sf="W_SF",
            name="Requested power",
            unit="W",
            device_class="power",
        ),
        SunSpecPoint(
            "SetOp",
            48,
            "enum16",
            name="Set operation",
            symbols={1: "CONNECT", 2: "DISCONNECT"},
        ),
        SunSpecPoint(
            "SetInvState",
            49,
            "enum16",
            name="Inverter state setpoint",
            symbols={1: "STOPPED", 2: "STANDBY", 3: "STARTED"},
        ),
        SunSpecPoint("AHRtg_SF", 50, "sunssf"),
        SunSpecPoint("WHRtg_SF", 51, "sunssf"),
        SunSpecPoint("WChaDisChaMax_SF", 52, "sunssf"),
        SunSpecPoint("DisChaRte_SF", 53, "sunssf"),
        SunSpecPoint("SoC_SF", 54, "sunssf"),
        SunSpecPoint("DoD_SF", 55, "sunssf"),
        SunSpecPoint("SoH_SF", 56, "sunssf"),
        SunSpecPoint("V_SF", 57, "sunssf"),
        SunSpecPoint("CellV_SF", 58, "sunssf"),
        SunSpecPoint("A_SF", 59, "sunssf"),
        SunSpecPoint("AMax_SF", 60, "sunssf"),
        SunSpecPoint("W_SF", 61, "sunssf"),
    ),
)


# Modelle, die aktiv unterstützt/decodiert werden.
SUNSPEC_MODELS: dict[int, SunSpecModel] = {
    1: MODEL_1,
    103: MODEL_103,
    120: MODEL_120,
    160: MODEL_160,
    802: MODEL_802,
}

# Modelle, die im Registerscan bewusst übersprungen werden (bereits an
# anderer Stelle behandelt bzw. nicht zuverlässig lesbar).
SKIP_MODELS: frozenset[int] = frozenset({123})
