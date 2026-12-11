# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

Several entries record a diagnosis that later turned out to be wrong. They are
kept deliberately: the wrong turns explain why the code looks the way it does,
and they are a reminder of how easily a plausible story survives without
evidence from the device.

Because this is a Home Assistant integration rather than a library, "breaking"
means anything that changes entity IDs, unique IDs, units, state classes or
attribute keys - that is what silently breaks a user's dashboards, automations
and recorded history.

## [Unreleased]

### Changed
- **Home Assistant 2026.9 or newer is required** (was 2024.11). Home
  Assistant replaced `voluptuous` with `probatio` in 2026.9, and the
  integration now imports `probatio` directly. Until now it ran on current
  Home Assistant only through Home Assistant's compatibility shim, and mypy
  rejected its voluptuous schemas. Entities are unchanged.
- `aiohttp` is no longer listed in the manifest requirements. Home Assistant
  ships it itself, and hassfest rejects custom integrations that list it.

### Added
- CI runs the Home Assistant integration tests (`tests_integration/`) on
  Python 3.14 against the current Home Assistant release. Under CI the
  suite fails instead of skipping itself when Home Assistant is missing or
  too old.

### Fixed
- **32-bit SunSpec values were swapped on the Steca 7013.** Word order
  detection trusted KOSTAL register 5, which reports CDAB on that device
  while its SunSpec block delivers ABCD. Every 32-bit value came out
  swapped - a lifetime yield of 28,550.8 kWh, for example, reads as about
  2.8 million kWh - and that jump went into the energy statistics. Detection now relies on the SunSpec identifier
  alone; the *32-bit word order* option still overrides it. The 1.2.0
  entry below describes the wrong assumption.
- Error codes (`ErrMc`, `ErrSFH`) and the active error/warning counters
  show as whole numbers (`5053` instead of `5053.0`). Every web API value
  was rounded as a float, even with zero decimal places. Entity IDs, units
  and state classes are unchanged.

### Removed
- `test_scripts/requirements.txt`, an unused copy of Home Assistant Core's
  requirements with old pinned versions. It was the source of every
  Dependabot alert of the repository. `probe_write.py` only needs
  `pymodbus`.
- `test_scripts/test_123.py` and `test_scripts/sunspec_profiles.py`, the
  early ad-hoc register scans. Their findings live on in
  `sunspec_models.py`, the model chain walk in `modbus_reader.py` and the
  regression values in `tests/test_sunspec.py`. `probe_write.py` stays: the
  README and the issue templates point users at it.

## [1.2.0] - 2026-08-09

### Added
- **Both word orders are decoded.** A 32-bit value can arrive as `ABCD` or
  with its two registers exchanged (`CDAB`); KOSTAL and Steca inverters ship
  set to the latter. The order is detected - from the SunSpec identifier, or
  from KOSTAL register 5, which is 16-bit and therefore cannot be garbled by
  the setting it reports - and applied while decoding. Nothing has to be
  changed on the device.
- A **32-bit word order** option (`auto`/`abcd`/`cdab`) for the case where
  detection gets it wrong. The symptom would be absurd power or energy values
  while 16-bit readings look fine.
- The detected order and where it came from are attributes of the *Available
  process data IDs* sensor.

### Fixed
- **1.1.0 misread what CDAB means.** It was implemented as bytes exchanged
  *inside* each register and rejected as an error. That layout is `BADC`;
  `CDAB` exchanges the two registers, with each register still big-endian on
  the wire, because Modbus fixes that part. So 1.1.0 would not have detected a
  KOSTAL inverter in its factory setting at all, and would have refused setup
  on a device that does not exist. `BADC` is still refused, but now under its
  own name and with the reason stated: no device is known to need it and
  correcting it would be guesswork.

## [1.1.0] - 2026-08-09

### Added
- The byte order is checked. SunSpec requires big-endian (ABCD); KOSTAL and
  Steca inverters ship set to little-endian (CDAB), where every 32-bit and
  float value decodes to nonsense. A byte-swapped identifier at the base
  register now fails setup with a message naming the setting, instead of
  serving wrong numbers or the unhelpful "SunSpec base identifier not
  readable".
- `SunSpecReader.chain` holds every model the device advertises, including
  those this integration cannot decode. Visible in the attributes of the
  *Available process data IDs* sensor, so an unexpected model shows up rather
  than silently missing.
- A compatibility report issue template asking for the read-only register
  scan, to collect evidence from devices the author does not own.
- `tests/test_sunspec_discovery.py`: the chain walk had no test coverage at
  all. It now covers the identifier, both base addresses, the byte-order case,
  a foreign Modbus device, walking past unknown models, and the register
  derivation - against both the Steca chain and a KOSTAL PLENTICORE chain
  reconstructed from the published start addresses.

### Changed
- **The curtailment registers are derived from the device.** `WMaxLimPct` and
  `WMaxLim_Ena` were constants read off one inverter. The reader now locates
  model 123 in the chain and computes both addresses from its data block; the
  constants remain only as a fallback. This is what makes the integration
  meaningful on anything other than the one device it was written against - a
  PLENTICORE advertises model 203 that the Steca does not have, and assuming
  a fixed layout is luck, not design.
- The *Regulation status* sensor reports which registers are being written and
  whether they came from the device or from the fallback. It used to report a
  `write_strategy` attribute that had been dead since the strategy probing was
  removed and always read "not determined yet".
- Attribute key `entity_umfang` renamed to `entity_scope` - a German leftover
  the earlier sweep missed. **Templates reading the old key need updating.**

## [1.0.0] - 2026-08-09

First public release.

Everything below this entry happened before the repository was published. The
numbers ran up to 1.9.4 while the integration was developed against a single
device, so the version restarts here rather than shipping a first release
labelled 1.9. Nothing was installed from a public source under the old
numbers; the entries are kept because they document how the code got to be the
way it is.

What the release contains:

- Reads a Steca 7013 (Kostal Plenticore platform) from two independent
  sources - SunSpec over Modbus TCP and the Kostal web API - and creates a
  single entity where both provide the same value, Modbus first.
- Dynamic curtailment of the feed-in power against a grid sensor, via the
  write sequence verified on the device (enable flag first, then the setpoint,
  FC6 only).
- Four selectable entity scopes from `minimal` to `verbose`, re-evaluated on
  every setup; entities exist only for process data the device actually
  reports, and discovery is cumulative.
- Rediscovery as a service and a button, without removing the entry.
- 683 hermetic unit tests plus a Home Assistant integration suite; ruff, mypy,
  hassfest and the HACS validator run in CI.

Known limitation: the web API is read-only for a normal user account, so
curtailment requires Modbus.

## Pre-release history

### [1.9.4] - 2026-08-09

#### Fixed
- Three type errors that only surfaced once mypy ran against a real, current
  Home Assistant in CI - the sandbox used during development caps out at HA
  2023.7.3, where none of them appear:
  - `FeedInController._unsub_state` and `_unsub_timer` were inferred as `None`
    and could not hold the unsubscribe callables they are assigned in
    `async_start()`. Now typed as `CALLBACK_TYPE | None`.
  - `platforms_for()` and `StecaRuntimeData.platforms` claimed `list[str]` but
    carry `Platform` enum members.
  - The `# type: ignore[call-arg]` on the `domain` keyword of `ConfigFlow` is
    obsolete; current Home Assistant types that signature.
- `known-first-party` now names `tests` explicitly. Since `tests/__init__.py`
  exists, ruff's src-detection classified it differently across versions, which
  produced a clean local run and a failing CI run on the same commit.

### [1.9.3] - 2026-08-08

#### Added
- `pyproject.toml` holding the ruff and mypy configuration; `ruff.toml` is gone.
  The rule set now matches the sibling `hass-mitnetz-edm` repository and adds
  pep8-naming, flake8-builtins, use-pathlib, unused-arguments and **pydocstyle**.
  Every public class, method and function in `custom_components/` is documented.
- mypy runs clean over `custom_components/` and is part of CI.
- `NOTICE` with the trademark statement, and `README_de.md`.
- CI: pinned `permissions`, `concurrency`, a weekly scheduled run, coverage
  reporting, and a mypy job. Ruff now lints the whole repository rather than
  only `custom_components/`.

#### Changed
- `hacs.json` declares Home Assistant **2024.11.0** as the minimum. The options
  flow is constructed without a config entry and relies on
  `OptionsFlow.config_entry`, which the framework only provides from that
  release; the previously declared 2024.6.0 would have raised `AttributeError`.
- `manifest.json` no longer claims `quality_scale: silver`. That grade is
  awarded in the Home Assistant core review process, which this integration has
  not been through.

#### Fixed
- `tests/__init__.py` added. Without it `tests` was a namespace package, which
  a real `tests` package in site-packages shadows -
  pytest-homeassistant-custom-component installs exactly that. The suite then
  failed to collect with "No module named 'tests.test_kostal_api'" in any
  environment that has PHCC installed, such as the container test runner.
- `test_scripts/probe_write.py`: `probe_fc16()` referenced `client` and
  `unit_id`, which are not in its scope. The call site was commented out, so the
  `NameError` only waited for whoever enabled it next.

### [1.9.2] - 2026-08-08

#### Changed
- Every docstring and code comment is English, in `custom_components/`,
  `tests/` and `tests_integration/`. The German test names are kept for now:
  renaming them would obscure the regression history without changing behaviour.
- Extra state attributes use English keys (`source`, `priority`, `value_modbus`,
  `value_web_api`, `raw_value`, ...). These are visible in the UI and in
  templates, so **templates or dashboards referring to the old German keys need
  updating**.
- Repository URLs point at `Mike-F362/hass-steca-modbus-sunspec`.
- `ruff check .` is clean for the whole repository, not just
  `custom_components/`. `test_scripts/` is excluded: those are ad-hoc probes run
  by hand against the real inverter.
- `tests_integration/test_regelung.py` renamed to `test_regulation.py`.

### [1.9.1] - 2026-08-03

#### Added
- Discovery results are now cumulative and stored on the config entry. The
  device does not advertise every process datum on every run - `scb:event/ErrMc`
  only appears once an error has occurred - so filtering against a single run
  made such entities disappear and the registry cleanup then deleted them.
- `entity_names.py` collects the display names of the entities the integration
  invents itself, instead of scattering literals across the platform files.
- `ruff.toml` with a rule set close to Home Assistant Core's own.
- Repository scaffolding for public use: MIT licence, `hacs.json`, English
  README, this changelog, GitHub Actions running ruff, pytest, hassfest and the
  HACS validator, plus an issue template that asks for the probe output.

#### Changed
- All 264 entity display names are English.
- Log messages, exception texts and the regulation status strings are English;
  the status strings are entity states, so they had to move with the rest.
- `ruff check` and `ruff format` are clean across `custom_components/`.

### [1.9.0] - 2026-08-03

#### Fixed
- **Curtailment never worked.** The device refuses any write to `WMaxLimPct`
  (40217) while `WMaxLim_Ena` (40221) is 0, answering with ILLEGAL DATA
  ADDRESS. The integration wrote the setpoint first and the enable flag
  second - the wrong way round. Verified with `test_scripts/probe_write.py`.
- Switching off now writes 100 % *while still enabled*, then clears the flag,
  and reads the enable register first because writing the percentage on an
  already-disabled device is refused.
- The applied limit is read from the web API (`LimitEvuRel`); register 40217 is
  write-only and cannot be read back.

#### Removed
- The FC16 fallback and the whole write-strategy probing apparatus. Write
  Multiple Registers is rejected on these addresses regardless of ordering.
- The pydevd debugger hook. PyCharm 2026.1 gained a debugpy-based engine
  (*Settings | Python | Debugger | Debugger mode*) plus an *Attach to DAP* run
  configuration, so the IDE and the container speak the same protocol.

### [1.8.3] - 2026-08-03

#### Fixed
- A rejected write latched the path as unsupported after the *first* failure,
  which also stopped all further Modbus traffic - so the rejection could never
  be observed in a log. Latching now needs three consecutive failures, every
  attempt is reported with its Modbus exception code, and `reset()` allows a
  retry.

### [1.8.2] - 2026-08-03

#### Changed
- Reader and writer share one Modbus connection behind a single lock, the same
  shape Home Assistant's own hub uses. **This was based on a wrong diagnosis** -
  the writes failed because of the ordering, not the extra connection. The
  change is still correct and was kept.

### [1.8.1] - 2026-08-03

#### Changed
- Failed limit writes back off exponentially (30 s to 15 min) instead of
  retrying every control cycle with a full traceback each time.
- The status sensor no longer announces a limit that was never written.

### [1.8.0] - 2026-08-03

#### Added
- Both read sources are independently optional. Without Modbus no write
  entities are created at all, rather than leaving entities that can never
  work.
- Selectable entity scope: `minimal`, `default`, `all`, `verbose`.
- `steca_modbus.rediscover` service and a button entity to re-run discovery
  without removing the config entry.

#### Fixed
- Enabling a disabled entity could kill it at runtime: unmapped SunSpec enum
  values were passed through unchanged and Home Assistant rejects a state that
  is not in `options`. States are now coerced against `device_class` and
  `options`, with the undecoded value kept in an attribute.

#### Changed
- **Breaking:** config schema version 2, no migration. Remove the integration
  and add it again.

### [1.7.0] - 2026-08-02

#### Added
- Full web API catalogue: energy per string and period, grid feed-in, home
  consumption by source, autarky, own-consumption rate, CO2, phase values,
  update and portal status.
- Combined sensors for values available from both sources, Modbus preferred,
  normalised to the same unit.
- Separate polling intervals for Modbus (10 s) and the web API (30 s).

### [1.6.0] - 2026-08-02

#### Fixed
- **`sensor.*_wr_ausgangsleistung_ac` was permanently unknown.** The AC power
  lives in module `devices:local:ac`, but only `devices:local` was searched.
  Discovery, the candidate list and the cyclic fetch are now module-qualified
  (`module/id`).

#### Added
- Merged the regulation and test work with the SunSpec register work from the
  parallel branch.

### [1.5.0 and earlier]

Pre-repository development: SunSpec model definitions (1, 103, 120, 160, 802),
the register scanner, the proportional controller, the feed-in threshold as a
live-adjustable entity, and the unit test suite. See the git history for
detail.
