"""Setup for real Home Assistant integration tests.

Uses pytest-homeassistant-custom-component: boots a real in-memory HA
instance, loads the integration through the regular config flow and checks
that entities are created correctly.

Run with:
    python -m venv .venv-ha
    .venv-ha/bin/pip install -r requirements-test-ha.txt
    .venv-ha/bin/pytest tests_integration/ -v
"""

from pathlib import Path
import sys
from unittest.mock import AsyncMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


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

if _SKIP_REASON:
    # Skip collection entirely - otherwise every test fails with misleading
    # follow-up errors that look like defects in the integration.
    collect_ignore_glob = ["test_*.py"]

    def pytest_report_header(config):
        return f"tests_integration/ SKIPPED: {_SKIP_REASON}"


def _link_component_into_phcc():
    """Link the integration into PHCC's test config directory.

    pytest-homeassistant-custom-component benutzt ein eigenes
    `testing_config/custom_components/`-Verzeichnis als HA-Config-Dir.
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
    """Erlaubt HA, custom_components/ zu laden."""
    yield


@pytest.fixture
def mock_api():
    """Replace the pykoplenti web API with a fake carrying realistic values."""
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
        # Module-qualified, the way the real device reports it (see the
        # diagnostics): AC power lives in devices:local:ac.
        instance.available_ids = [
            "devices:local/Dc_P",
            "devices:local/Grid_P",
            "devices:local/LimitEvuAbs",
            "devices:local/LimitEvuRel",
            "devices:local:ac/InvOut_P",
            "devices:local:ac/P",
        ]
        instance.available_by_module = {
            "devices:local": ["Dc_P", "Grid_P", "LimitEvuAbs", "LimitEvuRel"],
            "devices:local:ac": ["InvOut_P", "P"],
        }
        instance._ac_power_module = "devices:local:ac"
        instance._ac_power_id = "P"
        instance.ac_power_source = "devices:local:ac/P"

        # Sensor catalogue, filtered to what this fake device reports
        from custom_components.steca_modbus.api_sensors import matching_definitions

        instance.sensor_defs = matching_definitions(instance.available_by_module)

        instance.async_connect = AsyncMock()
        instance.async_test = AsyncMock(
            return_value={
                "device_info": instance.device_info,
                "nominal_power_w": 7000.0,
                "ac_power_id": "devices:local:ac/P",
                "available_ids": instance.available_ids,
            }
        )
        instance.async_close = AsyncMock()
        instance.async_get_data = AsyncMock(
            return_value={
                "ac_power": 3200.0,
                "LimitEvuAbs": 7049.0,
                "LimitEvuRel": 100.0,
                "Grid_P": -1100.0,
                "Dc_P": 3400.0,
                "ErrMc": 0,
            }
        )
        yield instance


@pytest.fixture
def mock_writer():
    """Replace the Modbus writer so no real hardware is required."""
    with patch(
        "custom_components.steca_modbus.ModbusWriter", autospec=True
    ) as mock_cls:
        instance = mock_cls.return_value
        instance.set_limit = AsyncMock()
        instance.disable = AsyncMock()
        instance.async_test = AsyncMock()
        instance.async_close = AsyncMock()
        yield instance


@pytest.fixture(autouse=True)
def mock_sunspec_reader():
    """Replace the SunSpec Modbus reader.

    Autouse, because `async_setup_entry` always starts the register scan.
    Without a
    mock every integration test would run into real TCP timeouts (the scan
    is fault tolerant, but slow).

    The fake reports the models found on the real device and provides an AC
    power value for model 103.
    """
    with patch(
        "custom_components.steca_modbus.SunSpecReader", autospec=True
    ) as mock_cls:
        instance = mock_cls.return_value
        instance.models = {}
        instance.async_discover = AsyncMock(return_value={})
        instance.async_read_all = AsyncMock(return_value={})
        instance.async_close = AsyncMock()
        yield instance


@pytest.fixture
def mock_sunspec_reader_mit_modellen(mock_sunspec_reader):
    """Variant that reports the models found on the real device."""
    from custom_components.steca_modbus.modbus_reader import ModelLocation

    models = {
        1: ModelLocation(1, 40004, 66),
        103: ModelLocation(103, 40072, 50),
        120: ModelLocation(120, 40186, 26),
        160: ModelLocation(160, 40240, 68),
        802: ModelLocation(802, 40310, 62),
    }
    mock_sunspec_reader.models = models
    mock_sunspec_reader.async_discover = AsyncMock(return_value=models)
    mock_sunspec_reader.async_read_all = AsyncMock(
        return_value={
            1: {
                "Mn": "Steca",
                "Md": "coolcept-flex 7013",
                "Vr": "01.29",
                "SN": "SN12345",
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
    return {
        "name": "Steca Test",
        "host": "192.0.2.10",
        "port": 1502,
        "unit_id": 71,
        "password": "geheim",
        "scan_interval": 10,
        "grid_sensor_entity_id": "sensor.batteryflex_net_power",
        "invert_grid_sign": True,
        "peak_power_wp": 7000.0,
        "feedin_limit_percent": 70.0,
        "deadband_w": 50.0,
        "gain": 1.0,
        "min_setpoint_percent": 0,
        "control_interval": 10,
        "api_scan_interval": 30,
    }
