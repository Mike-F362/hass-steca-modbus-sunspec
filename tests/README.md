# Tests

Two separate test levels:

| Level | Directory | Needs HA? | Runtime |
|---|---|---|---|
| Unit tests | `tests/` | no (HA is stubbed) | ~0.3 s |
| Integration tests | `tests_integration/` | yes (real HA instance) | ~1.5 s |

## Unit tests (fast, without HA)

```bash
pip install -r requirements-test.txt
pytest            # testpaths = tests (see pytest.ini)
```

| File | What it covers |
|---|---|
| `test_regulation_math.py` | Pure control maths: signs, deadband, clamping, convergence, freedom from oscillation, division by zero |
| `test_modbus_writer.py` | Write sequence 40221 → 40217, enable/disable, value range, error handling |
| `test_feedin_controller.py` | Controller wiring: reading the sensor, throttling, fault tolerance, threshold changes |
| `test_kostal_api.py` | Web API wrapper: **module-qualified** ID discovery, override, rated active power, fetching the whole sensor catalogue |
| `test_sunspec.py` | SunSpec register decoding: scale factors, NaN sentinels, repeating blocks (model 160), strings |
| `test_sensor_ac_power.py` | Combined sensors: **Modbus priority**, web API fallback, unit normalisation, MPPT trackers |
| `test_api_sensors.py` | Sensor catalogue: uniqueness, valid device/state class, coverage of the real device, size of the core set |
| `test_imports.py` | All modules importable; SunSpec model definitions internally consistent |

The `REAL_PROCESS_DATA` fixture in `test_kostal_api.py` is the **complete,
real module structure of the device**, taken from the diagnostics of the
official Kostal integration. `test_api_sensors.py` imports it so catalogue
changes are checked against the real device immediately.

`tests/__init__.py` exists for one reason: pytest-homeassistant-custom-component
installs a top-level `tests` package into site-packages. Without an
`__init__.py` this directory is only a namespace package, which loses against
that one, and the cross-module imports fail with a misleading
"No module named 'tests.test_kostal_api'".

### Why the suite stubs Home Assistant

`tests/conftest.py` installs stubs for `homeassistant.*` and **deliberately
removes an already imported real Home Assistant** from `sys.modules`. This
keeps the suite independent of the installed HA version. To stop that from
colliding with `pytest-homeassistant-custom-component` (which registers
itself automatically as a plugin named `homeassistant` and brings autouse
fixtures along), the root `pytest.ini` disables that plugin via
`addopts = -p no:homeassistant`.

## Integration tests (real Home Assistant instance)

Uses `pytest-homeassistant-custom-component`: boots HA in memory, loads the
integration through the regular config entry mechanism, and checks the entity
registry, the device registry and real service calls. The web API and Modbus
are mocked - no hardware required.

**Start from inside the `tests_integration/` directory** so its own
`pytest.ini` applies (the root `pytest.ini` would disable the required
plugin):

```bash
python -m venv .venv-ha
.venv-ha/bin/pip install -r requirements-test-ha.txt
cd tests_integration && ../.venv-ha/bin/pytest -v
```

> **Python >= 3.12 required.** The integration uses `DeviceInfo` from
> `homeassistant.helpers.device_registry` (moved there in HA 2023.8) and
> `DeviceInfo.serial_number`. On Python 3.10 pip installs at most HA 2023.7.3
> - in that case `tests_integration/conftest.py` skips the suite with a clear
> message instead of producing dozens of misleading "Platform not found"
> errors. CI runs the suite on Python 3.14, which current Home Assistant
> needs, and fails there instead of skipping (`CI` set in the environment).

| File | What it covers |
|---|---|
| `test_setup.py` | Setup/unload, entity and device registry, sensor values from the web API, inverter starts at 100 %, SunSpec sensors, AC fallback |
| `test_regulation.py` | Real service calls: `number.set_value`, `switch.turn_off`; curtailment, deadband, regulation status sensor |
| `test_switch_restore.py` | The regulation switch survives Modbus errors during restore and when switching off |

The helper in `tests_integration/conftest.py` links the integration into
PHCC's test config directory automatically - no manual step needed. The
`SunSpecReader` is mocked there via an autouse fixture, otherwise every test
would run into real Modbus timeouts.

## Regression tests for reported bugs

- **"Division by zero" when changing the curtailment limit**
  `test_zero_peak_power_raises_regulation_error`,
  `test_peak_power_null_wirft_keine_exception`,
  `test_schwelle_aendern_mit_peak_null_kein_absturz` (E2E)
- **"Curtailment does not engage"**
  `test_regelung_konvergiert` and `test_regelung_schwingt_nicht` simulate
  40-50 control cycles of a PV plant; `test_drosselt_bei_ueberschreitung`
  (E2E) checks the whole path down to the Modbus write
- **Silent sensor failure**
  `test_kein_absturz_bei_fehlendem_sensor`,
  `test_regelungsstatus_bei_unavailable_sensor` (E2E)
- **0 % must stay allowed** (complete curtailment)
  `test_null_prozent_ist_erlaubt` (E2E)
- **Plant power 0 in an existing configuration**
  `test_peak_power_null_faellt_auf_nennleistung_zurueck` (E2E) - uses the
  rated active power reported by the device instead of stalling the controller
- **`get_process_data()` without a module argument**
  `test_get_process_data_wird_ohne_argument_aufgerufen`
- **`sensor.*_wr_ausgangsleistung_ac` permanently "unknown"**
  AC power lives in module `devices:local:ac`, but only `devices:local` was
  searched. Proven by the diagnostics of the official Kostal Plenticore
  integration on the same device.
  `test_echtes_geraet_ac_power_wird_erkannt`,
  `test_echtes_geraet_invout_p_liegt_nicht_in_devices_local`,
  `test_echtes_geraet_hat_keine_alten_kandidaten_in_devices_local`,
  `test_ac_modul_wird_zusaetzlich_abgefragt`,
  `test_ac_power_faellt_auf_sunspec_zurueck` (E2E)
- **Switch disappears from the UI**
  `test_schalter_bleibt_wenn_modbus_beim_restore_fehlschlaegt` - a Modbus
  error in `async_added_to_hass()` made Home Assistant discard the entity
  entirely
- **Device without a name when platforms are set up in parallel**
  `test_alle_entities_haben_ein_geraet` (E2E) - all platforms provide
  identical, complete `DeviceInfo`
