"""SunSpec Modbus-Reader.

Läuft beim Verbindungsaufbau einmal die SunSpec-Modellkette ab (analog zu
test_scripts/test_123.py: `scan_sunspec()`) und liest anschließend
zyklisch alle unterstützten Modelle (siehe sunspec_models.SUNSPEC_MODELS)
komplett aus. Werte werden inkl. Skalierungsfaktor dekodiert.

Modell 123 wird bewusst übersprungen (siehe sunspec_models.SKIP_MODELS) -
das Schreiben der Wirkleistungsbegrenzung läuft weiterhin ausschließlich
über modbus_writer.py mit den empirisch bestätigten Registern.

Robustheit: Manche Register innerhalb eines ansonsten lesbaren Modells
können eine Modbus-Exception liefern (beobachtet z. B. bei Modell 123,
Register WMaxLimPct/OutPFSet/VArWMaxPct -> exception 4). Ein Block-Read
scheitert in diesem Fall komplett (Modbus kennt keinen Teilerfolg
innerhalb einer Response). Deshalb: zuerst schneller Block-Read je
Modell, bei Fehler Fallback auf Einzelregister-Lesen; einzelne fehlende
Register werden dann als "nicht verfügbar" (None) decodiert, statt den
kompletten Modell-Read scheitern zu lassen.
"""
from __future__ import annotations

import asyncio
import logging
import math
import struct
from dataclasses import dataclass
from typing import Any

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException

from .sunspec_models import SKIP_MODELS, SUNSPEC_MODELS, SunSpecModel, SunSpecPoint

_LOGGER = logging.getLogger(__name__)

_NAN_U16 = 0xFFFF
_NAN_I16 = -0x8000
_NAN_U32 = 0xFFFFFFFF
_NAN_I32 = -0x80000000
_MAX_READ_COUNT = 123  # sichere FC3-Blockgröße

# Key under which the undecoded register values are kept in a decoded model
# dict. Leading underscore, so it can never clash with a SunSpec point name.
RAW_KEY = "_raw"


@dataclass
class ModelLocation:
    model_id: int
    start_register: int  # erstes Datenregister (nach ID+L)
    length: int  # L-Wert: Anzahl Register nach dem L-Register


def _to_signed(value: int, bits: int) -> int:
    if value >= (1 << (bits - 1)):
        return value - (1 << bits)
    return value


def _combine32(hi: int, lo: int) -> int:
    return ((hi & 0xFFFF) << 16) | (lo & 0xFFFF)


def _decode_raw(point: SunSpecPoint, words: list[int | None]) -> Any:
    if any(w is None for w in words):
        return None
    t = point.type
    if t == "pad":
        return None
    if t in ("uint16", "enum16", "bitfield16"):
        v = words[0]
        return None if v == _NAN_U16 else v
    if t in ("int16", "sunssf"):
        v = _to_signed(words[0], 16)
        return None if v == _NAN_I16 else v
    if t in ("count", "acc16"):
        return words[0]
    if t == "uint32":
        v = _combine32(words[0], words[1])
        return None if v == _NAN_U32 else v
    if t == "acc32":
        return _combine32(words[0], words[1])
    if t == "int32":
        v = _to_signed(_combine32(words[0], words[1]), 32)
        return None if v == _NAN_I32 else v
    if t == "bitfield32":
        v = _combine32(words[0], words[1])
        return None if v == _NAN_U32 else v
    if t == "float32":
        raw = _combine32(words[0], words[1])
        value = struct.unpack(">f", raw.to_bytes(4, "big"))[0]
        return None if math.isnan(value) else value
    if t == "string":
        raw_bytes = b"".join(w.to_bytes(2, "big") for w in words)
        text = raw_bytes.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()
        return text or None
    _LOGGER.debug("Unbekannter SunSpec-Typ '%s' für Punkt '%s'", t, point.key)
    return None


def _decode_points(
    points: tuple[SunSpecPoint, ...],
    registers: list[int | None],
    sf_overrides: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Dekodiert einen Registerblock gemäß Punktliste, inkl. Skalierung.

    Gibt (result, raw) zurück. `raw` enthält die unskalierten Rohwerte
    (auch der *_SF-Punkte) und wird von der Blockdecodierung des
    Wiederholblocks (Modell 160) benötigt, da dessen Skalierungsfaktoren
    im Fixblock stehen, aber für Felder im Wiederholblock gelten
    (`sf_overrides`).
    """
    raw: dict[str, Any] = {}
    for p in points:
        words = registers[p.offset : p.offset + p.length]
        raw[p.key] = _decode_raw(p, words) if len(words) == p.length else None

    lookup = dict(sf_overrides or {})
    lookup.update(raw)

    result: dict[str, Any] = {}
    for p in points:
        value = raw.get(p.key)
        if p.sf:
            sf_value = lookup.get(p.sf)
            result[p.key] = value * (10**sf_value) if value is not None and sf_value is not None else None
        elif p.symbols:
            # An enum value that is not in the symbol table must NOT be
            # passed through raw: sensor.py turns points with symbols into
            # SensorDeviceClass.ENUM entities whose `options` are exactly
            # those symbols, and Home Assistant rejects any state outside
            # that list with a ValueError. In SunSpec, 0 on an enum16
            # conventionally means "not implemented", and vendor-specific
            # codes above the standard range appear too. Both become None
            # (state "unknown"); the undecoded number stays available in
            # `raw` and is exposed as the `rohwert` attribute, so the case
            # remains diagnosable.
            result[p.key] = p.symbols.get(value) if value is not None else None
        else:
            result[p.key] = value

    # Keep the undecoded values alongside the decoded ones. sensor.py reads
    # them for the `rohwert` attribute; the key is prefixed with "_" so it
    # can never collide with a SunSpec point name.
    result[RAW_KEY] = raw
    return result, raw


class SunSpecReader:
    """Async Modbus-TCP-Reader für die SunSpec-Modellkette (Lesen only)."""

    def __init__(self, host: str, port: int, unit_id: int, base_register: int = 40000) -> None:
        self._host = host
        self._port = port
        self._unit_id = unit_id
        self._base_register = base_register
        self._client = AsyncModbusTcpClient(host, port=port)
        self._lock = asyncio.Lock()
        self.models: dict[int, ModelLocation] = {}

    async def _ensure_connected(self) -> None:
        if not self._client.connected:
            await self._client.connect()
            if not self._client.connected:
                raise ConnectionError(f"Modbus-Verbindung zu {self._host}:{self._port} fehlgeschlagen")

    async def _read_block(self, address: int, count: int) -> list[int] | None:
        await self._ensure_connected()
        try:
            res = await self._client.read_holding_registers(address=address, count=count, device_id=self._unit_id)
        except (ModbusException, ConnectionError) as err:
            _LOGGER.debug("Modbus-Blockfehler bei %s (count=%s): %s", address, count, err)
            return None
        if res.isError() or not res.registers:
            return None
        return list(res.registers)

    async def _read_individually(self, start: int, length: int) -> list[int | None]:
        values: list[int | None] = []
        for offset in range(length):
            reg = await self._read_block(start + offset, 1)
            values.append(reg[0] if reg else None)
            await asyncio.sleep(0.01)
        return values

    async def async_discover(self) -> dict[int, ModelLocation]:
        """Läuft die SunSpec-Modellkette ab und merkt sich Adresse/Länge
        aller unterstützten Modelle (Modell 123 wird übersprungen)."""
        async with self._lock:
            await self._ensure_connected()

            current = self._base_register
            header = await self._read_block(current, 2)
            if header is None:
                current = self._base_register + 1
                header = await self._read_block(current, 2)
            if header is None:
                raise ConnectionError("SunSpec-Basis-Identifikator nicht lesbar")

            current += 2
            models: dict[int, ModelLocation] = {}
            while True:
                hdr = await self._read_block(current, 2)
                if hdr is None:
                    break
                model_id, model_length = hdr[0], hdr[1]
                if model_id in (0, 0xFFFF) or model_length == 0:
                    break
                if model_id in SUNSPEC_MODELS and model_id not in SKIP_MODELS:
                    models[model_id] = ModelLocation(model_id, current + 2, model_length)
                    _LOGGER.debug(
                        "SunSpec-Modell %s gefunden bei Register %s (Länge %s)",
                        model_id, current, model_length,
                    )
                current += model_length + 2
                await asyncio.sleep(0.05)

            self.models = models
            return models

    async def async_read_model(self, model_id: int) -> dict[str, Any] | None:
        """Liest und dekodiert ein einzelnes, zuvor entdecktes Modell."""
        loc = self.models.get(model_id)
        model: SunSpecModel | None = SUNSPEC_MODELS.get(model_id)
        if loc is None or model is None:
            return None

        async with self._lock:
            length = min(loc.length, _MAX_READ_COUNT)
            registers: list[int | None] | None = await self._read_block(loc.start_register, length)
            if registers is None or len(registers) < model.fixed_length:
                registers = await self._read_individually(loc.start_register, loc.length)

        if registers is None:
            return None

        fixed = registers[: model.fixed_length]
        data, fixed_raw = _decode_points(model.points, fixed)

        if model.count_field and model.repeating_points and model.repeating_length:
            count_raw = data.get(model.count_field) or 0
            try:
                count = int(count_raw)
            except (TypeError, ValueError):
                count = 0
            modules: list[dict[str, Any]] = []
            rep_start = model.fixed_length
            for i in range(count):
                block = registers[rep_start + i * model.repeating_length : rep_start + (i + 1) * model.repeating_length]
                if len(block) < model.repeating_length:
                    break
                # Skalierungsfaktoren für Wiederholblock-Felder (z. B. DCV_SF)
                # stehen im Fixblock -> als sf_overrides durchreichen.
                module_result, _ = _decode_points(model.repeating_points, block, sf_overrides=fixed_raw)
                modules.append(module_result)
            data["_modules"] = modules

        return data

    async def async_read_all(self) -> dict[int, dict[str, Any]]:
        """Liest alle beim Discovery gefundenen Modelle aus."""
        result: dict[int, dict[str, Any]] = {}
        for model_id in list(self.models):
            try:
                data = await self.async_read_model(model_id)
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Fehler beim Lesen von SunSpec-Modell %s: %s", model_id, err)
                data = None
            if data is not None:
                result[model_id] = data
            await asyncio.sleep(0.05)
        return result

    async def async_close(self) -> None:
        async with self._lock:
            self._client.close()
