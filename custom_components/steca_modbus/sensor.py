"""Sensoren: SunSpec (Modbus TCP), Web-API (pykoplenti) und Regelungsstatus.

Zwei unabhängige Lesequellen mit getrennten Intervallen:

1. **SunSpec über Modbus TCP** – schnell (Standard 10 s), direkt vom
   Wechselrichter. Siehe `modbus_reader.py` / `sunspec_models.py`.
2. **Web-API (pykoplenti)** – langsamer (Standard 30 s), dafür mit allen
   Statistiken. Siehe `kostal_api.py` / `api_sensors.py`.

Daraus entstehen drei Sensorarten:

- **Kombiniert** (`combined_sensors.py`): Werte, die es in BEIDEN Quellen
  gibt – z. B. AC-Leistung, Frequenz, DC-Strings. Es entsteht nur eine
  Entity; **Modbus hat Vorrang**, die Web-API ist Rückfallebene. Das
  Attribut `quelle` zeigt, welcher Pfad den aktuellen Wert geliefert hat.
- **Nur Web-API**: alle Statistiken (Tag/Monat/Jahr), Autarkie,
  Eigenverbrauch, Hausverbrauch, Update-/Portalstatus.
- **Nur SunSpec**: Temperaturen, Ereignis-Bitfelder, Typenschild (Modell
  120), Common-Block (Modell 1).

Wie bei der offiziellen Kostal-Integration wird ein Kernsatz aktiviert; der
Rest ist angelegt, aber deaktiviert und per Klick einschaltbar.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import StecaRuntimeData, const
from .api_sensors import ApiSensorDef
from .combined_sensors import (
    COMBINED_SENSORS,
    COVERED_SUNSPEC_FIELDS,
    CombinedSensorDef,
)
from .device import build_device_info
from .sunspec_models import SUNSPEC_MODELS, SunSpecPoint

# Device-Class-Strings, die einen Momentanwert darstellen
_MEASUREMENT_DEVICE_CLASSES = {
    "power", "current", "voltage", "frequency", "temperature",
    "apparent_power", "reactive_power", "power_factor", "battery",
}
_TOTAL_INCREASING_DEVICE_CLASSES = {"energy"}


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    runtime: StecaRuntimeData = hass.data[const.DOMAIN][entry.entry_id]

    entities: list[SensorEntity] = []

    # 1. Kombinierte Sensoren (Modbus-Vorrang, Web-API als Fallback)
    covered_api_keys = _build_combined(runtime, entry, entities)

    # 2. Reine Web-API-Sensoren (alles, was kein kombinierter Sensor abdeckt)
    _build_api(runtime, entry, entities, covered_api_keys)

    # 3. Reine SunSpec-Sensoren
    entities.extend(_build_sunspec_entities(runtime, entry))

    # 4. Regelungs- und Diagnosesensoren
    entities.append(ModbusSetpointSensor(runtime, entry))
    entities.append(TargetExportSensor(runtime, entry))
    entities.append(RegulationStatusSensor(runtime, entry))
    entities.append(AvailableIdsSensor(runtime, entry))

    async_add_entities(entities)


# ── Aufbau der Entity-Listen ────────────────────────────────────────────────

def _verfuegbare_api_keys(runtime: StecaRuntimeData) -> set[str]:
    api = runtime.coordinator.api
    return {f"{d.module_id}/{d.data_id}" for d in getattr(api, "sensor_defs", [])}


def _verfuegbare_sunspec_modelle(runtime: StecaRuntimeData) -> set[int]:
    if runtime.sunspec_coordinator is None:
        return set()
    return set(runtime.sunspec_coordinator.reader.models)


def _build_combined(
    runtime: StecaRuntimeData, entry: ConfigEntry, entities: list[SensorEntity]
) -> set[str]:
    """Legt kombinierte Sensoren an, gibt die dadurch belegten API-Keys zurück."""
    api_keys = _verfuegbare_api_keys(runtime)
    modelle = _verfuegbare_sunspec_modelle(runtime)
    belegt: set[str] = set()

    for definition in COMBINED_SENSORS:
        hat_sunspec = definition.sunspec_model in modelle
        hat_api = definition.api_key in api_keys
        if not hat_sunspec and not hat_api:
            # Keine der beiden Quellen vorhanden -> keine Entity
            continue
        entities.append(
            CombinedSensor(runtime, entry, definition, hat_sunspec, hat_api)
        )
        if definition.api_key:
            belegt.add(definition.api_key)

    return belegt


def _build_api(
    runtime: StecaRuntimeData,
    entry: ConfigEntry,
    entities: list[SensorEntity],
    covered: set[str],
) -> None:
    for definition in getattr(runtime.coordinator.api, "sensor_defs", []):
        if definition.key in covered:
            continue
        entities.append(ApiSensor(runtime, entry, definition))


def _build_sunspec_entities(
    runtime: StecaRuntimeData, entry: ConfigEntry
) -> list[SensorEntity]:
    coordinator = runtime.sunspec_coordinator
    if coordinator is None:
        return []

    found_models = set(coordinator.reader.models)
    entities: list[SensorEntity] = []

    for model_id, model in SUNSPEC_MODELS.items():
        if model_id not in found_models:
            continue
        belegt = COVERED_SUNSPEC_FIELDS.get(model_id, frozenset())

        if model_id == 160:
            modules = (coordinator.data or {}).get(160, {}).get("_modules", [])
            for idx in range(len(modules)):
                for point in model.repeating_points:
                    if not point.name or point.key in belegt:
                        continue
                    entities.append(SunSpecMpptSensor(runtime, entry, point, idx))
            continue

        for point in model.points:
            if not point.name or point.key in belegt:
                continue
            entities.append(
                SunSpecPointSensor(
                    runtime,
                    entry,
                    model_id,
                    point,
                    diagnostic=model.diagnostic or point.diagnostic,
                    enabled_default=model.enabled_default and point.enabled_default,
                )
            )

    return entities


def _device_info(runtime: StecaRuntimeData, entry: ConfigEntry) -> DeviceInfo:
    info = runtime.coordinator.api.device_info or {}
    common = (
        runtime.sunspec_coordinator.common_info
        if runtime.sunspec_coordinator is not None
        else {}
    )
    return build_device_info(entry, info.get("sw_version"), common)


def _device_class(value: str | None, symbols: dict | None = None):
    if symbols:
        return SensorDeviceClass.ENUM
    if value is None:
        return None
    try:
        return SensorDeviceClass(value)
    except ValueError:
        return None


def _state_class(value: str | None):
    if value is None:
        return None
    try:
        return SensorStateClass(value)
    except ValueError:
        return None


def _state_class_fuer_point(point: SunSpecPoint):
    if point.symbols or point.device_class is None:
        return None
    if point.device_class in _MEASUREMENT_DEVICE_CLASSES:
        return SensorStateClass.MEASUREMENT
    if point.device_class in _TOTAL_INCREASING_DEVICE_CLASSES:
        return SensorStateClass.TOTAL_INCREASING
    return None


# ── Basisklasse mit Zugriff auf beide Coordinator ───────────────────────────

class _StecaSensorBase(CoordinatorEntity, SensorEntity):
    """Hängt an einem Coordinator, kann aber auf beide zugreifen.

    Kombinierte Sensoren müssen auf Aktualisierungen BEIDER Quellen
    reagieren. CoordinatorEntity kennt nur einen – der zweite wird in
    `async_added_to_hass()` als zusätzlicher Listener registriert.
    """

    _attr_has_entity_name = True

    def __init__(self, runtime: StecaRuntimeData, entry: ConfigEntry, primary) -> None:
        super().__init__(primary)
        self._runtime = runtime
        self._api_coordinator = runtime.coordinator
        self._sunspec_coordinator = runtime.sunspec_coordinator
        self._attr_device_info = _device_info(runtime, entry)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        for coordinator in (self._api_coordinator, self._sunspec_coordinator):
            if coordinator is None or coordinator is self.coordinator:
                continue
            add_listener = getattr(coordinator, "async_add_listener", None)
            if add_listener is None:
                continue
            self.async_on_remove(add_listener(self.async_write_ha_state))

    # -- Rohwerte der beiden Quellen -------------------------------------

    def _api_raw(self, key: str | None) -> Any:
        if not key:
            return None
        data = self._api_coordinator.data or {}
        return data.get(key)

    def _sunspec_raw(
        self, model_id: int | None, field: str | None, module_index: int | None = None
    ) -> Any:
        if self._sunspec_coordinator is None or model_id is None or not field:
            return None
        data = self._sunspec_coordinator.data or {}
        modell = data.get(model_id) or {}
        if module_index is None:
            return modell.get(field)
        module = modell.get("_modules") or []
        if module_index >= len(module):
            return None
        return module[module_index].get(field)


def _skaliere(value: Any, factor: float, precision: int) -> Any:
    """Wendet Faktor und Rundung an; Nicht-Zahlen bleiben unverändert."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return round(float(value) * factor, precision)
    except (TypeError, ValueError):
        return value


# ── Kombinierter Sensor (Modbus-Vorrang) ────────────────────────────────────

class CombinedSensor(_StecaSensorBase):
    """Ein Messwert aus zwei Quellen – SunSpec zuerst, Web-API als Fallback."""

    def __init__(
        self,
        runtime: StecaRuntimeData,
        entry: ConfigEntry,
        definition: CombinedSensorDef,
        hat_sunspec: bool,
        hat_api: bool,
    ) -> None:
        # Primärer Coordinator ist der, dessen Quelle Vorrang hat und
        # tatsächlich existiert.
        primary = (
            runtime.sunspec_coordinator
            if hat_sunspec and runtime.sunspec_coordinator is not None
            else runtime.coordinator
        )
        super().__init__(runtime, entry, primary)
        self._def = definition
        self._hat_sunspec = hat_sunspec
        self._hat_api = hat_api

        self._attr_name = definition.name
        self._attr_unique_id = f"{entry.entry_id}_kombi_{definition.key}"
        self._attr_native_unit_of_measurement = definition.unit
        self._attr_device_class = _device_class(definition.device_class)
        self._attr_state_class = _state_class(definition.state_class)
        if definition.icon:
            self._attr_icon = definition.icon
        self._attr_entity_registry_enabled_default = definition.enabled_default
        if definition.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def _wert_sunspec(self) -> Any:
        if not self._hat_sunspec:
            return None
        roh = self._sunspec_raw(
            self._def.sunspec_model,
            self._def.sunspec_field,
            self._def.sunspec_module_index,
        )
        return _skaliere(roh, self._def.sunspec_factor, self._def.precision)

    @property
    def _wert_api(self) -> Any:
        if not self._hat_api:
            return None
        roh = self._api_raw(self._def.api_key)
        return _skaliere(roh, self._def.api_factor, self._def.precision)

    @property
    def native_value(self) -> Any:
        wert = self._wert_sunspec
        if wert is None:
            wert = self._wert_api
        return wert

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        wert_sunspec = self._wert_sunspec
        wert_api = self._wert_api

        if wert_sunspec is not None:
            quelle = f"SunSpec Modbus, Modell {self._def.sunspec_model}"
        elif wert_api is not None:
            quelle = f"Web-API (pykoplenti), {self._def.api_key}"
        else:
            quelle = "keine Quelle verfügbar"

        return {
            "quelle": quelle,
            "vorrang": "Modbus/SunSpec",
            "wert_modbus": wert_sunspec,
            "wert_web_api": wert_api,
        }


# ── Reiner Web-API-Sensor ───────────────────────────────────────────────────

class ApiSensor(_StecaSensorBase):
    """Sensor für ein Prozessdatum der Web-API."""

    def __init__(
        self, runtime: StecaRuntimeData, entry: ConfigEntry, definition: ApiSensorDef
    ) -> None:
        super().__init__(runtime, entry, runtime.coordinator)
        self._def = definition
        self._attr_name = definition.name
        # Schlüssel enthält "/" und ":" – für die unique_id normalisieren
        sichere_id = definition.key.replace("/", "_").replace(":", "_")
        self._attr_unique_id = f"{entry.entry_id}_api_{sichere_id}"
        self._attr_native_unit_of_measurement = definition.unit
        self._attr_device_class = _device_class(definition.device_class)
        self._attr_state_class = _state_class(definition.state_class)
        if definition.icon:
            self._attr_icon = definition.icon
        self._attr_entity_registry_enabled_default = definition.enabled_default
        if definition.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> Any:
        roh = self._api_raw(self._def.key)
        return _skaliere(roh, self._def.factor or 1.0, self._def.precision)

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {
            "quelle": "Web-API (pykoplenti)",
            "prozessdatum": self._def.key,
        }


# ── Regelungs- und Diagnosesensoren ─────────────────────────────────────────

class ModbusSetpointSensor(_StecaSensorBase):
    """WR-Limit – intern gehalten, da Register 40217 = 0 zurückliefert."""

    _attr_name = "WR-Limit (Modbus gesetzt)"
    _attr_native_unit_of_measurement = "%"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:transmission-tower-export"

    def __init__(self, runtime: StecaRuntimeData, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, runtime.coordinator)
        self._attr_unique_id = f"{entry.entry_id}_modbus_setpoint"

    @property
    def native_value(self) -> float:
        return round(self._api_coordinator.current_setpoint_pct, 1)

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {"quelle": "Modbus TCP (intern, Register 40217 write-only)"}


class TargetExportSensor(_StecaSensorBase):
    """Berechnete Ziel-Einspeisegrenze in Watt."""

    _attr_name = "Ziel-Einspeisegrenze"
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, runtime: StecaRuntimeData, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, runtime.coordinator)
        self._controller = runtime.controller
        self._attr_unique_id = f"{entry.entry_id}_target_export_w"

    @property
    def native_value(self) -> float:
        return round(self._controller.target_export_w, 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "quelle": "Berechnung (Wp × Schwelle%)",
            "peak_power_wp": self._controller.config.peak_power_wp,
            "schwelle_pct": self._controller.config.feedin_limit_percent,
        }


class RegulationStatusSensor(_StecaSensorBase):
    """Zeigt an, was die Regelung im letzten Zyklus entschieden hat."""

    _attr_name = "Regelungs-Status"
    _attr_icon = "mdi:information-outline"

    def __init__(self, runtime: StecaRuntimeData, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, runtime.coordinator)
        self._controller = runtime.controller
        self._attr_unique_id = f"{entry.entry_id}_regulation_status"

    @property
    def native_value(self) -> str:
        return self._controller.last_reason[:250]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        cfg = self._controller.config
        return {
            "quelle": "Regelung (intern)",
            "netz_sensor": cfg.grid_sensor_entity_id,
            "vorzeichen_invertiert": cfg.invert_grid_sign,
            "anlagenleistung_wp": cfg.peak_power_wp,
            "schwelle_pct": cfg.feedin_limit_percent,
            "ziel_einspeisung_w": round(self._controller.target_export_w, 1),
            "totband_w": round(max(cfg.peak_power_wp * 0.012, cfg.deadband_w), 1),
            "gain": cfg.gain,
            "min_limit_pct": cfg.min_setpoint_percent,
            "regelung_aktiv": self._api_coordinator.regulation_enabled,
            "aktuelles_wr_limit_pct": self._api_coordinator.current_setpoint_pct,
        }


class AvailableIdsSensor(_StecaSensorBase):
    """Diagnose: welche Prozessdaten-IDs liefert das Gerät?

    Der State zeigt die erkannte AC-Leistungsquelle als "modul/id". Die
    Attribute listen alle verfügbaren IDs modul-qualifiziert auf – genau in
    der Schreibweise für das Feld "AC-Leistungs-ID" im Options-Flow.
    """

    _attr_name = "Verfügbare Prozessdaten-IDs"
    _attr_icon = "mdi:format-list-bulleted"
    _attr_entity_registry_enabled_default = False
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, runtime: StecaRuntimeData, entry: ConfigEntry) -> None:
        super().__init__(runtime, entry, runtime.coordinator)
        self._api = runtime.coordinator.api
        self._attr_unique_id = f"{entry.entry_id}_available_ids"

    @property
    def native_value(self) -> str:
        return self._api.ac_power_source or "nicht erkannt"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ids = list(getattr(self._api, "available_ids", []) or [])
        by_module = dict(getattr(self._api, "available_by_module", {}) or {})
        sensor_defs = list(getattr(self._api, "sensor_defs", []) or [])
        sunspec_modelle = sorted(
            self._sunspec_coordinator.reader.models
            if self._sunspec_coordinator is not None
            else []
        )
        return {
            "quelle": "Web-API (pykoplenti), alle Module",
            "anzahl": len(ids),
            "module": {m: len(i) for m, i in sorted(by_module.items())},
            "angelegte_api_sensoren": len(sensor_defs),
            "gefundene_sunspec_modelle": sunspec_modelle,
            "verfuegbare_ids": ids,
            "ids_je_modul": by_module,
            "hinweis": (
                "Passende ID für die AC-Wirkleistung heraussuchen und unter "
                "Einstellungen → Geräte & Dienste → Konfigurieren im Feld "
                "'AC-Leistungs-ID' eintragen (Schreibweise 'modul/id', "
                "z. B. 'devices:local:ac/P')."
            ),
        }


# ── Reine SunSpec-Entities ──────────────────────────────────────────────────

class SunSpecPointSensor(_StecaSensorBase):
    """Sensor für ein SunSpec-Registerfeld (Modell 1/103/120/802)."""

    def __init__(
        self,
        runtime: StecaRuntimeData,
        entry: ConfigEntry,
        model_id: int,
        point: SunSpecPoint,
        *,
        diagnostic: bool,
        enabled_default: bool,
    ) -> None:
        super().__init__(runtime, entry, runtime.sunspec_coordinator)
        self._model_id = model_id
        self._point = point
        self._attr_name = point.name
        self._attr_unique_id = f"{entry.entry_id}_sunspec_{model_id}_{point.key}"
        self._attr_native_unit_of_measurement = point.unit
        self._attr_device_class = _device_class(point.device_class, point.symbols)
        self._attr_state_class = _state_class_fuer_point(point)
        if point.symbols:
            self._attr_options = sorted(set(point.symbols.values()))
        self._attr_entity_registry_enabled_default = enabled_default
        if diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> Any:
        return self._sunspec_raw(self._model_id, self._point.key)

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {
            "quelle": f"SunSpec Modbus, Modell {self._model_id}",
            "beschreibung": self._point.description,
        }


class SunSpecMpptSensor(_StecaSensorBase):
    """Sensor für ein Feld im Wiederholblock von Modell 160 (MPPT)."""

    def __init__(
        self,
        runtime: StecaRuntimeData,
        entry: ConfigEntry,
        point: SunSpecPoint,
        module_index: int,
    ) -> None:
        super().__init__(runtime, entry, runtime.sunspec_coordinator)
        self._point = point
        self._module_index = module_index
        self._attr_name = f"{point.name} Tracker {module_index + 1}"
        self._attr_unique_id = f"{entry.entry_id}_sunspec_160_{module_index}_{point.key}"
        self._attr_native_unit_of_measurement = point.unit
        self._attr_device_class = _device_class(point.device_class, point.symbols)
        self._attr_state_class = _state_class_fuer_point(point)
        if point.symbols:
            self._attr_options = sorted(set(point.symbols.values()))
        self._attr_entity_registry_enabled_default = point.enabled_default
        if point.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def native_value(self) -> Any:
        return self._sunspec_raw(160, self._point.key, self._module_index)

    @property
    def extra_state_attributes(self) -> dict[str, str]:
        return {
            "quelle": "SunSpec Modbus, Modell 160 (MPPT)",
            "beschreibung": self._point.description,
        }
