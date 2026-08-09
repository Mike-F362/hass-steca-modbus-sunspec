"""Shared test setup.

Stubs out Home Assistant and pykoplenti so the integration can be imported as
a real package (including relative imports) without a Home Assistant install.
"""

from collections.abc import Callable
from pathlib import Path
import sys
import types
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _mod(name, package=False):
    m = types.ModuleType(name)
    if package:
        # Without __path__, sub-imports such as
        # "homeassistant.helpers.entity" fail with
        # "'homeassistant.helpers' is not a package".
        m.__path__ = []
    sys.modules[name] = m
    return m


def _install_homeassistant_stubs():
    # Deliberately NOT "already present -> do nothing". If a real Home
    # Assistant is installed (for example because
    # pytest-homeassistant-custom-component was auto-loaded as a pytest plugin
    # and imported HA), the tests would run against that installation. This
    # suite must not do that: it is hermetic and independent of the HA version.
    #
    # So any existing homeassistant modules are discarded and replaced by the
    # stubs. tests_integration/ is the suite that runs against a real Home
    # Assistant - it is executed separately.
    for name in [
        m for m in sys.modules if m == "homeassistant" or m.startswith("homeassistant.")
    ]:
        del sys.modules[name]

    _mod("homeassistant", package=True)

    core = _mod("homeassistant.core")

    class HomeAssistant:
        pass

    class ServiceCall:
        pass

    core.HomeAssistant = HomeAssistant
    core.ServiceCall = ServiceCall
    core.callback = lambda fn: fn
    # Home Assistant's alias for an unsubscribe callable.
    core.CALLBACK_TYPE = Callable[[], None]
    core.Event = object
    core.EventStateChangedData = object

    const = _mod("homeassistant.const")

    class Platform:
        SENSOR = "sensor"
        NUMBER = "number"
        SWITCH = "switch"
        BUTTON = "button"

    class _Unit(str):
        pass

    class UnitOfPower:
        WATT = "W"

    class UnitOfEnergy:
        WATT_HOUR = "Wh"

    class UnitOfFrequency:
        HERTZ = "Hz"

    class UnitOfTemperature:
        CELSIUS = "°C"

    const.Platform = Platform
    const.UnitOfPower = UnitOfPower
    const.UnitOfEnergy = UnitOfEnergy
    const.UnitOfFrequency = UnitOfFrequency
    const.UnitOfTemperature = UnitOfTemperature
    const.CONF_HOST = "host"
    const.CONF_PORT = "port"
    const.CONF_NAME = "name"

    ce = _mod("homeassistant.config_entries")

    class ConfigEntry:
        def __init__(self):
            self.data = {}
            self.options = {}
            self.entry_id = "test_entry"
            self.title = "Test"

    class ConfigFlow:
        def __init_subclass__(cls, **kwargs):
            pass

    class OptionsFlow:
        pass

    ce.ConfigEntry = ConfigEntry
    ce.ConfigFlow = ConfigFlow
    ce.OptionsFlow = OptionsFlow

    _mod("homeassistant.helpers", package=True)

    entity = _mod("homeassistant.helpers.entity")

    class EntityCategory:
        DIAGNOSTIC = "diagnostic"
        CONFIG = "config"

    entity.EntityCategory = EntityCategory
    const.EntityCategory = EntityCategory

    event = _mod("homeassistant.helpers.event")
    event.async_track_state_change_event = lambda *a, **k: lambda: None
    event.async_track_time_interval = lambda *a, **k: lambda: None

    exc = _mod("homeassistant.exceptions")

    class HomeAssistantError(Exception):
        pass

    class ConfigEntryNotReady(HomeAssistantError):
        pass

    exc.HomeAssistantError = HomeAssistantError
    exc.ConfigEntryNotReady = ConfigEntryNotReady

    # entity_registry is only used for pruning stale entities; the unit
    # tests never touch a real registry.
    er = _mod("homeassistant.helpers.entity_registry")
    er.async_get = lambda hass: None
    er.async_entries_for_config_entry = lambda registry, entry_id: []

    uc = _mod("homeassistant.helpers.update_coordinator")

    class DataUpdateCoordinator:
        def __init__(self, *a, **k):
            self.data = {}
            self._listeners = []

        def __class_getitem__(cls, item):
            return cls

        async def async_config_entry_first_refresh(self):
            pass

        async def async_request_refresh(self):
            pass

        def async_add_listener(self, update_callback, context=None):
            """As in HA: returns a callable that unsubscribes.

            Combined sensors use this to attach to the *second* coordinator so
            they also react to its updates (see
            sensor._StecaSensorBase.async_added_to_hass).
            """
            self._listeners.append(update_callback)

            def remove_listener():
                if update_callback in self._listeners:
                    self._listeners.remove(update_callback)

            return remove_listener

    class CoordinatorEntity:
        def __init__(self, coordinator):
            self.coordinator = coordinator
            self._on_remove = []

        @property
        def available(self):
            return True

        def async_write_ha_state(self):
            pass

        def async_on_remove(self, func):
            self._on_remove.append(func)

        async def async_added_to_hass(self):
            pass

    class UpdateFailed(Exception):
        pass

    uc.DataUpdateCoordinator = DataUpdateCoordinator
    uc.CoordinatorEntity = CoordinatorEntity
    uc.UpdateFailed = UpdateFailed

    dr = _mod("homeassistant.helpers.device_registry")
    dr.DeviceInfo = lambda **kw: dict(kw)

    ep = _mod("homeassistant.helpers.entity_platform")
    ep.AddEntitiesCallback = object

    rs = _mod("homeassistant.helpers.restore_state")

    class RestoreEntity:
        async def async_added_to_hass(self):
            pass

        async def async_get_last_state(self):
            return None

    rs.RestoreEntity = RestoreEntity

    sel = _mod("homeassistant.helpers.selector")
    sel.EntitySelector = lambda *a, **k: str
    sel.EntitySelectorConfig = lambda **k: k
    sel.SelectSelector = lambda *a, **k: str
    sel.SelectSelectorConfig = lambda **k: k

    class SelectSelectorMode:
        DROPDOWN = "dropdown"
        LIST = "list"

    sel.SelectSelectorMode = SelectSelectorMode

    # Entity platforms
    _mod("homeassistant.components", package=True)
    sensor = _mod("homeassistant.components.sensor")

    class SensorEntity:
        _attr_has_entity_name = False

    class SensorEntityDescription:
        def __init__(self, key, **kw):
            self.key = key
            for k, v in kw.items():
                setattr(self, k, v)

    class SensorDeviceClass(str):
        POWER = "power"
        ENERGY = "energy"
        TEMPERATURE = "temperature"
        FREQUENCY = "frequency"
        CURRENT = "current"
        VOLTAGE = "voltage"
        APPARENT_POWER = "apparent_power"
        REACTIVE_POWER = "reactive_power"
        POWER_FACTOR = "power_factor"
        BATTERY = "battery"
        ENUM = "enum"

        # sensor.py calls SensorDeviceClass(<string>) and expects a
        # ValueError for unknown values (like a real enum would raise).
        _ALLOWED = {
            "power",
            "energy",
            "temperature",
            "frequency",
            "current",
            "voltage",
            "apparent_power",
            "reactive_power",
            "power_factor",
            "battery",
            "enum",
        }

        def __new__(cls, value):
            if value not in cls._ALLOWED:
                raise ValueError(f"unknown device_class: {value}")
            return str.__new__(cls, value)

    class SensorStateClass(str):
        MEASUREMENT = "measurement"
        TOTAL_INCREASING = "total_increasing"
        TOTAL = "total"

        # sensor.py calls SensorStateClass(<string>) and expects a
        # ValueError for unknown values (like a real enum would raise).
        _ALLOWED = {"measurement", "total_increasing", "total"}

        def __new__(cls, value):
            if value not in cls._ALLOWED:
                raise ValueError(f"unknown state_class: {value}")
            return str.__new__(cls, value)

    sensor.SensorEntity = SensorEntity
    sensor.SensorEntityDescription = SensorEntityDescription
    sensor.SensorDeviceClass = SensorDeviceClass
    sensor.SensorStateClass = SensorStateClass

    number = _mod("homeassistant.components.number")

    class NumberEntity:
        pass

    class NumberMode:
        BOX = "box"
        SLIDER = "slider"

    number.NumberEntity = NumberEntity
    number.NumberMode = NumberMode

    switch = _mod("homeassistant.components.switch")

    class SwitchEntity:
        pass

    switch.SwitchEntity = SwitchEntity

    button = _mod("homeassistant.components.button")

    class ButtonEntity:
        pass

    button.ButtonEntity = ButtonEntity


def _install_pykoplenti_stub():
    if "pykoplenti" in sys.modules:
        return
    pk = _mod("pykoplenti")
    pk.ApiClient = MagicMock()
    pk.ApiException = type("ApiException", (Exception,), {})


def _install_voluptuous_stub():
    """Minimal voluptuous replacement so config_flow stays importable."""
    try:
        import voluptuous  # noqa: F401

        return
    except ImportError:
        pass

    vol = _mod("voluptuous")

    class Schema:
        def __init__(self, schema, **kw):
            self.schema = schema

        def __call__(self, data):
            return data

    class _Marker:
        def __init__(self, key, default=None, description=None):
            self.key = key
            self.default = default

        def __hash__(self):
            return hash(self.key)

        def __eq__(self, other):
            return self.key == getattr(other, "key", other)

    vol.Schema = Schema
    vol.Required = _Marker
    vol.Optional = _Marker
    vol.All = lambda *a, **k: lambda v: v
    vol.Range = lambda **k: lambda v: v
    vol.Coerce = lambda t: lambda v: t(v)
    vol.In = lambda container: lambda v: v
    vol.Invalid = type("Invalid", (Exception,), {})


_install_homeassistant_stubs()
_install_pykoplenti_stub()
_install_voluptuous_stub()
