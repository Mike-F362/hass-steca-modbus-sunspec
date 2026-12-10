"""Tests for the SunSpec chain walk, byte order and register derivation.

The write registers used to be constants taken from one device. They are now
read off the model chain, because the chain differs between devices: a KOSTAL
PLENTICORE advertises model 203 that the Steca does not have.

PLENTICORE_CHAIN below is reconstructed from the start addresses published in
"PIKO IQ/PLENTICORE - KOSTAL Interface description MODBUS (TCP) & SunSpec",
revision 2.9 of 17.07.2026, section 4.3:

    model      1    103    113    120    123    160    203    802  65535
    doc      40003  40071  40123  40185  40213  40239  40309  40416  40480

The document counts one higher than the register the header actually sits on,
which the chain below reproduces: every header address is the documented
number minus one, and the walk closes exactly on the documented end model at
40480. That is the evidence that model 123 has its data block at 40214 on the
KOSTAL platform too - and therefore that WMaxLimPct is at 40217 and
WMaxLim_Ena at 40221 there, the two addresses verified on the Steca.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.steca_modbus.modbus_reader import (
    SUNS_MARKER,
    SUNS_MARKER_BYTE_SWAPPED,
    SUNS_MARKER_WORD_SWAPPED,
    WORD_ORDER_BIG,
    WORD_ORDER_LITTLE,
    ByteOrderError,
    ModelLocation,
    SunSpecReader,
    _combine32,
)
from custom_components.steca_modbus.modbus_writer import (
    REG_WMAXLIMPCT,
    REG_WMAXLIMPCT_ENA,
    ModbusWriter,
)

# (model_id, length) in chain order, as a PLENTICORE advertises them.
PLENTICORE_CHAIN = [
    (1, 66),
    (103, 50),
    (113, 60),
    (120, 26),
    (123, 24),
    (160, 68),
    (203, 105),
    (802, 62),
]

# The Steca 7013 reports the same chain without the meter model.
STECA_CHAIN = [(m, n) for m, n in PLENTICORE_CHAIN if m != 203]

# KOSTAL/Steca register holding the device's byte order setting
# (0 = CDAB, 1 = ABCD). The reader must not take it for the SunSpec block.
KOSTAL_REG_BYTE_ORDER = 5


def build_registers(chain, *, base=40000, marker=SUNS_MARKER):
    """Lay a model chain out in a register map, the way a device would."""
    regs = {base: marker[0], base + 1: marker[1]}
    cursor = base + 2
    for model_id, length in chain:
        regs[cursor] = model_id
        regs[cursor + 1] = length
        cursor += 2 + length
    regs[cursor] = 0xFFFF
    regs[cursor + 1] = 0
    return regs


def make_reader(registers, *, base=40000):
    """Build a reader whose hub serves a fixed register map."""
    hub = MagicMock()

    async def read(address, count):
        if any(address + i not in registers for i in range(count)):
            return None
        result = MagicMock()
        result.registers = [registers[address + i] for i in range(count)]
        return result

    hub.read_holding_registers = AsyncMock(side_effect=read)
    hub.async_close = AsyncMock()
    return SunSpecReader("192.0.2.10", 1502, 71, base_register=base, hub=hub)


# -- The marker ---------------------------------------------------------------


async def test_marker_at_the_base_register():
    reader = make_reader(build_registers(STECA_CHAIN))
    await reader.async_discover()
    assert 103 in reader.models


async def test_marker_one_register_further_up():
    """Some devices put the identifier at 40001 instead of 40000."""
    reader = make_reader(build_registers(STECA_CHAIN, base=40001))
    await reader.async_discover()
    assert 103 in reader.models


async def test_bytes_swapped_inside_registers_is_refused():
    """BADC is recognised but not corrected - that would be guesswork."""
    registers = build_registers(STECA_CHAIN, marker=SUNS_MARKER_BYTE_SWAPPED)
    reader = make_reader(registers)

    with pytest.raises(ByteOrderError) as excinfo:
        await reader.async_discover()
    assert "BADC" in str(excinfo.value)


async def test_unreadable_base_asks_about_modbus():
    reader = make_reader({})
    with pytest.raises(ConnectionError) as excinfo:
        await reader.async_discover()
    assert "Modbus" in str(excinfo.value)
    assert not isinstance(excinfo.value, ByteOrderError)


async def test_foreign_device_is_not_reported_as_byte_order():
    """Modbus answers, but it is not a SunSpec device - a different fault."""
    reader = make_reader({40000: 0x1234, 40001: 0x5678, 40001 + 1: 0})
    with pytest.raises(ConnectionError) as excinfo:
        await reader.async_discover()
    assert not isinstance(excinfo.value, ByteOrderError)
    assert "not SunSpec" in str(excinfo.value)


# -- Walking the chain --------------------------------------------------------


async def test_unknown_model_does_not_stop_the_walk():
    """REGRESSION: model 203 sits between 160 and 802 on a PLENTICORE.

    Stopping at the first model this integration cannot decode would hide
    the battery model behind it.
    """
    reader = make_reader(build_registers(PLENTICORE_CHAIN))
    await reader.async_discover()

    assert 203 in reader.chain, "the walk did not reach the meter model"
    assert 203 not in reader.models, "203 has no definition and must not be read"
    assert 802 in reader.models, "the walk stopped before the battery model"


async def test_model_123_is_in_the_chain_but_not_read():
    reader = make_reader(build_registers(STECA_CHAIN))
    await reader.async_discover()
    assert 123 in reader.chain
    assert 123 not in reader.models


async def test_chain_matches_the_kostal_document():
    """The reconstructed chain has to close on the documented end model."""
    registers = build_registers(PLENTICORE_CHAIN)
    reader = make_reader(registers)
    await reader.async_discover()

    # Header addresses are the documented numbers minus one.
    documented = {
        1: 40003,
        103: 40071,
        113: 40123,
        120: 40185,
        123: 40213,
        160: 40239,
        203: 40309,
        802: 40416,
    }
    for model_id, doc_address in documented.items():
        header = reader.chain[model_id].start_register - 2
        assert header == doc_address - 1, f"model {model_id} sits at {header}"

    # The end model header is the last thing the chain writes, and it has to
    # land on the documented 40480 under the same minus-one rule.
    end_header = max(registers) - 1
    assert end_header == 40480 - 1, f"end model sits at {end_header}"


# -- Deriving the control registers -------------------------------------------


def make_writer():
    hub = MagicMock()
    hub.async_close = AsyncMock()
    return ModbusWriter("192.0.2.10", 1502, 71, hub=hub)


async def test_addresses_derived_from_the_steca_chain():
    reader = make_reader(build_registers(STECA_CHAIN))
    await reader.async_discover()
    writer = make_writer()

    assert writer.apply_sunspec_layout(reader.chain) is True
    assert writer.limit_register == 40217
    assert writer.enable_register == 40221
    assert writer.addresses_discovered is True


async def test_addresses_derived_from_the_plenticore_chain():
    """The core claim: the KOSTAL platform yields the very same addresses.

    Model 203 comes after 123 in the chain, so it cannot shift the control
    block - and the derivation reproduces the addresses verified on the Steca.
    """
    reader = make_reader(build_registers(PLENTICORE_CHAIN))
    await reader.async_discover()
    writer = make_writer()

    writer.apply_sunspec_layout(reader.chain)
    assert (writer.limit_register, writer.enable_register) == (40217, 40221)


async def test_a_shifted_chain_shifts_the_registers():
    """The point of deriving: a different layout must give different addresses."""
    shifted = [(1, 66), (103, 50), (123, 24)]
    reader = make_reader(build_registers(shifted))
    await reader.async_discover()
    writer = make_writer()

    writer.apply_sunspec_layout(reader.chain)
    data_start = reader.chain[123].start_register
    assert writer.limit_register == data_start + 3
    assert writer.enable_register == data_start + 7
    assert writer.limit_register != 40217, "this chain must not land on the default"


def test_without_model_123_the_defaults_stay():
    writer = make_writer()
    assert writer.apply_sunspec_layout({}) is False
    assert writer.limit_register == REG_WMAXLIMPCT
    assert writer.enable_register == REG_WMAXLIMPCT_ENA
    assert writer.addresses_discovered is False


def test_truncated_model_123_is_refused():
    """A block too short to contain WMaxLim_Ena must not be trusted."""
    writer = make_writer()
    chain = {123: ModelLocation(123, 40214, 4)}
    assert writer.apply_sunspec_layout(chain) is False
    assert writer.addresses_discovered is False
    assert writer.limit_register == REG_WMAXLIMPCT


def test_the_fallback_constants_match_the_verified_device():
    """Pins the addresses probe_write.py established on the Steca 7013."""
    assert REG_WMAXLIMPCT == 40217
    assert REG_WMAXLIMPCT_ENA == 40221


# -- Word order ---------------------------------------------------------------
#
# CDAB means the two *registers* of a 32-bit value are exchanged; the bytes
# inside each register stay big-endian, because Modbus fixes that on the wire.
# An earlier version of this integration assumed CDAB meant byte-swapping
# inside the register, which is BADC and a different thing entirely.


def test_combine32_big_endian():
    assert _combine32(0x1234, 0x5678, WORD_ORDER_BIG) == 0x12345678


def test_combine32_little_endian_swaps_the_registers():
    assert _combine32(0x5678, 0x1234, WORD_ORDER_LITTLE) == 0x12345678


def test_combine32_defaults_to_what_sunspec_mandates():
    assert _combine32(0x1234, 0x5678) == 0x12345678


@pytest.mark.parametrize("word_order", [WORD_ORDER_BIG, WORD_ORDER_LITTLE])
def test_a_32_bit_value_survives_both_orders(word_order):
    """The same number, laid out the way each kind of device would send it."""
    value = 28_550_800  # a plausible lifetime yield in Wh
    high, low = (value >> 16) & 0xFFFF, value & 0xFFFF
    registers = (high, low) if word_order == WORD_ORDER_BIG else (low, high)
    assert _combine32(*registers, word_order) == value


async def test_word_swapped_identifier_selects_cdab():
    """A swapped identifier is proof, not a reason to give up."""
    registers = build_registers(STECA_CHAIN, marker=SUNS_MARKER_WORD_SWAPPED)
    reader = make_reader(registers)

    await reader.async_discover()

    assert reader.word_order == WORD_ORDER_LITTLE
    assert reader.swap_string_words is True
    # The chain is 16-bit throughout, so it still walks.
    assert 103 in reader.models


async def test_kostal_register_5_does_not_swap_the_sunspec_values():
    """REGRESSION: the real Steca 7013 reports CDAB in register 5.

    Its SunSpec block still delivers ABCD - the identifier reads normally and
    a lifetime yield such as 0x01B3A690 (28,550,800 Wh) only makes sense
    unswapped. Trusting register 5 turned it into 0xA69001B3, about 2.8 GWh,
    and put that jump into the energy statistics.
    """
    registers = build_registers(STECA_CHAIN)
    registers[KOSTAL_REG_BYTE_ORDER] = 0  # what the Steca reports
    reader = make_reader(registers)
    await reader.async_discover()

    inverter = reader.models[103]
    for offset in range(inverter.length):
        registers[inverter.start_register + offset] = 0
    registers[inverter.start_register + 22] = 0x01B3  # WH, high word
    registers[inverter.start_register + 23] = 0xA690  # WH, low word
    data = await reader.async_read_model(103)

    assert reader.word_order == WORD_ORDER_BIG
    assert reader.swap_string_words is False
    assert data["WH"] == 28_550_800


async def test_a_normal_identifier_means_abcd():
    """SunSpec mandates ABCD; only a swapped identifier proves otherwise."""
    reader = make_reader(build_registers(STECA_CHAIN))
    await reader.async_discover()
    assert reader.word_order == WORD_ORDER_BIG
    assert reader.word_order_source.startswith("SunSpec identifier")


async def test_a_configured_order_beats_detection():
    """The manual override exists for when detection gets it wrong."""
    registers = build_registers(STECA_CHAIN, marker=SUNS_MARKER_WORD_SWAPPED)
    hub = MagicMock()

    async def read(address, count):
        if any(address + i not in registers for i in range(count)):
            return None
        result = MagicMock()
        result.registers = [registers[address + i] for i in range(count)]
        return result

    hub.read_holding_registers = AsyncMock(side_effect=read)
    reader = SunSpecReader("192.0.2.10", 1502, 71, hub=hub, word_order=WORD_ORDER_BIG)
    await reader.async_discover()

    assert reader.word_order == WORD_ORDER_BIG
    assert reader.word_order_source == "configured"
