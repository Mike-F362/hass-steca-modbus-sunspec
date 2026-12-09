"""Setup for real Home Assistant integration tests.

Uses pytest-homeassistant-custom-component: boots a real in-memory HA
instance, sets up a config entry and checks that entities are created
correctly. The device side (web API, Modbus writer, SunSpec reader) is
replaced by fakes, so no inverter is needed.

Run with:
    python -m venv .venv-ha
    .venv-ha/bin/pip install -r requirements-test-ha.txt
    cd tests_integration && ../.venv-ha/bin/pytest -v
"""

from collections.abc import Awaitable, Callable
import os
from pathlib import Path
import sys
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DOMAIN = "steca_modbus"
ENTRY_TITLE = "Steca Test"
GRID_SENSOR = "sensor.grid_net_power"


def _ha_too_old() -> str | None:
    """Check whether the installed HA test version is too old.

    The integration uses `DeviceInfo` from `homeassistant.helpers.
    device_registry` (moved there in HA 2023.8) and its `serial_number`
    field. On older HA versions EVERY platform fails with
    "Platform not found: cannot import name 'DeviceInfo'", which looks like
    a bug in the integration but is only an outdated test environment.

    Typical cause: Python < 3.12. Newer Home Assistant versions can only be
    installed there; on Python 3.10 pip stops at HA 2023.7.3.

    Returns the reason, or None if everything is fine.
    """
    try:
        from homeassistant.const import __version__ as ha_version
    except ImportError:
        return "Home Assistant is not installed - see requirements-test-ha.txt."

    py = f"{sys.version_info.major}.{sys.version_info.minor}"

    try:
        from homeassistant.helpers.device_registry import DeviceInfo
    except ImportError:
        return (
            f"Home Assistant {ha_version} is too old (DeviceInfo is not yet "
            f"in helpers.device_registry, moved there in HA 2023.8). "
            f"Please use Python >= 3.12 and a current Home Assistant - "
            f"on Python {py} pip installs at most HA 2023.7.3. "
            f"The unit tests under tests/ run independently of this."
        )

    if "serial_number" not in getattr(DeviceInfo, "__annotations__", {}):
        return (
            f"Home Assistant {ha_version} does not know "
            f"DeviceInfo.serial_number yet. Please use a current Home "
            f"Assistant (Python >= 3.12)."
        )

    return None


_SKIP_REASON = _ha_too_old()

if _SKIP_REASON and os.environ.get("CI"):
    # A skipped suite would pass silently in CI; fail loudly instead.
    raise pytest.UsageError(f"tests_integration/ cannot run: {_SKIP_REASON}")

if _SKIP_REASON:
    # Skip collection entirely - otherwise every test fails with misleading
    # follow-up errors that look like defects in the integration.
    collect_ignore_glob = ["test_*.py"]

    def pytest_report_header(config):
        return f"tests_integration/ SKIPPED: {_SKIP_REASON}"


def _link_component_into_phcc():
    """Link the integration into PHCC's test config directory.

    pytest-homeassistant-custom-component uses its own
    `testing_config/custom_components/` directory as the HA config dir.
    HA only finds our integration once it is linked in there.
    """
    import pytest_homeassistant_custom_component as phcc

    target_dir = Path(phcc.__file__).parent / "testing_config" / "custom_components"
    target_dir.mkdir(parents=True, exist_ok=True)
    link = target_dir / "steca_modbus"
    source = ROOT / "custom_components" / "steca_modbus"
    if link.is_symlink() or link.exists():
        return
    link.symlink_to(source, target_is_directory=True)


_link_component_into_phcc()

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Allow HA to load custom_components/."""
    yield


# Process data the fake device advertises, by module. Module-qualified the
# way the real device reports it (see the diagnostics): AC power lives in
# devices:local:ac, the error code in scb:event.
FAKE_PROCESS_DATA = {
    "devices:local": ["Dc_P", "Grid_P", "LimitEvuAbs", "LimitEvuRel"],
    "devices:local:ac": ["InvOut_P", "P"],
    "scb:event": ["ErrMc"],
}

# Bare keys `KostalApiReader.async_get_data` repeats next to the qualified
# ones; the controller and the applied-limit sensor read those.
_BARE_KEYS = {
    "Dc_P": "devices:local/Dc_P",
    "Grid_P": "devices:local/Grid_P",
    "LimitEvuAbs": "devices:local/LimitEvuAbs",
    "LimitEvuRel": "devices:local/LimitEvuRel",
    "ac_power": "devices:local:ac/P",
    "ErrMc": "scb:event/ErrMc",
}


def _fake_api_data(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """One web API poll result, shaped like `KostalApiReader.async_get_data`.

    `overrides` replaces single module-qualified values; the bare duplicates
    follow automatically.
    """
    qualified: dict[str, Any] = {
        "devices:local/Dc_P": 3400.0,
        "devices:local/Grid_P": -1100.0,
        "devices:local/LimitEvuAbs": 7049.0,
        "devices:local/LimitEvuRel": 100.0,
        "devices:local:ac/InvOut_P": 3150.0,
        "devices:local:ac/P": 3200.0,
        "scb:event/ErrMc": 0,
        **(overrides or {}),
    }
    bare = {bare: qualified[key] for bare, key in _BARE_KEYS.items()}
    return {**qualified, **bare}


@pytest.fixture
def fake_api_data() -> Callable[..., dict[str, Any]]:
    """Return the builder for web API poll results (see `_fake_api_data`)."""
    return _fake_api_data


@pytest.fixture
def mock_api():
    """Replace the pykoplenti web API with a fake carrying realistic values."""
    from custom_components.steca_modbus.api_sensors import matching_definitions

    with patch(
        "custom_components.steca_modbus.KostalApiReader", autospec=True
    ) as mock_cls:
        instance = mock_cls.return_value
        instance.device_info = {
            "hostname": "steca-test",
            "sw_version": "01.29",
            "api_version": "0.2.0",
        }
        instance.nominal_power_w = 7000.0
        instance.available_by_module = FAKE_PROCESS_DATA
        instance.available_ids = [
            f"{module}/{data_id}"
            for module, ids in FAKE_PROCESS_DATA.items()
            for data_id in ids
        ]
        instance.known_ids = list(instance.available_ids)
        instance.ac_power_source = "devices:local:ac/P"
        # Sensor catalogue, filtered to what this fake device reports
        instance.sensor_defs = matching_definitions(FAKE_PROCESS_DATA)

        instance.async_connect = AsyncMock()
        instance.async_close = AsyncMock()
        instance.async_get_data = AsyncMock(return_value=_fake_api_data())
        yield instance


@pytest.fixture
def mock_writer():
    """Replace the Modbus writer so no real hardware is required."""
    with patch(
        "custom_components.steca_modbus.ModbusWriter", autospec=True
    ) as mock_cls:
        instance = mock_cls.return_value
        instance.limit_register = 40217
        instance.enable_register = 40221
        instance.addresses_discovered = False
        instance.set_limit = AsyncMock()
        instance.disable = AsyncMock()
        instance.async_test = AsyncMock()
        instance.async_close = AsyncMock()
        yield instance


@pytest.fixture(autouse=True)
def mock_sunspec_reader():
    """Replace the SunSpec Modbus reader with one that finds no model.

    Autouse, because `async_setup_entry` always starts the register scan.
    Without a mock every integration test would run into real TCP timeouts
    (the scan is fault tolerant, but slow).
    """
    with patch(
        "custom_components.steca_modbus.SunSpecReader", autospec=True
    ) as mock_cls:
        instance = mock_cls.return_value
        instance.models = {}
        instance.chain = {}
        instance.word_order = "abcd"
        instance.word_order_source = "default"
        instance.async_discover = AsyncMock(return_value={})
        instance.async_read_all = AsyncMock(return_value={})
        instance.async_close = AsyncMock()
        yield instance


@pytest.fixture
def mock_sunspec_reader_with_models(mock_sunspec_reader):
    """Variant that reports the models found on the real device.

    It also provides an AC power value for model 103.
    """
    from custom_components.steca_modbus.modbus_reader import ModelLocation

    models = {
        1: ModelLocation(1, 40004, 66),
        103: ModelLocation(103, 40072, 50),
        120: ModelLocation(120, 40186, 26),
        160: ModelLocation(160, 40240, 68),
        802: ModelLocation(802, 40310, 62),
    }
    mock_sunspec_reader.models = models
    mock_sunspec_reader.chain = dict(models)
    mock_sunspec_reader.async_discover = AsyncMock(return_value=models)
    mock_sunspec_reader.async_read_all = AsyncMock(
        return_value={
            1: {
                "Mn": "Steca",
                "Md": "coolcept-flex 7013",
                "Vr": "01.29",
                "SN": "SN_TEST_0001",
                "DA": 71,
            },
            103: {"W": 2288, "PhVphA": 231.6, "Hz": 50.01, "St": "MPPT"},
            120: {"WRtg": 7000},
            160: {"N": 2, "_modules": [{"DCV": 380.0}, {"DCV": 375.0}]},
            802: {"SoC": None},
        }
    )
    return mock_sunspec_reader


@pytest.fixture
def config_data():
    """Config entry data as the config flow (schema version 2) stores it."""
    return {
        "name": ENTRY_TITLE,
        "host": "192.0.2.10",
        "port": 1502,
        "unit_id": 71,
        "password": "test-password",
        "use_modbus": True,
        "use_web_api": True,
        "entity_scope": "all",
        "scan_interval": 10,
        "grid_sensor_entity_id": GRID_SENSOR,
        "invert_grid_sign": True,
        "peak_power_wp": 7000.0,
        "feedin_limit_percent": 70.0,
        "deadband_w": 50.0,
        "gain": 1.0,
        "min_setpoint_percent": 0,
        "control_interval": 10,
        "api_scan_interval": 30,
    }


SetupIntegration = Callable[..., Awaitable[Any]]


@pytest.fixture
def setup_integration(hass) -> SetupIntegration:
    """Return a coroutine that adds a config entry and sets it up.

    The grid sensor is created first, because the feed-in controller reads it
    on start. The entry carries the current config flow schema version -
    there is no migration from older versions.
    """
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.steca_modbus.config_flow import StecaConfigFlow

    async def _setup(data: dict[str, Any], grid_value: str = "-1000"):
        entry = MockConfigEntry(
            domain=DOMAIN,
            data=data,
            title=ENTRY_TITLE,
            version=StecaConfigFlow.VERSION,
        )
        entry.add_to_hass(hass)
        hass.states.async_set(GRID_SENSOR, grid_value)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return _setup


@pytest.fixture
def entity_id_for(hass) -> Callable[[Any, str, str], str | None]:
    """Return a lookup from (entry, platform, unique_id suffix) to entity_id.

    Every unique_id of this integration is "<entry_id>_<suffix>". Looking
    entities up that way keeps the tests independent of display names.
    """
    from homeassistant.helpers import entity_registry as er

    def _lookup(entry, platform: str, suffix: str) -> str | None:
        return er.async_get(hass).async_get_entity_id(
            platform, DOMAIN, f"{entry.entry_id}_{suffix}"
        )

    return _lookup
