# Steca / Kostal SunSpec - Home Assistant integration

[![CI](https://github.com/Mike-F362/hass-steca-modbus-sunspec/actions/workflows/ci.yml/badge.svg)](https://github.com/Mike-F362/hass-steca-modbus-sunspec/actions/workflows/ci.yml)
[![hacs](https://img.shields.io/badge/HACS-custom-41BDF5.svg)](https://hacs.xyz)

> Steca and coolcept are trademarks of Steca Elektronik GmbH, KOSTAL and
> Plenticore of KOSTAL Industrie Elektrik GmbH & Co. KG, SunSpec of the SunSpec
> Alliance. The names identify the hardware and protocols this integration
> talks to. The project is unofficial, not affiliated with any of them and not
> endorsed or authorised by them. This repository contains no logo; the
> integration icon is submitted separately to
> [home-assistant/brands](https://github.com/home-assistant/brands).

*Deutsche Fassung: [README_de.md](README_de.md)*

Home Assistant integration for Steca inverters that speak standard SunSpec
over Modbus TCP and additionally expose the Kostal web API - the Steca 7013
(`coolcept-flex`) is built on the Kostal Plenticore platform, so both
interfaces are present on the same device.

It does two things:

* **Reads** everything the device offers, from two independent sources.
* **Curtails** active power dynamically so that the actual *feed-in* stays
  below a configurable share of the plant rating, regulated against a grid
  power sensor you already have in Home Assistant.

## Why two sources

| | Modbus TCP (SunSpec) | Web API (pykoplenti) |
|---|---|---|
| Speed | fast, default 10 s | slower, default 30 s |
| Provides | live measurements, nameplate data, MPPT trackers | everything above **plus** all statistics |
| Writes | yes - the only way to curtail | no (read-only for a normal user account) |

Both are optional and probed independently at setup. With only one of them
the integration still loads and serves whatever that source delivers. Values
that exist in both produce a **single** entity: Modbus wins, the web API is
the fallback, and both are normalised to the same unit so a source switch
does not create a step in the history.

## Installation

Requires Home Assistant **2026.9 or newer**: the integration validates its
forms with `probatio`, which replaced `voluptuous` in that release.

### HACS

Add this repository as a custom repository of category *Integration*, install
it, restart Home Assistant, then add the integration under
**Settings → Devices & Services**.

### Manual

Copy `custom_components/steca_modbus` into your Home Assistant `config/custom_components/`
directory and restart.

## Configuration

| Field | Meaning |
|---|---|
| Host | IP of the inverter; used for both interfaces |
| Modbus port | usually 1502 |
| Unit ID | usually 71 |
| Web API password | the inverter's web UI password. **Leave empty to run Modbus only.** |
| Polling interval Modbus | default 10 s |
| Polling interval web API | default 30 s |
| Entity scope | see below |
| Grid sensor | a power sensor in watts; positive must mean *feeding into the grid* (there is a sign inversion switch) |
| Plant power (Wp) | pre-filled from the device nameplate when the web API is available |

### Entity scope

The device offers around 230 values. How many of them are enabled is a
setting, changeable later without re-adding the integration:

| Scope | Entities enabled |
|---|---|
| `minimal` | powers plus the regulation entities |
| `default` | curated set; the rest is created but disabled |
| `all` | everything the device reports, minus what the official Kostal integration deliberately disables |
| `verbose` | literally everything, including scale-factor registers, padding and heartbeats. Warned about in the UI and the log; not meant for permanent use |

Entities are only created for process data the device actually reports.
Discovery is cumulative: `scb:event/ErrMc` for instance only appears once an
error has occurred, so previously seen ids are remembered on the config entry
rather than pruned away on the next reload.

## Curtailment

```
target feed-in [W] = plant power [Wp] × threshold [%] / 100
```

Every control cycle the grid sensor is read. If more is being fed in than the
target, the inverter's `WMaxLimPct` is reduced proportionally; when feed-in
drops the limit is raised again, up to 100 %. The plant may therefore produce
*more* than the threshold as long as the surplus is consumed on site - only
what would actually flow into the grid is throttled.

### The write sequence, verified on the device

This took several wrong turns, so it is worth stating precisely. Established
with `test_scripts/probe_write.py`:

```
40217  WMaxLimPct     read  -> exception 4 (SERVER DEVICE FAILURE)
40221  WMaxLim_Ena    read  -> 0                            (readable)

FC6  write(40217, 1)                    -> exception 2 (ILLEGAL DATA ADDRESS)
FC6  write(40221, 1)   [enable]         -> OK
FC6  write(40217, 1)   [after enable]   -> OK
FC6  write(40221, 0)   [disable]        -> OK
FC6  write(40217, 100) [Ena == 0]       -> exception 2
FC16 write(40217, [100])                -> exception 2
```

1. `WMaxLimPct` is **write-only**. The displayed setpoint therefore comes from
   the web API (`LimitEvuRel`), falling back to the last value written.
2. **Enable first, then the percentage.** While `WMaxLim_Ena` is 0 the device
   rejects every write to `WMaxLimPct`.
3. **FC16 is not supported** on these addresses; only FC6 works.
4. Switching off writes 100 % *while still enabled*, then clears the flag. The
   enable register is read first, because writing the percentage on an
   already-disabled device is refused.

The two addresses are **not hard-coded**. The reader walks the SunSpec model
chain, finds where model 123 sits and derives `WMaxLimPct` and `WMaxLim_Ena`
from its data block. The constants above are only a fallback for the case
where discovery could not locate the model. Which addresses are in use, and
whether they came from the device or from the fallback, is visible in the
attributes of the *Regulation status* sensor.

Reader and writer share **one** Modbus connection behind a single lock, the
same shape Home Assistant's own `modbus` hub uses.

> **If you also have a YAML `modbus:` automation writing these registers,
> switch it off.** Two controllers fighting over the same register is a bad
> time.

## Services

| Service | Purpose |
|---|---|
| `steca_modbus.rediscover` | Re-runs discovery. New entities appear, vanished ones are removed - no need to delete and re-add the integration. |

There is also a *Run discovery again* button entity.

## Troubleshooting

Enable debug logging:

```yaml
logger:
  default: warning
  logs:
    custom_components.steca_modbus: debug
    pymodbus: debug
```

`pymodbus: debug` logs the actual frames on the wire, which is the fastest way
to settle any question about what the device does or does not accept.

For write problems, run the standalone probe - it uses a single connection,
has no retry logic in the way, and writes 100 % with the limitation off, so a
successful probe does not curtail the plant:

```bash
pip install pymodbus
python test_scripts/probe_write.py --host <inverter-ip> --write
```

The diagnostic sensor **Available process data IDs** lists every process
datum the device reports, module-qualified, in exactly the notation the
*AC power id* option expects.

### Word order

The Modbus specification fixes the byte order *inside* a 16-bit register but
says nothing about how a 32-bit value is spread across two of them, so vendors
differ:

| | register 0 | register 1 | |
|---|---|---|---|
| `ABCD` | AB | CD | big-endian, what SunSpec mandates |
| `CDAB` | CD | AB | the two registers swapped |

KOSTAL and Steca inverters ship set to CDAB (*"little-endian (CDAB) Standard
Modbus"*, under *Settings > Modbus/Sunspec (TCP)*). **The integration handles
both** - it does not require you to change the device.

Detection is automatic and rests on the SunSpec identifier alone:

1. If it arrives with its two registers exchanged, the device is CDAB - and
   text fields are then swapped back too.
2. Otherwise ABCD, as SunSpec mandates.

KOSTAL register 5, which reports the device setting, is deliberately not
used. A Steca 7013 set to CDAB reports CDAB there while its SunSpec block
still delivers ABCD; taking the register at its word turns a lifetime yield
of 28,550.8 kWh, for example, into about 2.8 million kWh.

The result and its source are in the attributes of the *Available process data
IDs* sensor. The *32-bit word order* option overrides it, for the case where
detection gets it wrong - the symptom being absurd power or energy readings
while 16-bit values look fine.

One layout is *not* corrected: `BADC`, bytes exchanged inside each register.
No device is known to need it, and correcting it would be guesswork; setup
fails with a message saying so.

## Other devices

Developed and verified on a Steca 7013 (`coolcept-flex`), which is built on
the KOSTAL Plenticore platform. Everything is derived from the device's own
model chain, so any inverter implementing SunSpec model 123 should work.

For the KOSTAL platform specifically there is documentary evidence rather
than a hardware test: the start addresses in *PIKO IQ/PLENTICORE - KOSTAL
Interface description MODBUS (TCP) & SunSpec*, rev. 2.9, put model 123 at the
same place, which yields exactly the two addresses verified on the Steca.
`tests/test_sunspec_discovery.py` encodes that chain and asserts the outcome.
A PLENTICORE additionally advertises model 203, which this integration walks
past without decoding. **None of this has been confirmed on real KOSTAL
hardware.** If you have one, a
[compatibility report](../../issues/new?template=compatibility_report.yml) is
welcome - the scan it asks for only reads.

## Known limitations

* Curtailment needs SunSpec model 123. It is optional in SunSpec; without it
  no write entities are created at all, rather than leaving entities that can
  never work.
* The web API is read-only for a normal user account. `Inverter:ActivePowerLimitation`
  and `ActivePower:ExtCtrl:*` are `readonly` unless you log in with installer
  credentials, which can have warranty implications.
* Standard SunSpec only knows a lifetime energy counter, no daily yield. Use a
  `utility_meter` helper or the energy dashboard.
* This is not a substitute for a certified grid-code compliance solution. You
  remain responsible for meeting your grid operator's requirements.

## Development

```bash
pip install -r requirements-test.txt
pytest                    # 683 hermetic unit tests, no Home Assistant needed
ruff check .
ruff format --check .
mypy custom_components/
```

`tests/` stubs Home Assistant so the suite is independent of the installed
version. `tests_integration/` runs against a real Home Assistant and needs
Python 3.12+; see [tests/README.md](tests/README.md) for why the two must be
run separately.

See [CHANGELOG.md](CHANGELOG.md) for the version history, including the
diagnoses that turned out to be wrong along the way.

## Acknowledgements

Developed with the assistance of Claude (Anthropic).

## Licence

[MIT](LICENSE). Steca, KOSTAL, Plenticore and SunSpec are trademarks of their
respective owners; this project is unofficial and not affiliated with any of
them. See [NOTICE](NOTICE).
