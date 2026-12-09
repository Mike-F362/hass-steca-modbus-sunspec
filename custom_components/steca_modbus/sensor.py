"""Sensors: SunSpec (Modbus TCP), web API (pykoplenti) and regulation status.

Two independent read sources with separate intervals, either of which may be
absent (see __init__.py):

1. **SunSpec over Modbus TCP** - fast (10 s by default), straight from the
   inverter. See `modbus_reader.py` / `sunspec_models.py`.
2. **Web API (pykoplenti)** - slower (30 s by default), but carries all the
   statistics. See `kostal_api.py` / `api_sensors.py`.

Which entities are created and enabled is decided by `entity_plan.py` plus
`entity_scope.py` - this module only turns a planned entity into a real one.

State safety
------------
Home Assistant validates the state against `device_class` and, for enums,
against `options`. A state outside that contract raises a ValueError and the
entity dies. Every value therefore passes `_coerce_*` before it is reported:
enum states must be one of the declared options, numeric device classes must
be numbers, and anything else becomes None ("unknown") with the undecoded
value kept in the `raw_value` attribute so the case stays diagnosable.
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

from . import const, entity_plan
from .api_sensors import ApiSensorDef
from .combined_sensors import CombinedSensorDef
from .device import build_device_info
from .entity_names import (
    FALLBACK_REGISTER,
    NAME_APPLIED_LIMIT,
    NAME_AVAILABLE_IDS,
    NAME_REGULATION_STATUS,
    NAME_TARGET_EXPORT,
    TRACKER_SUFFIX,
)
from .modbus_reader import RAW_KEY
from .sunspec_models import SunSpecPoint

# Device-class strings that describe an instantaneous measurement.
_MEASUREMENT_DEVICE_CLASSES = {
    "power",
    "current",
    "voltage",
    "frequency",
    "temperature",
    "apparent_power",
    "reactive_power",
    "power_factor",
    "battery",
}
_TOTAL_INCREASING_DEVICE_CLASSES = {"energy"}

# Device classes whose state Home Assistant parses as a number. A string
# state on any of these raises at runtime, so it is coerced to None instead.
_NUMERIC_DEVICE_CLASSES = _MEASUREMENT_DEVICE_CLASSES | _TOTAL_INCREASING_DEVICE_CLASSES


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Set up the sensor platform for one config entry."""
    runtime = hass.data[const.DOMAIN][entry.entry_id]

    entities: list[SensorEntity] = []
    for planned, enabled in entity_plan.for_platform(
        runtime, entity_plan.PLATFORM_SENSOR
    ):
        entity = _build(runtime, entry, planned, enabled)
        if entity is not None:
            entities.append(entity)

    runtime.report_unique_ids(
        entity_plan.PLATFORM_SENSOR, {unique_id_of(e) for e in entities}
    )
    async_add_entities(entities)


def unique_id_of(entity) -> str | None:
    """Read an entity's unique_id without depending on the Entity property."""
    return getattr(entity, "_attr_unique_id", None)


def _build(runtime, entry: ConfigEntry, planned, enabled: bool) -> SensorEntity | None:
    """Turn one planned entity into a sensor instance."""
    if planned.kind == entity_plan.KIND_COMBINED:
        return CombinedSensor(
            runtime,
            entry,
            planned.definition,
            planned.extra["has_sunspec"],
            planned.extra["has_api"],
            enabled=enabled,
        )
    if planned.kind == entity_plan.KIND_API:
        return ApiSensor(runtime, entry, planned.definition, enabled=enabled)
    if planned.kind == entity_plan.KIND_SUNSPEC:
        return SunSpecPointSensor(
            runtime,
            entry,
            planned.extra["model_id"],
            planned.definition,
            diagnostic=planned.diagnostic,
            enabled=enabled,
        )
    if planned.kind == entity_plan.KIND_SUNSPEC_MPPT:
        return SunSpecMpptSensor(
            runtime,
            entry,
            planned.definition,
            planned.extra["module_index"],
            diagnostic=planned.diagnostic,
            enabled=enabled,
        )
    if planned.kind == entity_plan.KIND_CONTROL:
        factory = _CONTROL_SENSORS.get(planned.definition)
        return factory(runtime, entry, enabled) if factory else None
    return None


# ── Helpers ─────────────────────────────────────────────────────────────────


def _device_info(runtime, entry: ConfigEntry) -> DeviceInfo:
    coordinator = getattr(runtime, "coordinator", None)
    info = (coordinator.api.device_info if coordinator is not None else None) or {}
    sunspec = getattr(runtime, "sunspec_coordinator", None)
    common = sunspec.common_info if sunspec is not None else {}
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


def _state_class_for_point(point: SunSpecPoint):
    if point.symbols or point.device_class is None:
        return None
    if point.device_class in _MEASUREMENT_DEVICE_CLASSES:
        return SensorStateClass.MEASUREMENT
    if point.device_class in _TOTAL_INCREASING_DEVICE_CLASSES:
        return SensorStateClass.TOTAL_INCREASING
    return None


def _scale(value: Any, factor: float, precision: int) -> Any:
    """Apply factor and rounding; non-numbers pass through unchanged.

    With no decimal places the result is an int, so codes and counters
    show as "5053" rather than "5053.0".
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        scaled = float(value) * factor
    except (TypeError, ValueError):
        return value
    if precision <= 0:
        return round(scaled)
    return round(scaled, precision)


class _SafeStateMixin:
    """Guarantees the reported state matches device_class/options.

    Subclasses implement `_raw_state()`; `native_value` is what Home Assistant
    sees. Anything that would violate the entity's own contract - an enum
    value outside `options`, a string on a numeric device class, a
    non-numeric value on a numeric state class - becomes None. The rejected
    value is exposed through `state_problem` so the platform can put it in
    the `raw_value` attribute rather than silently dropping it.
    """

    def _raw_state(self) -> Any:
        raise NotImplementedError

    def _coerce(self, value: Any) -> tuple[Any, Any]:
        """Return `(state, rejected_value)`."""
        if value is None:
            return None, None

        device_class = getattr(self, "_attr_device_class", None)
        if device_class == SensorDeviceClass.ENUM:
            options = getattr(self, "_attr_options", None) or []
            return (value, None) if value in options else (None, value)

        needs_number = (
            str(device_class) in _NUMERIC_DEVICE_CLASSES
            or getattr(self, "_attr_state_class", None) is not None
        )
        if needs_number and isinstance(value, str):
            try:
                return float(value), None
            except ValueError:
                return None, value
        return value, None

    @property
    def native_value(self) -> Any:
        state, _rejected = self._coerce(self._raw_state())
        return state

    @property
    def state_problem(self) -> Any:
        """The value that had to be dropped, or None if the state was fine."""
        _state, rejected = self._coerce(self._raw_state())
        return rejected


# ── Base class with access to both coordinators ─────────────────────────────


class _StecaSensorBase(_SafeStateMixin, CoordinatorEntity, SensorEntity):
    """Attached to one coordinator, but able to read both.

    Combined sensors must react to updates from BOTH sources. CoordinatorEntity
    only knows one, so the second is registered as an extra listener in
    `async_added_to_hass()`.
    """

    _attr_has_entity_name = True

    def __init__(self, runtime, entry: ConfigEntry, primary) -> None:
        super().__init__(primary)
        self._runtime = runtime
        self._api_coordinator = getattr(runtime, "coordinator", None)
        self._sunspec_coordinator = getattr(runtime, "sunspec_coordinator", None)
        self._control = getattr(runtime, "control", None)
        self._attr_device_info = _device_info(runtime, entry)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        for source in (self._api_coordinator, self._sunspec_coordinator, self._control):
            if source is None or source is self.coordinator:
                continue
            add_listener = getattr(source, "async_add_listener", None)
            if add_listener is None:
                continue
            self.async_on_remove(add_listener(self.async_write_ha_state))

    # -- raw values of the two sources -----------------------------------

    def _api_raw(self, key: str | None) -> Any:
        if not key or self._api_coordinator is None:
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

    def _sunspec_undecoded(
        self, model_id: int, field: str, module_index: int | None = None
    ) -> Any:
        """Return the raw register value, before symbol and scale decoding."""
        if self._sunspec_coordinator is None:
            return None
        data = self._sunspec_coordinator.data or {}
        modell = data.get(model_id) or {}
        if module_index is not None:
            modules = modell.get("_modules") or []
            if module_index >= len(modules):
                return None
            modell = modules[module_index]
        return (modell.get(RAW_KEY) or {}).get(field)


# ── Combined sensor (Modbus takes precedence) ───────────────────────────────


class CombinedSensor(_StecaSensorBase):
    """One measurement from two sources - SunSpec first, web API as fallback."""

    def __init__(
        self,
        runtime,
        entry: ConfigEntry,
        definition: CombinedSensorDef,
        hat_sunspec: bool,
        hat_api: bool,
        *,
        enabled: bool | None = None,
    ) -> None:
        # The primary coordinator is the one whose source wins and exists.
        sunspec = getattr(runtime, "sunspec_coordinator", None)
        primary = (
            sunspec if hat_sunspec and sunspec is not None else runtime.coordinator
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
        self._attr_entity_registry_enabled_default = (
            definition.enabled_default if enabled is None else enabled
        )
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
        return _scale(roh, self._def.sunspec_factor, self._def.precision)

    @property
    def _wert_api(self) -> Any:
        if not self._hat_api:
            return None
        roh = self._api_raw(self._def.api_key)
        return _scale(roh, self._def.api_factor, self._def.precision)

    def _raw_state(self) -> Any:
        wert = self._wert_sunspec
        if wert is None:
            wert = self._wert_api
        return wert

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Both raw source values plus which one won."""
        wert_sunspec = self._wert_sunspec
        wert_api = self._wert_api

        if wert_sunspec is not None:
            source = f"SunSpec Modbus, model {self._def.sunspec_model}"
        elif wert_api is not None:
            source = f"Web API (pykoplenti), {self._def.api_key}"
        else:
            source = "no source available"

        attrs: dict[str, Any] = {
            "source": source,
            "priority": "Modbus/SunSpec",
            "value_modbus": wert_sunspec,
            "value_web_api": wert_api,
        }
        problem = self.state_problem
        if problem is not None:
            attrs["raw_value"] = problem
        return attrs


# ── Web-API-only sensor ─────────────────────────────────────────────────────


class ApiSensor(_StecaSensorBase):
    """Sensor for one web API process datum."""

    def __init__(
        self,
        runtime,
        entry: ConfigEntry,
        definition: ApiSensorDef,
        *,
        enabled: bool | None = None,
    ) -> None:
        super().__init__(runtime, entry, runtime.coordinator)
        self._def = definition
        self._attr_name = definition.name
        # The key contains "/" and ":" - normalise it for the unique_id.
        sichere_id = definition.key.replace("/", "_").replace(":", "_")
        self._attr_unique_id = f"{entry.entry_id}_api_{sichere_id}"
        self._attr_native_unit_of_measurement = definition.unit
        self._attr_device_class = _device_class(definition.device_class)
        self._attr_state_class = _state_class(definition.state_class)
        if definition.icon:
            self._attr_icon = definition.icon
        self._attr_entity_registry_enabled_default = (
            definition.enabled_default if enabled is None else enabled
        )
        if definition.diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    def _raw_state(self) -> Any:
        roh = self._api_raw(self._def.key)
        return _scale(roh, self._def.factor or 1.0, self._def.precision)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Which web API datum this sensor reads."""
        attrs: dict[str, Any] = {
            "source": "Web API (pykoplenti)",
            "process_datum": self._def.key,
        }
        problem = self.state_problem
        if problem is not None:
            attrs["raw_value"] = problem
        return attrs


# ── Regulation and diagnostic sensors ───────────────────────────────────────


class ModbusSetpointSensor(_StecaSensorBase):
    """Active inverter limit in percent.

    Register 40217 (WMaxLimPct) is write-only on this device - reading it
    answers with SERVER DEVICE FAILURE - so the value cannot come from
    Modbus. The web API does report the limit the inverter actually applies
    as `LimitEvuRel`, which is the authoritative number and also catches a
    limit set by something other than this integration.

    Falls back to the last value we wrote when the web API is not configured
    or has not delivered yet.
    """

    _attr_name = NAME_APPLIED_LIMIT
    _attr_native_unit_of_measurement = "%"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:transmission-tower-export"

    # Web API process datum carrying the applied relative feed-in limit.
    API_KEY = "LimitEvuRel"

    def __init__(self, runtime, entry: ConfigEntry, enabled: bool = True) -> None:
        super().__init__(runtime, entry, _primary_coordinator(runtime))
        self._attr_unique_id = f"{entry.entry_id}_modbus_setpoint"
        self._attr_entity_registry_enabled_default = enabled

    @property
    def _api_value(self) -> float | None:
        data = (self._api_coordinator.data or {}) if self._api_coordinator else {}
        value = data.get(self.API_KEY)
        if value is None:
            value = data.get(f"devices:local/{self.API_KEY}")
        try:
            return round(float(value), 1) if value is not None else None
        except (TypeError, ValueError):
            return None

    @property
    def _written_value(self) -> float | None:
        if self._control is None:
            return None
        return round(self._control.current_setpoint_pct, 1)

    def _raw_state(self) -> float | None:
        value = self._api_value
        return value if value is not None else self._written_value

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The last value written; register 40217 cannot be read back."""
        api_value = self._api_value
        return {
            "source": (
                f"Web-API ({self.API_KEY})"
                if api_value is not None
                else "last written value (register 40217 is write-only)"
            ),
            "value_web_api": api_value,
            "last_written": self._written_value,
        }


class TargetExportSensor(_StecaSensorBase):
    """Calculated feed-in target in watts."""

    _attr_name = NAME_TARGET_EXPORT
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, runtime, entry: ConfigEntry, enabled: bool = True) -> None:
        super().__init__(runtime, entry, _primary_coordinator(runtime))
        self._controller = runtime.controller
        self._attr_unique_id = f"{entry.entry_id}_target_export_w"
        self._attr_entity_registry_enabled_default = enabled

    def _raw_state(self) -> float:
        return round(self._controller.target_export_w, 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The inputs the target export is computed from."""
        return {
            "source": "calculated (Wp x threshold%)",
            "peak_power_wp": self._controller.config.peak_power_wp,
            "threshold_pct": self._controller.config.feedin_limit_percent,
        }


class RegulationStatusSensor(_StecaSensorBase):
    """Shows what the controller decided in its last cycle."""

    _attr_name = NAME_REGULATION_STATUS
    _attr_icon = "mdi:information-outline"

    def __init__(self, runtime, entry: ConfigEntry, enabled: bool = True) -> None:
        super().__init__(runtime, entry, _primary_coordinator(runtime))
        self._controller = runtime.controller
        self._attr_unique_id = f"{entry.entry_id}_regulation_status"
        self._attr_entity_registry_enabled_default = enabled

    def _raw_state(self) -> str:
        return self._controller.last_reason[:250]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why the controller did or did not write in the last cycle."""
        cfg = self._controller.config
        control = self._control
        writer = getattr(control, "writer", None) if control else None
        controller = self._controller

        attrs = {
            "source": "regulation (internal)",
            "grid_sensor": cfg.grid_sensor_entity_id,
            "sign_inverted": cfg.invert_grid_sign,
            "plant_power_wp": cfg.peak_power_wp,
            "threshold_pct": cfg.feedin_limit_percent,
            "target_export_w": round(controller.target_export_w, 1),
            "deadband_w": round(max(cfg.peak_power_wp * 0.012, cfg.deadband_w), 1),
            "gain": cfg.gain,
            "min_limit_pct": cfg.min_setpoint_percent,
            "regulation_active": control.regulation_enabled if control else None,
            # This is the last value we successfully WROTE, not a reading -
            # the register is write-only. If writes are failing it therefore
            # still shows the last value that actually got through.
            "current_limit_pct": control.current_setpoint_pct if control else None,
        }

        # Write-path health, so a failing curtailment is visible in the UI
        # instead of only in the log.
        attrs["consecutive_write_failures"] = getattr(controller, "write_failures", 0)
        attrs["write_possible"] = not getattr(controller, "write_blocked", False)
        if writer is not None:
            # Which registers are actually being written, and whether they
            # came from the device's own model chain or from the built-in
            # defaults. On an unfamiliar device that is the first thing worth
            # knowing when curtailment does not engage.
            attrs["limit_register"] = writer.limit_register
            attrs["enable_register"] = writer.enable_register
            attrs["registers_from_device"] = writer.addresses_discovered
        return attrs


class AvailableIdsSensor(_StecaSensorBase):
    """Diagnostics listing the process data IDs the device delivers.

    The state is the detected AC power source as "module/id". The attributes
    list every available ID module-qualified - exactly the spelling the
    options flow expects in the "AC power ID" field.
    """

    _attr_name = NAME_AVAILABLE_IDS
    _attr_icon = "mdi:format-list-bulleted"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, runtime, entry: ConfigEntry, enabled: bool = False) -> None:
        super().__init__(runtime, entry, runtime.coordinator)
        self._api = runtime.coordinator.api
        self._attr_unique_id = f"{entry.entry_id}_available_ids"
        self._attr_entity_registry_enabled_default = enabled

    def _raw_state(self) -> str:
        return self._api.ac_power_source or "not detected"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Every process data ID the device reports, by module."""
        ids = list(getattr(self._api, "available_ids", []) or [])
        by_module = dict(getattr(self._api, "available_by_module", {}) or {})
        sensor_defs = list(getattr(self._api, "sensor_defs", []) or [])
        reader = (
            self._sunspec_coordinator.reader
            if self._sunspec_coordinator is not None
            else None
        )
        sunspec_modelle = sorted(reader.models if reader is not None else [])
        # The full chain, including models this integration cannot decode.
        # A device reporting an unexpected model shows up here rather than
        # silently missing from the list above.
        sunspec_kette = sorted(getattr(reader, "chain", {}) or [])
        return {
            "source": "Web API (pykoplenti), all modules",
            "count": len(ids),
            "modules": {m: len(i) for m, i in sorted(by_module.items())},
            "api_sensors_created": len(sensor_defs),
            "sunspec_models_found": sunspec_modelle,
            "sunspec_chain": sunspec_kette,
            "sunspec_word_order": getattr(reader, "word_order", None),
            "sunspec_word_order_source": getattr(reader, "word_order_source", None),
            "entity_scope": getattr(self._runtime, "scope", None),
            "available_ids": ids,
            "ids_by_module": by_module,
            "hint": (
                "Pick the right id for AC active power and enter it under "
                "Settings > Devices & Services > Configure, field "
                "'AC power id' (notation 'module/id', "
                "e.g. 'devices:local:ac/P')."
            ),
        }


def _primary_coordinator(runtime):
    """Whichever coordinator exists - control sensors work with either."""
    return getattr(runtime, "coordinator", None) or runtime.sunspec_coordinator


_CONTROL_SENSORS = {
    "modbus_setpoint": ModbusSetpointSensor,
    "target_export_w": TargetExportSensor,
    "regulation_status": RegulationStatusSensor,
    "available_ids": AvailableIdsSensor,
}


# ── SunSpec-only entities ───────────────────────────────────────────────────


class SunSpecPointSensor(_StecaSensorBase):
    """Sensor for a SunSpec register field (models 1/103/120/160/802)."""

    def __init__(
        self,
        runtime,
        entry: ConfigEntry,
        model_id: int,
        point: SunSpecPoint,
        *,
        diagnostic: bool,
        enabled: bool,
    ) -> None:
        super().__init__(runtime, entry, runtime.sunspec_coordinator)
        self._model_id = model_id
        self._point = point
        # Scale-factor and padding points have no display name; in the
        # verbose scope they still become entities, so fall back to the
        # register key rather than producing a nameless entity.
        self._attr_name = point.name or FALLBACK_REGISTER.format(key=point.key)
        self._attr_unique_id = f"{entry.entry_id}_sunspec_{model_id}_{point.key}"
        self._attr_native_unit_of_measurement = point.unit
        self._attr_device_class = _device_class(point.device_class, point.symbols)
        self._attr_state_class = _state_class_for_point(point)
        if point.symbols:
            self._attr_options = sorted(set(point.symbols.values()))
        self._attr_entity_registry_enabled_default = enabled
        if diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    def _raw_state(self) -> Any:
        return self._sunspec_raw(self._model_id, self._point.key)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Which SunSpec model and field back this sensor."""
        attrs: dict[str, Any] = {
            "source": f"SunSpec Modbus, model {self._model_id}",
            "description": self._point.description,
        }
        # For enums the decoder already dropped unmapped values; expose the
        # register content so an unknown code can still be identified.
        if self._point.symbols and self._raw_state() is None:
            undecoded = self._sunspec_undecoded(self._model_id, self._point.key)
            if undecoded is not None:
                attrs["raw_value"] = undecoded
        problem = self.state_problem
        if problem is not None:
            attrs["raw_value"] = problem
        return attrs


class SunSpecMpptSensor(_StecaSensorBase):
    """Sensor for a field in the repeating block of model 160 (MPPT)."""

    def __init__(
        self,
        runtime,
        entry: ConfigEntry,
        point: SunSpecPoint,
        module_index: int,
        *,
        diagnostic: bool | None = None,
        enabled: bool | None = None,
    ) -> None:
        super().__init__(runtime, entry, runtime.sunspec_coordinator)
        self._point = point
        self._module_index = module_index
        name = point.name or f"Register {point.key}"
        self._attr_name = TRACKER_SUFFIX.format(name=name, index=module_index + 1)
        self._attr_unique_id = (
            f"{entry.entry_id}_sunspec_160_{module_index}_{point.key}"
        )
        self._attr_native_unit_of_measurement = point.unit
        self._attr_device_class = _device_class(point.device_class, point.symbols)
        self._attr_state_class = _state_class_for_point(point)
        if point.symbols:
            self._attr_options = sorted(set(point.symbols.values()))
        self._attr_entity_registry_enabled_default = (
            point.enabled_default if enabled is None else enabled
        )
        is_diagnostic = point.diagnostic if diagnostic is None else diagnostic
        if is_diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC

    def _raw_state(self) -> Any:
        return self._sunspec_raw(160, self._point.key, self._module_index)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Which MPPT tracker of model 160 this sensor reads."""
        attrs: dict[str, Any] = {
            "source": "SunSpec Modbus, model 160 (MPPT)",
            "description": self._point.description,
        }
        if self._point.symbols and self._raw_state() is None:
            undecoded = self._sunspec_undecoded(
                160, self._point.key, self._module_index
            )
            if undecoded is not None:
                attrs["raw_value"] = undecoded
        problem = self.state_problem
        if problem is not None:
            attrs["raw_value"] = problem
        return attrs
