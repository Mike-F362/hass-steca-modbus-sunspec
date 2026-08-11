"""SunSpec Modbus reader.

Walks the SunSpec model chain once on connect (the same way
test_scripts/test_123.py does in `scan_sunspec()`) and then reads all
supported models cyclically (see sunspec_models.SUNSPEC_MODELS),
decoding values including their scale factor.

Model 123 is skipped on purpose (see sunspec_models.SKIP_MODELS): the
power limit is written exclusively through modbus_writer.py, using the
registers verified against the device.

Robustness: some registers inside an otherwise readable model answer
with a Modbus exception (seen on model 123, registers
WMaxLimPct/OutPFSet/VArWMaxPct -> exception 4). A block read then
fails entirely, because Modbus has no notion of partial success
within one response. So: a fast block read per model first, falling
back to single-register reads on failure. Missing registers decode
as "not available" (None) instead of failing the whole model read.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import math
import struct
from typing import Any, cast

from .modbus_hub import ModbusHub
from .sunspec_models import SKIP_MODELS, SUNSPEC_MODELS, SunSpecModel, SunSpecPoint

_LOGGER = logging.getLogger(__name__)

_NAN_U16 = 0xFFFF
_NAN_I16 = -0x8000
_NAN_U32 = 0xFFFFFFFF
_NAN_I32 = -0x80000000
_MAX_READ_COUNT = 123  # safe FC3 block size

# Key under which the undecoded register values are kept in a decoded model
# dict. Leading underscore, so it can never clash with a SunSpec point name.
RAW_KEY = "_raw"


class ByteOrderError(ConnectionError):
    """The device orders multi-register values in a way we cannot decode.

    Word order (CDAB) is handled, see WORD_ORDER_LITTLE. This is raised for
    the remaining case: bytes swapped *inside* each register (BADC), which no
    device seen so far produces and which would be guesswork to correct.
    """


# The name for the four common layouts numbers the bytes of a 32-bit
# big-endian value: A is the most significant, D the least.
#
#   ABCD  register0 = AB, register1 = CD   standard, what SunSpec mandates
#   CDAB  register0 = CD, register1 = AB   the two registers swapped
#
# Modbus itself fixes the byte order *within* a register (most significant
# byte first) but says nothing about how a 32-bit value is spread across two
# registers, which is why vendors differ. KOSTAL calls ABCD "big-endian
# (ABCD) Sunspec" and CDAB "little-endian (CDAB) Standard Modbus", the
# latter being the factory default.
WORD_ORDER_BIG = "abcd"
WORD_ORDER_LITTLE = "cdab"
WORD_ORDER_AUTO = "auto"
WORD_ORDERS = (WORD_ORDER_AUTO, WORD_ORDER_BIG, WORD_ORDER_LITTLE)

# "SunS", the SunSpec identifier, as two registers.
SUNS_MARKER = (0x5375, 0x6E53)
# The same four bytes with the two registers exchanged - what a device in
# CDAB mode returns if the setting applies to this field as well.
SUNS_MARKER_WORD_SWAPPED = (0x6E53, 0x5375)
# The same four bytes with the bytes exchanged inside each register (BADC).
# Not corrected, only recognised, so the error can say what was seen.
SUNS_MARKER_BYTE_SWAPPED = (0x7553, 0x536E)

# KOSTAL/Steca proprietary register holding the byte order setting:
# 0 = little-endian (CDAB), 1 = big-endian (ABCD). A plain 16-bit value, so
# its own reading cannot be affected by the setting it reports. Absent on
# other vendors' devices, hence best effort.
KOSTAL_REG_BYTE_ORDER = 5


@dataclass
class ModelLocation:
    """Where one SunSpec model sits in the register map."""

    model_id: int
    start_register: int  # first data register (after ID and L)
    length: int  # the L value: register count after the L register


def _to_signed(value: int, bits: int) -> int:
    if value >= (1 << (bits - 1)):
        return value - (1 << bits)
    return value


def _combine32(first: int, second: int, word_order: str = WORD_ORDER_BIG) -> int:
    """Join two registers into a 32-bit value, honouring the word order."""
    if word_order == WORD_ORDER_LITTLE:
        first, second = second, first
    return ((first & 0xFFFF) << 16) | (second & 0xFFFF)


def _decode_raw(
    point: SunSpecPoint,
    raw_words: list[int | None],
    word_order: str = WORD_ORDER_BIG,
    swap_strings: bool = False,
) -> Any:
    if any(w is None for w in raw_words):
        return None
    # Every element is an int past the guard above, but the guard is not a
    # narrowing form mypy understands.
    words = cast("list[int]", raw_words)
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
        v = _combine32(words[0], words[1], word_order)
        return None if v == _NAN_U32 else v
    if t == "acc32":
        return _combine32(words[0], words[1], word_order)
    if t == "int32":
        v = _to_signed(_combine32(words[0], words[1], word_order), 32)
        return None if v == _NAN_I32 else v
    if t == "bitfield32":
        v = _combine32(words[0], words[1], word_order)
        return None if v == _NAN_U32 else v
    if t == "float32":
        raw = _combine32(words[0], words[1], word_order)
        value = struct.unpack(">f", raw.to_bytes(4, "big"))[0]
        return None if math.isnan(value) else value
    if t == "string":
        if swap_strings:
            # Only when the identifier itself came back with its two
            # registers exchanged: that is direct evidence this device
            # swaps register pairs in text fields as well. Without that
            # evidence strings are left alone - KOSTAL documents the byte
            # order setting as applying to float-formatted registers.
            swapped: list[int] = []
            for i in range(0, len(words) - 1, 2):
                swapped += [words[i + 1], words[i]]
            if len(words) % 2:
                swapped.append(words[-1])
            words = swapped
        raw_bytes = b"".join(w.to_bytes(2, "big") for w in words)
        text = raw_bytes.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()
        return text or None
    _LOGGER.debug("Unknown SunSpec type '%s' for point '%s'", t, point.key)
    return None


def _decode_points(
    points: tuple[SunSpecPoint, ...],
    registers: list[int | None],
    sf_overrides: dict[str, Any] | None = None,
    word_order: str = WORD_ORDER_BIG,
    swap_strings: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Decode a register block against a point list, including scaling.

    Returns (result, raw). `raw` holds the unscaled values (including the
    *_SF points) and is needed when decoding the repeating block of model
    160, whose scale factors live in the fixed block but apply to fields
    in the repeating block (`sf_overrides`).
    """
    raw: dict[str, Any] = {}
    for p in points:
        words = registers[p.offset : p.offset + p.length]
        raw[p.key] = (
            _decode_raw(p, words, word_order, swap_strings)
            if len(words) == p.length
            else None
        )

    lookup = dict(sf_overrides or {})
    lookup.update(raw)

    result: dict[str, Any] = {}
    for p in points:
        value = raw.get(p.key)
        if p.sf:
            sf_value = lookup.get(p.sf)
            result[p.key] = (
                value * (10**sf_value)
                if value is not None and sf_value is not None
                else None
            )
        elif p.symbols:
            # An enum value that is not in the symbol table must NOT be
            # passed through raw: sensor.py turns points with symbols into
            # SensorDeviceClass.ENUM entities whose `options` are exactly
            # those symbols, and Home Assistant rejects any state outside
            # that list with a ValueError. In SunSpec, 0 on an enum16
            # conventionally means "not implemented", and vendor-specific
            # codes above the standard range appear too. Both become None
            # (state "unknown"); the undecoded number stays available in
            # `raw` and is exposed as the `raw_value` attribute, so the case
            # remains diagnosable.
            result[p.key] = p.symbols.get(value) if value is not None else None
        else:
            result[p.key] = value

    # Keep the undecoded values alongside the decoded ones. sensor.py reads
    # them for the `raw_value` attribute; the key is prefixed with "_" so it
    # can never collide with a SunSpec point name.
    result[RAW_KEY] = raw
    return result, raw


class SunSpecReader:
    """Async Modbus TCP reader for the SunSpec model chain (read only)."""

    def __init__(
        self,
        host: str,
        port: int,
        unit_id: int,
        base_register: int = 40000,
        hub: ModbusHub | None = None,
        word_order: str = WORD_ORDER_AUTO,
    ) -> None:
        self._host = host
        self._port = port
        self._unit_id = unit_id
        self._base_register = base_register
        # One connection is shared with the writer. Opening a second session
        # to the same inverter made every write fail with ILLEGAL DATA
        # ADDRESS while reads on the first session kept working - see
        # modbus_hub.py for the full story.
        self._hub = hub or ModbusHub(host, port, unit_id)
        # Models this integration can decode.
        self._configured_word_order = word_order
        # Resolved during discovery; "auto" is never left in place.
        self.word_order = (
            WORD_ORDER_BIG if word_order == WORD_ORDER_AUTO else word_order
        )
        # How the word order was arrived at, for the diagnostic sensor.
        self.word_order_source = "default"
        # Set only when the identifier itself arrived with its registers
        # exchanged. See the string branch in _decode_raw for why that
        # distinction matters.
        self.swap_string_words = False
        self.models: dict[int, ModelLocation] = {}
        # Every model the device advertises, decodable or not. Model 123 is
        # in here but not in `models`: it is write-only, handled by
        # modbus_writer, which needs its address from this dict.
        self.chain: dict[int, ModelLocation] = {}

    @property
    def hub(self) -> ModbusHub:
        """The shared connection, so the writer can reuse it."""
        return self._hub

    async def _read_block(self, address: int, count: int) -> list[int] | None:
        result = await self._hub.read_holding_registers(address, count)
        if result is None:
            return None
        return list(result.registers)

    async def _read_individually(self, start: int, length: int) -> list[int | None]:
        values: list[int | None] = []
        for offset in range(length):
            reg = await self._read_block(start + offset, 1)
            values.append(reg[0] if reg else None)
            await asyncio.sleep(0.01)
        return values

    async def _read_kostal_word_order(self) -> str | None:
        """Ask a KOSTAL/Steca device which word order it is set to.

        Register 5 is a plain 16-bit value, so reading it cannot itself be
        garbled by the setting it reports - unlike inferring the order from a
        32-bit value. Other vendors do not have this register; anything
        outside {0, 1} is therefore treated as "not this kind of device".
        """
        block = await self._read_block(KOSTAL_REG_BYTE_ORDER, 1)
        if not block:
            return None
        value = block[0]
        if value == 0:
            return WORD_ORDER_LITTLE
        if value == 1:
            return WORD_ORDER_BIG
        return None

    async def _detect_word_order(self, marker: tuple[int, ...]) -> None:
        """Settle on a word order and record where the answer came from."""
        if self._configured_word_order != WORD_ORDER_AUTO:
            self.word_order = self._configured_word_order
            self.word_order_source = "configured"
            return

        # The identifier itself is the strongest signal when it is swapped:
        # the device is demonstrably exchanging registers.
        if marker == SUNS_MARKER_WORD_SWAPPED:
            self.word_order = WORD_ORDER_LITTLE
            self.word_order_source = "SunSpec identifier (registers swapped)"
            self.swap_string_words = True
        else:
            from_device = await self._read_kostal_word_order()
            if from_device is not None:
                self.word_order = from_device
                self.word_order_source = f"KOSTAL register {KOSTAL_REG_BYTE_ORDER}"
            else:
                self.word_order = WORD_ORDER_BIG
                self.word_order_source = "default (SunSpec mandates ABCD)"

        if self.word_order == WORD_ORDER_LITTLE:
            _LOGGER.warning(
                "The inverter delivers 32-bit values in little-endian (CDAB) "
                "word order, source: %s. They are swapped back while "
                "decoding, so readings are correct - but SunSpec mandates "
                "big-endian (ABCD), and other tools reading this device may "
                "not compensate. On KOSTAL and Steca inverters the setting is "
                "Settings > Modbus/Sunspec (TCP).",
                self.word_order_source,
            )
        else:
            _LOGGER.debug(
                "Word order %s, source: %s", self.word_order, self.word_order_source
            )

    async def _find_marker(self) -> int:
        """Locate the "SunS" identifier and return the register after it.

        Two devices, two base addresses: the identifier sits at 40000 on some
        and at 40001 on others, so both are tried. An identifier that reads
        with its two registers exchanged still identifies a SunSpec device -
        it just tells us the word order along the way.
        """
        last_read: tuple[int, ...] | None = None
        for base in (self._base_register, self._base_register + 1):
            header = await self._read_block(base, 2)
            if header is None:
                continue
            words = tuple(header[:2])
            if words in (SUNS_MARKER, SUNS_MARKER_WORD_SWAPPED):
                await self._detect_word_order(words)
                return base + 2
            last_read = words
            if words == SUNS_MARKER_BYTE_SWAPPED:
                raise ByteOrderError(
                    f"The device answers at register {base} with the SunSpec "
                    f"identifier byte-swapped inside each register "
                    f"({words[0]:#06x} {words[1]:#06x} instead of "
                    f"{SUNS_MARKER[0]:#06x} {SUNS_MARKER[1]:#06x}). That is "
                    "BADC ordering, which this integration does not correct "
                    "because no device is known to need it. Please open an "
                    "issue with this message."
                )

        if last_read is None:
            raise ConnectionError(
                "SunSpec base identifier not readable at register "
                f"{self._base_register} or {self._base_register + 1}. "
                "Is Modbus TCP enabled on the device?"
            )
        raise ConnectionError(
            f"No SunSpec identifier at register {self._base_register}: read "
            f"{last_read[0]:#06x} {last_read[1]:#06x}, expected "
            f"{SUNS_MARKER[0]:#06x} {SUNS_MARKER[1]:#06x}. The device speaks "
            "Modbus, but not SunSpec at this address."
        )

    async def async_discover(self) -> dict[int, ModelLocation]:
        """Walk the SunSpec model chain.

        `self.chain` ends up holding every model the device advertises,
        `self.models` only those this integration can decode. The full chain
        is what lets the writer locate the control block instead of assuming
        a fixed address - see modbus_writer.
        """
        # No lock here: the hub serialises every request already.
        current = await self._find_marker()

        chain: dict[int, ModelLocation] = {}
        models: dict[int, ModelLocation] = {}
        while True:
            hdr = await self._read_block(current, 2)
            if hdr is None:
                break
            model_id, model_length = hdr[0], hdr[1]
            if model_id in (0, 0xFFFF) or model_length == 0:
                break
            location = ModelLocation(model_id, current + 2, model_length)
            chain[model_id] = location
            _LOGGER.debug(
                "SunSpec model %s at register %s (data %s, length %s)%s",
                model_id,
                current,
                location.start_register,
                model_length,
                "" if model_id in SUNSPEC_MODELS else " - not decoded",
            )
            if model_id in SUNSPEC_MODELS and model_id not in SKIP_MODELS:
                models[model_id] = location
            current += model_length + 2
            await asyncio.sleep(0.05)

        self.chain = chain
        self.models = models
        return models

    async def async_read_model(self, model_id: int) -> dict[str, Any] | None:
        """Read and decode one previously discovered model."""
        loc = self.models.get(model_id)
        model: SunSpecModel | None = SUNSPEC_MODELS.get(model_id)
        if loc is None or model is None:
            return None

        length = min(loc.length, _MAX_READ_COUNT)
        whole_block = await self._read_block(loc.start_register, length)
        registers: list[int | None] | None = (
            list(whole_block) if whole_block is not None else None
        )
        if registers is None or len(registers) < model.fixed_length:
            registers = await self._read_individually(loc.start_register, loc.length)

        if registers is None:
            return None

        fixed = registers[: model.fixed_length]
        data, fixed_raw = _decode_points(
            model.points,
            fixed,
            word_order=self.word_order,
            swap_strings=self.swap_string_words,
        )

        if model.count_field and model.repeating_points and model.repeating_length:
            count_raw = data.get(model.count_field) or 0
            try:
                count = int(count_raw)
            except (TypeError, ValueError):
                count = 0
            modules: list[dict[str, Any]] = []
            rep_start = model.fixed_length
            for i in range(count):
                block = registers[
                    rep_start + i * model.repeating_length : rep_start
                    + (i + 1) * model.repeating_length
                ]
                if len(block) < model.repeating_length:
                    break
                # Scale factors for repeating-block fields (e.g. DCV_SF) live in
                # the fixed block -> pass them in as sf_overrides.
                module_result, _ = _decode_points(
                    model.repeating_points,
                    block,
                    sf_overrides=fixed_raw,
                    word_order=self.word_order,
                    swap_strings=self.swap_string_words,
                )
                modules.append(module_result)
            data["_modules"] = modules

        return data

    async def async_read_all(self) -> dict[int, dict[str, Any]]:
        """Read every model found during discovery."""
        result: dict[int, dict[str, Any]] = {}
        for model_id in list(self.models):
            try:
                data = await self.async_read_model(model_id)
            except Exception as err:
                _LOGGER.warning(
                    "Fehler beim Lesen von SunSpec-Modell %s: %s", model_id, err
                )
                data = None
            if data is not None:
                result[model_id] = data
            await asyncio.sleep(0.05)
        return result

    async def async_close(self) -> None:
        """Close the shared connection."""
        await self._hub.async_close()
