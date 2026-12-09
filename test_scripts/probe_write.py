#!/usr/bin/env python3
"""Probe which Modbus write path the inverter actually accepts.

Why this exists
---------------
Curtailment writes to the SunSpec "Immediate Controls" model (123). On this
Steca 7013 the plain FC6 write fails:

    Register 40217=97 -> ExceptionResponse(dev_id=71, function_code=134,
                                           exception_code=2)

function_code 134 = 0x86 = error response to FC6 (Write Single Register),
exception_code 2 = ILLEGAL DATA ADDRESS.

The register scan additionally showed that exactly the three *setpoint*
registers of model 123 are unreadable (exception 4 = SERVER DEVICE FAILURE),
while every neighbouring register in the same model reads fine:

    40217 WMaxLimPct    -> exception 4
    40222 OutPFSet      -> exception 4
    40227 VArWMaxPct    -> exception 4

Different error codes for read and write on the same address suggest the
address is known but not writable *that way*. Common causes, in order of
likelihood:

1. The device requires FC16 (Write Multiple Registers) instead of FC6.
   Several SunSpec implementations reject FC6 on control registers.
2. The device requires the whole control group to be written atomically
   (setpoint + window + revert + ramp + enable in one FC16 transaction).
3. The enable register must be set before the setpoint is accepted.
4. The model is a compatibility stub and simply cannot be written at all.

This script decides between those empirically instead of guessing.

Safety
------
Read-only by default: it locates model 123 and prints the current state
without touching anything. Writes only happen with --write, and then it
writes the *current* limit value (100 % = unrestricted) so a successful probe
does not curtail the plant. Use --value to override deliberately.

Usage
-----
    pip install pymodbus
    python probe_write.py --host <inverter-ip>              # dry run
    python probe_write.py --host <inverter-ip> --write      # actually probe
    python probe_write.py --host <inverter-ip> --write --value 99
"""
from __future__ import annotations

import argparse
import sys
import time
from typing import Any

try:
    from pymodbus.client import ModbusTcpClient
except ImportError:  # pragma: no cover - operator convenience
    sys.exit("pymodbus is missing:  pip install pymodbus")

SUNSPEC_BASE = 40000
MODEL_IMMEDIATE_CONTROLS = 123

# Offsets inside model 123's data block (i.e. after the ID and L registers).
# Names follow the SunSpec spec; see sunspec_models.py for the full table.
OFFSETS = {
    "Conn_WinTms": 0,
    "Conn_RvrtTms": 1,
    "Conn": 2,
    "WMaxLimPct": 3,
    "WMaxLimPct_WinTms": 4,
    "WMaxLimPct_RvrtTms": 5,
    "WMaxLimPct_RmpTms": 6,
    "WMaxLim_Ena": 7,
}
# The block that may have to be written atomically (offsets 3..7).
BLOCK_FIRST = OFFSETS["WMaxLimPct"]
BLOCK_LAST = OFFSETS["WMaxLim_Ena"]


def log(msg: str = "") -> None:
    print(msg, flush=True)


def describe(result) -> str:
    """Render a pymodbus result, including the exception code if present."""
    code = getattr(result, "exception_code", None)
    meanings = {
        1: "ILLEGAL FUNCTION",
        2: "ILLEGAL DATA ADDRESS",
        3: "ILLEGAL DATA VALUE",
        4: "SERVER DEVICE FAILURE",
        6: "SERVER DEVICE BUSY",
    }
    if code:
        return f"exception {code} ({meanings.get(code, 'unknown')})"
    return str(result)


def find_model(client, unit_id: int, model_id: int):
    """Walk the SunSpec model chain, return (data_start, length) or None."""
    current = SUNSPEC_BASE
    header = client.read_holding_registers(address=current, count=2, device_id=unit_id)
    if header.isError():
        current = SUNSPEC_BASE + 1
        header = client.read_holding_registers(address=current, count=2, device_id=unit_id)
    if header.isError():
        log("SunSpec marker not readable - wrong unit id or Modbus disabled?")
        return None

    current += 2
    while True:
        head = client.read_holding_registers(address=current, count=2, device_id=unit_id)
        if head.isError() or not head.registers:
            return None
        found_id, length = head.registers[0], head.registers[1]
        if found_id in (0, 0xFFFF) or length == 0:
            return None
        if found_id == model_id:
            return current + 2, length
        current += length + 2
        time.sleep(0.02)


def dump_block(client, unit_id: int, data_start: int) -> dict:
    """Read every register of the control group individually."""
    log("Current state of model 123 (read individually):")
    values = {}
    for name, offset in OFFSETS.items():
        address = data_start + offset
        res = client.read_holding_registers(address=address, count=1, device_id=unit_id)
        if res.isError():
            values[name] = None
            log(f"  {address}  {name:<20} {describe(res)}")
        else:
            values[name] = res.registers[0]
            log(f"  {address}  {name:<20} = {res.registers[0]}")
        time.sleep(0.02)
    return values


def attempt(label: str, fn) -> bool:
    """Run one write attempt and report the outcome."""
    try:
        result = fn()
    except Exception as err:  # noqa: BLE001 - probing, report anything
        log(f"  [FAIL] {label}: {type(err).__name__}: {err}")
        return False
    if result.isError():
        log(f"  [FAIL] {label}: {describe(result)}")
        return False
    log(f"  [ OK ] {label}")
    return True


def probe(client, unit_id: int, data_start: int, value: int, current: dict) -> list[str]:
    """Try every plausible write strategy, return the ones that worked."""
    addr_pct = data_start + OFFSETS["WMaxLimPct"]
    addr_ena = data_start + OFFSETS["WMaxLim_Ena"]
    works: list[str] = []

    log()
    log(f"Probing writes with WMaxLimPct={value} at register {addr_pct} ...")

    # 1. FC6 single register - what the integration does today.
    if attempt(
        f"FC6  write_register({addr_pct}, {value})",
        lambda: client.write_register(address=addr_pct, value=value, device_id=unit_id),
    ):
        works.append("fc6_single")

    # probe_fc16(client, unit_id, addr_pct, current, value, works)

    probe_ena_first(client, unit_id, addr_ena, addr_pct, value, works)
    dump_block(client, unit_id, data_start)
    probe_ena_first(client, unit_id, addr_ena, addr_pct, 100, works, 1)
    probe_ena_first(client, unit_id, addr_ena, addr_pct, 100, works, 0)
    dump_block(client, unit_id, data_start)

    # probe_setp_first(client, unit_id, addr_ena, addr_pct, value, works)
    # probe_setp_first(client, unit_id, addr_ena, addr_pct, 100, works, 0)

    return works


def probe_ena_first(client, unit_id: int, addr_ena: int, addr_pct: int, value: int, works: list[str], ena= 1):
    # 4. Enable first, then the setpoint. Some firmwares only accept the
    #    setpoint while the limitation is already switched on.
    log("  -- enable-first sequence --")
    enabled = attempt(
        f"FC6  write_register({addr_ena}, {ena})  [enable]",
        lambda: client.write_register(address=addr_ena, value=ena, device_id=unit_id),
    )
    if not enabled:
        enabled = attempt(
            f"FC16 write_registers({addr_ena}, [1])  [enable]",
            lambda: client.write_registers(address=addr_ena, values=[ena], device_id=unit_id),
        )
    if enabled:
        works.append("enable_writable")
        if attempt(
                f"FC6  write_register({addr_pct}, {value})  [after enable]",
                lambda: client.write_register(address=addr_pct, value=value, device_id=unit_id),
        ):
            works.append("fc6_single_after_enable")
        elif attempt(
                f"FC16 write_registers({addr_pct}, [{value}])  [after enable]",
                lambda: client.write_registers(address=addr_pct, values=[value], device_id=unit_id),
        ):
            works.append("fc16_single_after_enable")

def probe_setp_first(client, unit_id: int, addr_ena: int, addr_pct: int, value: int, works: list[str], ena=1):
    # 4. Setpoint first, then the enable.
    log("  -- setpoint-first sequence --")
    setpoint_done = attempt(
            f"FC6  write_register({addr_pct}, {value})  [after enable]",
            lambda: client.write_register(address=addr_pct, value=value, device_id=unit_id),
    )
    if setpoint_done:
        works.append("fc6_single_before_enable")

        enabled = attempt(
            f"FC6  write_register({addr_ena}, {ena})  [enable]",
            lambda: client.write_register(address=addr_ena, value=ena, device_id=unit_id),
        )
        if enabled:
            works.append("enable_writable after setpoint")


def probe_fc16(
    client,
    unit_id: int,
    addr_pct: int,
    current: dict[Any, Any],
    value: int,
    works: list[str],
):
    # 2. FC16 with a single register. Same address, different function code.
    if attempt(
            f"FC16 write_registers({addr_pct}, [{value}])",
            lambda: client.write_registers(address=addr_pct, values=[value], device_id=unit_id),
    ):
        works.append("fc16_single")

    # 3. FC16 across the whole control group, preserving the registers we
    #    are not trying to change. Some devices only accept atomic writes.
    block = []
    for offset in range(BLOCK_FIRST, BLOCK_LAST + 1):
        name = next(n for n, o in OFFSETS.items() if o == offset)
        if name == "WMaxLimPct":
            block.append(value)
        else:
            block.append(current.get(name) or 0)
    if attempt(
            f"FC16 write_registers({addr_pct}, {block})  [whole control group]",
            lambda: client.write_registers(address=addr_pct, values=block, device_id=unit_id),
    ):
        works.append("fc16_block")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="inverter IP")
    parser.add_argument("--port", type=int, default=1502)
    parser.add_argument("--unit-id", type=int, default=71)
    parser.add_argument(
        "--write",
        action="store_true",
        help="actually attempt writes (without this it only reads)",
    )
    parser.add_argument(
        "--value",
        type=int,
        default=100,
        help="value for WMaxLimPct; default 100 = unrestricted, so a "
             "successful probe does not curtail the plant",
    )
    args = parser.parse_args()

    client = ModbusTcpClient(args.host, port=args.port)
    if not client.connect():
        log(f"No connection to {args.host}:{args.port}")
        return 1

    try:
        log(f"Connected to {args.host}:{args.port}, unit id {args.unit_id}")
        located = find_model(client, args.unit_id, MODEL_IMMEDIATE_CONTROLS)
        if located is None:
            log("Model 123 (Immediate Controls) not found in the model chain.")
            log("Without it there is no SunSpec write path for curtailment.")
            return 2

        data_start, length = located
        log(f"Model 123 found: data starts at {data_start}, length {length}")
        log()
        current = dump_block(client, args.unit_id, data_start)

        if not args.write:
            log()
            log("Dry run - no writes attempted. Re-run with --write to probe.")
            return 0

        works = probe(client, args.unit_id, data_start, args.value, current)

        log()
        log("=" * 62)
        if works:
            log("Accepted write strategies: " + ", ".join(works))
            log("Report this line back - the integration can then use it.")
        else:
            log("No write strategy was accepted.")
            log("Model 123 appears to be a read-only compatibility stub on this")
            log("firmware. Curtailment over SunSpec is then not possible; the")
            log("remaining options are the web API with installer rights")
            log("(Inverter:ActivePowerLimitation / ActivePower:ExtCtrl:* are")
            log("read-only for a normal USER role) or the RSE digital inputs.")
        log("=" * 62)

        log()
        log("State after probing:")
        dump_block(client, args.unit_id, data_start)
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
