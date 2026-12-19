"""Build 10 Mbit/s Ethernet Manchester programs for the frozen RTL."""

import argparse
from zlib import crc32

from assembler import Assembler
from burst_program import burst_transfer, configure_burst
from uart_program import (
    HALT, MAX_DATA_BYTES, branch_bit, branch_data_end, branch_eq, branch_pin,
    call, data_read, data_read_indexed, data_seek, data_write, data_write_indexed, drive, jump, load_byte,
    print_upload, sample_in, set_pins, wait_clocks, wait_edge,
)

TX = 0
RX, READBACK, READY, DONE, SFD = 0, 2, 4, 5, 6
CRC_ZERO, CRC_ONE, CRC_OK = 1, 3, 7
HALF_BIT_CLOCKS = 3  # 50 ns at a 60 MHz core clock.
MAX_PAYLOAD_BYTES = MAX_DATA_BYTES // 2
READBACK_CLOCKS = 12
CRC_POLYNOMIAL = bytes.fromhex("04 C1 1D B7")
CRC_RESIDUE = bytes.fromhex("38 FB 22 84")
CRC_FEEDBACK_MASK = (1 << CRC_ZERO) | (1 << CRC_ONE)
# Fixed minimum-size lab reply. Alternating payload runs keep the digital
# Manchester waveform compact; the last four bytes are its checked FCS.
RESPONDER_FRAME = bytes.fromhex(
    "aaaaaaaaaaaaaaaa5a555555555555555555555555555555abaaaaaaaaaaaaaaaaaaaaaa"
    "54555555555555555555555555b5aaaaaaaa54555555555555555555"
)
REPEAT_LOCAL_MAC = b"\xaa" * 6
REPEAT_PEER_MAC = b"\xaa" * 5 + b"\xab"
REPEAT_REPLY_PREFIX = REPEAT_PEER_MAC + REPEAT_LOCAL_MAC + b"\xaa\xaa" + b"\xaa" * 45
REPEAT_REPLY_VALUES = (0xE6, 0xAF)


def repeated_reply(command_bit):
    """The selected lab response echoes the command bit in its final payload octet."""
    body = REPEAT_REPLY_PREFIX + bytes([REPEAT_REPLY_VALUES[command_bit]])
    return body + crc32(body).to_bytes(4, "little")


def ethernet_manchester_tx(length):
    """Encode raw bytes in-place, then transmit the half-bit levels in one burst."""
    if type(length) is not int or not 1 <= length <= MAX_PAYLOAD_BYTES:
        raise ValueError(f"Manchester TX requires 1–{MAX_PAYLOAD_BYTES} raw bytes")

    program = Assembler(pins={"TX": TX})
    source_index, raw_byte = 0, 1
    # Raw bytes start at buffer[length]. Two output bytes replace each input
    # byte, from buffer[0] upward. The next unread input remains untouched.
    program.emit(load_byte(0), 0xC00008 | source_index, data_seek(0))
    program.label("encode_byte")
    program.emit(data_read_indexed(source_index, base=length, advance=True),
                 0xC00008 | raw_byte)
    program.target(call, "low_nibble")
    program.emit(data_write(), 0xC00000 | raw_byte)
    program.target(call, "high_nibble")
    program.emit(data_write(), 0xC00000 | source_index)
    program.target(branch_eq, "transmit", length)
    program.target(jump, "encode_byte")

    program.label("transmit")
    program.emit(data_seek(0), *configure_burst(HALF_BIT_CLOCKS, tx=program.pin("TX")),
                 burst_transfer(2 * length, timed_tx=True), HALT)

    def encode_nibble(name, start_bit, count, symbols):
        """Emit a decision tree that maps four raw bits to eight line levels."""
        if count == 4:
            program.emit(load_byte(symbols), 0xA40000)  # Return.
            return

        # Ethernet sends each byte LSB first. A zero falls at mid-bit and
        # a one rises. The burst shifts each encoded byte MSB first.
        one_label = f"{name}_bit_{count}_{symbols}_one"
        program.target(branch_bit, one_label, start_bit + count, 1)
        encode_nibble(name, start_bit, count + 1, (symbols << 2) | 0b10)
        program.label(one_label)
        encode_nibble(name, start_bit, count + 1, (symbols << 2) | 0b01)

    program.label("low_nibble")
    encode_nibble("low", 0, 0, 0)
    program.label("high_nibble")
    encode_nibble("high", 4, 0, 0)
    return program.assemble()


def manchester_upload(payload):
    """Return the encoder instructions and a buffer containing unencoded bytes."""
    payload = bytes(payload)
    return ethernet_manchester_tx(len(payload)), bytes(len(payload)) + payload


def _emit_crc32(program):
    """Process the entire wire-order data buffer into scratch registers 0–3.

    Keep the complemented, left-shifting CRC state directly. With this
    representation the seed is zero, the inserted low bit is one, and
    feedback occurs when the old top bit equals the input bit.
    """
    message, marker = 4, 5
    program.emit(set_pins(CRC_FEEDBACK_MASK, enables=CRC_FEEDBACK_MASK,
                          levels=1 << CRC_ONE), 0x880000, 0x890000, data_seek(0))
    program.label("crc_next_byte")
    program.target(branch_data_end, "crc_complete")
    program.emit(data_read(), 0xC00008 | message, load_byte(1), 0xC00008 | marker)
    program.label("crc_bit")
    program.emit(0xC00000 | message)
    program.target(branch_bit, "crc_input_one", 7, 1)
    program.emit(0xC00000)
    program.target(branch_bit, "crc_feedback", 7, 0)
    program.target(jump, "crc_shift_only")
    program.label("crc_input_one")
    program.emit(0xC00000)
    program.target(branch_bit, "crc_feedback", 7, 1)
    program.label("crc_shift_only")
    program.target(call, "crc_shift_state")
    program.target(jump, "crc_advance")
    program.label("crc_feedback")
    program.target(call, "crc_shift_state")
    # Rotate each byte through eight positions, inverting only the taps
    # selected by the polynomial. The rotations are shared subroutines;
    # no lookup table or arithmetic operation is needed.
    for register, mask in enumerate(CRC_POLYNOMIAL):
        program.emit(0xC00000 | register)
        for bit in range(7, -1, -1):
            program.target(call, "crc_invert_rotate" if mask & (1 << bit) else "crc_rotate")
        program.emit(0xC00008 | register)
    program.label("crc_advance")
    program.emit(0xC00000 | message, sample_in(CRC_ZERO), 0xC00008 | message,
                 0xC00000 | marker, sample_in(CRC_ZERO), 0xC00008 | marker)
    program.target(branch_eq, "crc_next_byte", 0)
    program.target(jump, "crc_bit")
    program.label("crc_complete")


def _emit_crc32_subroutines(program):
    """Shift the four-byte state or rotate a single byte through pin feedback."""
    program.label("crc_shift_state")
    for register in range(3):
        program.emit(0xC00000 | (register + 1))
        program.target(branch_bit, f"crc_carry_{register}", 7, 1)
        program.emit(0xC00000 | register, sample_in(CRC_ZERO))
        program.target(jump, f"crc_save_{register}")
        program.label(f"crc_carry_{register}")
        program.emit(0xC00000 | register, sample_in(CRC_ONE))
        program.label(f"crc_save_{register}")
        program.emit(0xC00008 | register)
    program.emit(0xC00003, sample_in(CRC_ONE), 0xC0000B, 0xA40000)
    _emit_crc_rotate_subroutines(program)


def _emit_crc_rotate_subroutines(program):
    for label, low, high in (("crc_rotate", CRC_ZERO, CRC_ONE),
                             ("crc_invert_rotate", CRC_ONE, CRC_ZERO)):
        program.label(label)
        program.target(branch_bit, f"{label}_high", 7, 1)
        program.emit(sample_in(low), 0xA40000)
        program.label(f"{label}_high")
        program.emit(sample_in(high), 0xA40000)


def _emit_filtered_crc32(program, *, arbitrary=False, local_mac=None):
    """Process frame bytes after a matched destination or MAC pair."""
    mask, original, value, feedback, message, marker, index = range(7)
    configured = local_mac is not None
    seed = int(f"{crc32(local_mac if configured else REPEAT_LOCAL_MAC + REPEAT_PEER_MAC):032b}"[::-1], 2)
    program.emit(set_pins(CRC_FEEDBACK_MASK, enables=CRC_FEEDBACK_MASK,
                          levels=1 << CRC_ONE), data_seek(0))
    if configured:
        # Keep the source and payload intact. The checked destination
        # serves as storage for the received FCS, and the original FCS
        # region becomes the CRC accumulator for both passes.
        program.emit(0x8B0000)
        program.label("configured_save_fcs")
        program.emit(data_read_indexed(index, base=60, advance=True), data_write(), 0xC00000 | index)
        program.target(branch_eq, "configured_seed", 4)
        program.target(jump, "configured_save_fcs")
        program.label("configured_seed")
        program.emit(data_seek(60))
        for byte in seed.to_bytes(4, "big"):
            program.emit(load_byte(byte), data_write())
        program.emit(data_seek(0), 0x8B0006)
    else:
        # The checked header is no longer needed. Use it for a four-byte
        # CRC state, an appended one carry, and the four polynomial bytes.
        for byte in seed.to_bytes(4, "big") + b"\x80" + CRC_POLYNOMIAL:
            program.emit(load_byte(byte), data_write())
    if arbitrary and not configured:
        # Both passes process only the 48 bytes after the checked MACs and
        # before the FCS. The sequential pointer is reserved as a mode flag.
        program.emit(0x8B000C)
    elif not configured:
        program.emit(data_seek(12))
    program.label("filtered_crc_byte")
    if arbitrary:
        program.emit(0xC00007)
        program.target(branch_eq, "filtered_crc_complete", 60)
        program.emit(data_read_indexed(7, advance=True))
    else:
        program.target(branch_data_end, "filtered_crc_complete")
        program.emit(data_read())
    program.emit(0xC00008 | message, load_byte(1), 0xC00008 | marker)
    program.label("filtered_crc_bit")
    if arbitrary:
        program.emit(load_byte(60 if configured else 0), 0xC00008 | index)
    else:
        program.emit(0x8B0000)
    program.emit(0xC00000 | message)
    program.target(branch_bit, "filtered_input_one", 7, 1)
    program.emit(data_read_indexed(index))
    program.target(branch_bit, "filtered_feedback", 7, 0)
    program.target(jump, "filtered_no_feedback")
    program.label("filtered_input_one")
    program.emit(data_read_indexed(index))
    program.target(branch_bit, "filtered_feedback", 7, 1)
    program.label("filtered_no_feedback")
    program.emit(load_byte(0))
    program.target(jump, "filtered_save_feedback")
    program.label("filtered_feedback")
    program.emit(load_byte(1))
    program.label("filtered_save_feedback")
    program.emit(0xC00008 | feedback)
    program.label("filtered_state_byte")
    if configured:
        program.emit(0xC00000 | index)
        program.target(branch_eq, "filtered_carry", 63)
    program.emit(data_read_indexed(index, base=1))
    program.target(branch_bit, "filtered_carry", 7, 1)
    program.emit(data_read_indexed(index), sample_in(CRC_ZERO))
    program.target(jump, "filtered_shifted")
    program.label("filtered_carry")
    program.emit(data_read_indexed(index), sample_in(CRC_ONE))
    program.label("filtered_shifted")
    program.emit(0xC00008 | value, 0xC00000 | feedback)
    program.target(branch_eq, "filtered_store", 0)
    if configured:
        program.emit(0xC00000 | index)
        program.target(branch_bit, "configured_polynomial_high", 1, 1)
        program.target(branch_bit, "configured_polynomial_1", 0, 1)
        program.emit(load_byte(CRC_POLYNOMIAL[0]))
        program.target(jump, "configured_polynomial_ready")
        program.label("configured_polynomial_1")
        program.emit(load_byte(CRC_POLYNOMIAL[1]))
        program.target(jump, "configured_polynomial_ready")
        program.label("configured_polynomial_high")
        program.target(branch_bit, "configured_polynomial_3", 0, 1)
        program.emit(load_byte(CRC_POLYNOMIAL[2]))
        program.target(jump, "configured_polynomial_ready")
        program.label("configured_polynomial_3")
        program.emit(load_byte(CRC_POLYNOMIAL[3]))
        program.label("configured_polynomial_ready")
    else:
        program.emit(data_read_indexed(index, base=5))
    program.emit(0xC00008 | mask, 0xC00008 | original)
    program.label("filtered_xor_bit")
    program.emit(0xC00000 | mask)
    program.target(branch_bit, "filtered_xor_one", 7, 1)
    program.emit(sample_in(CRC_ZERO), 0xC00008 | mask, 0xC00000 | value)
    if arbitrary:
        program.target(branch_bit, "filtered_append_one", 7, 1)
        program.target(jump, "filtered_append_zero")
        program.label("filtered_xor_one")
        program.emit(sample_in(CRC_ONE), 0xC00008 | mask, 0xC00000 | value)
        program.target(branch_bit, "filtered_append_zero", 7, 1)
        program.label("filtered_append_one")
        program.emit(sample_in(CRC_ONE))
        program.target(jump, "filtered_xor_save")
        program.label("filtered_append_zero")
        program.emit(sample_in(CRC_ZERO))
    else:
        program.target(call, "crc_rotate")
        program.target(jump, "filtered_xor_save")
        program.label("filtered_xor_one")
        program.emit(sample_in(CRC_ONE), 0xC00008 | mask, 0xC00000 | value)
        program.target(call, "crc_invert_rotate")
    program.label("filtered_xor_save")
    program.emit(0xC00008 | value, 0xC00000 | mask)
    program.target(lambda target: 0xC80000 | (original << 7) | (target & 0x7F) |
                   ((target & 0x80) << 3), "filtered_store")
    program.target(jump, "filtered_xor_bit")
    program.label("filtered_store")
    program.emit(0xC00000 | value, data_write_indexed(index, advance=True), 0xC00000 | index)
    program.target(branch_eq, "filtered_advance", 64 if configured else 4)
    program.target(jump, "filtered_state_byte")
    program.label("filtered_advance")
    program.emit(0xC00000 | message, sample_in(CRC_ZERO), 0xC00008 | message,
                 0xC00000 | marker, sample_in(CRC_ZERO), 0xC00008 | marker)
    program.target(branch_eq, "filtered_crc_byte", 0)
    program.target(jump, "filtered_crc_bit")
    program.label("filtered_crc_complete")
    if not arbitrary:
        program.emit(data_seek(0))


def _wire_order_bytes(payload):
    """Represent each Ethernet octet with its first wire bit in bit 7."""
    return bytes(int(f"{byte:08b}"[::-1], 2) for byte in payload)


def _append_crc32(program):
    _emit_crc32(program)
    for register in range(4):
        program.emit(0xC00000 | register, data_write())
    program.emit(set_pins(CRC_FEEDBACK_MASK, enables=0, levels=0))


def crc32_generate_upload(payload):
    """Compute and append a four-byte FCS, then send it on READBACK."""
    payload = bytes(payload)
    if len(payload) > MAX_DATA_BYTES - 4:
        raise ValueError("CRC generation requires at most 60 body bytes")
    # Store each original byte in wire order, as produced by the receiver.
    data = _wire_order_bytes(payload)
    program = Assembler()
    _append_crc32(program)
    program.emit(drive(1, 1, DONE), data_seek(len(payload)),
                 *configure_burst(READBACK_CLOCKS, tx=READBACK),
                 burst_transfer(4, timed_tx=True), HALT)
    _emit_crc32_subroutines(program)
    return program.assemble(), data


def ethernet_frame_upload(body):
    """Generate the FCS and transmit a continuous minimum-size Ethernet frame."""
    body = bytes(body)
    if len(body) != MAX_DATA_BYTES - 4:
        raise ValueError("Ethernet frame TX requires exactly 60 body bytes (excluding FCS)")

    program = Assembler(pins={"TX": TX})
    tx = program.pin("TX")
    _append_crc32(program)
    program.emit(data_seek(0), drive(0, 2, tx))

    # The alternating preamble runs have six clocks between transitions.
    # The last low run in each subroutine reserves two clocks for RET and
    # CALL (or RET and WAIT at the start of the delimiter).
    for _ in range(7):
        program.target(call, "preamble_byte")
    program.emit(wait_clocks(1))
    # SFD = 0xD5, sent LSB first: 1,0,1,0,1,0,1,1.
    program.emit(*(drive(level, 6, tx) for level in (1, 0, 1, 0, 1, 0)),
                 drive(1, 3, tx), drive(0, 3, tx), drive(1, 1, tx), data_read())

    def send_bit(bit, *, final=False):
        # First half: three clocks. The second half starts with a DRIVE of
        # one clock, and the following two instructions hold that level.
        program.emit(drive(1 - bit, 3, tx), drive(bit, 3 if final else 1, tx))

    for bit in range(6):
        name = f"frame_bit_{bit}"
        next_bit = f"frame_bit_{bit + 1}"
        program.label(name)
        program.target(branch_bit, f"{name}_one", 7 - bit, 1)
        send_bit(0)
        program.target(jump, next_bit)
        program.label(f"{name}_one")
        send_bit(1)
        program.target(jump, next_bit)

    def next_byte(last_bit):
        send_bit(last_bit)
        # Replace the usual jump with the next byte read, then select its
        # first bit. Both paths preserve the six-clock bit cadence.
        program.emit(data_read())
        program.target(branch_bit, "frame_bit_0_one", 7, 1)
        send_bit(0)
        program.target(jump, "frame_bit_1")

    # Check the byte count after the penultimate bit, using the same slot
    # normally occupied by the jump. Both polarities select the final-bit
    # path without adding any clocks to the transmitted frame.
    program.label("frame_bit_6")
    program.target(branch_bit, "frame_bit_6_one", 1, 1)
    send_bit(0)
    program.target(branch_data_end, "frame_last_bit")
    program.target(branch_bit, "frame_bit_7_one", 0, 1)
    next_byte(0)
    program.label("frame_bit_7_one")
    next_byte(1)

    program.label("frame_bit_6_one")
    send_bit(1)
    program.target(branch_data_end, "frame_last_bit")
    program.target(branch_bit, "frame_bit_7_one", 0, 1)
    next_byte(0)

    program.label("frame_last_bit")
    program.target(branch_bit, "frame_last_one", 0, 1)
    send_bit(0, final=True)
    program.emit(set_pins(1 << tx, enables=0, levels=0), HALT)
    program.label("frame_last_one")
    send_bit(1, final=True)
    program.emit(set_pins(1 << tx, enables=0, levels=0), HALT)

    program.label("preamble_byte")
    program.emit(*(drive(level, 6, tx) for level in (1, 0, 1, 0, 1, 0, 1)),
                 drive(0, 4, tx), 0xA40000)
    _emit_crc32_subroutines(program)
    return program.assemble(), _wire_order_bytes(body)


def _emit_compact_frame_capture(program, rx):
    """Receive 64 bytes with a moving marker instead of an unrolled bit counter."""
    def edge(level, after):
        program.emit(wait_edge(rx, level), sample_in(rx))
        program.target(jump, after)

    def select_rise(name):
        program.target(branch_pin, name, rx, 0)

    # On entry the SFD midpoint was detected three core clocks earlier;
    # the shift byte contains a marker in bit 0.
    select_rise("compact_first_rise")
    edge(0, "compact_first_count")
    program.label("compact_first_rise")
    edge(1, "compact_first_count")
    program.label("compact_first_count")
    program.target(branch_data_end, "compact_final_capture")

    # A marker in bit 7 indicates that seven data bits have been received.
    # Test it at E+3 without disturbing the next midpoint selection at E+4.
    def seven_bits(name):
        program.label(f"{name}_capture")
        select_rise(f"{name}_rise")
        edge(0, f"{name}_after")
        program.label(f"{name}_rise")
        edge(1, f"{name}_after")
        program.label(f"{name}_after")
        program.target(branch_bit, f"{name}_capture", 7, 0)

    seven_bits("compact_normal")
    select_rise("compact_last_rise")
    for level in (0, 1):
        if level:
            program.label("compact_last_rise")
        # E+1 sample, E+2 store, E+3 reset marker, E+4 select next edge.
        program.emit(wait_edge(rx, level), sample_in(rx), data_write(), load_byte(1))
        select_rise("compact_first_rise")
        edge(0, "compact_first_count")

    seven_bits("compact_final")
    select_rise("compact_final_rise_edge")
    edge(0, "compact_finished")
    program.label("compact_final_rise_edge")
    program.emit(wait_edge(rx, 1), sample_in(rx))
    program.label("compact_finished")
    program.emit(data_write())


def _emit_repeated_frame_capture(program, rx, *, compact_entry=False):
    """Capture exactly 64 bytes with a reusable full-length buffer."""
    def first_edge(level):
        # The edge polarity already supplies the first bit. Insert its
        # marker and value without a separate sample or reset instruction.
        program.emit(wait_edge(rx, level), load_byte(2 | level))
        program.target(jump, "repeat_first_count")

    def edge(level):
        program.emit(wait_edge(rx, level), sample_in(rx))
        program.target(jump, "repeat_after_bit")

    if not compact_entry:
        program.target(branch_pin, "repeat_first_rise", rx, 0)
        first_edge(0)
        program.label("repeat_first_rise")
        first_edge(1)
    program.label("repeat_first_count")
    program.emit(wait_clocks(1))
    program.label("repeat_capture_bit")
    program.target(branch_pin, "repeat_rise", rx, 0)
    edge(0)
    program.label("repeat_rise")
    edge(1)
    program.label("repeat_after_bit")
    program.target(branch_bit, "repeat_capture_bit", 7, 0)

    program.target(branch_pin, "repeat_last_rise", rx, 0)
    for level in (0, 1):
        if level:
            program.label("repeat_last_rise")
        program.emit(wait_edge(rx, level), sample_in(rx), data_write())
        program.target(branch_data_end, "repeat_finished")
        if compact_entry:
            if not level:
                program.label("repeat_first_select")
            program.target(branch_pin, "repeat_first_rise" if not level else "repeat_first_fall", rx, level)
            program.label("repeat_first_rise" if level else "repeat_first_fall")
            first_edge(level)
        else:
            program.target(branch_pin, "repeat_first_rise", rx, 0)
            first_edge(0)
    program.label("repeat_finished")


def _emit_fixed_frame_response(program):
    """Send the fixed valid reply using shared runs of alternating levels."""
    tx = TX
    runs = _prefix_runs(b"\x55" * 7 + b"\xd5" + RESPONDER_FRAME)

    # Each packed pair consists of a six-clock high and low. A direct run
    # before each call reserves two clocks for the counter load and CALL.
    parts = []
    offset = 0
    while offset < len(runs):
        pairs = 0
        while (pairs < 64 and offset + 2 * pairs + 1 < len(runs) and
               runs[offset + 2 * pairs] == [1, 6] and runs[offset + 2 * pairs + 1] == [0, 6]):
            pairs += 1
        if pairs >= 3 and parts and parts[-1][0] == "drive":
            parts.append(("pairs", pairs))
            offset += 2 * pairs
        else:
            parts.append(("drive", *runs[offset]))
            offset += 1

    for index, part in enumerate(parts):
        if part[0] == "pairs":
            program.emit(0x8B0000 | part[1])  # scratch 6 = 0, scratch 7 = pair count
            program.target(call, "reply_pairs")
        else:
            _, level, clocks = part
            if index + 1 < len(parts) and parts[index + 1][0] == "pairs":
                clocks -= 2
            program.emit(drive(level, clocks, tx))

    program.emit(set_pins((1 << TX) | (1 << DONE), enables=1 << DONE, levels=1 << DONE), HALT)
    program.label("reply_pairs")
    program.emit(drive(1, 6, tx), drive(0, 2, tx),
                 data_read_indexed(6, advance=True), 0xC00006)
    program.target(lambda target: 0xC80000 | (7 << 7) | (target & 0x7F) |
                   ((target & 0x80) << 3), "reply_pairs_return")
    program.target(jump, "reply_pairs")
    program.label("reply_pairs_return")
    program.emit(0xA40000)


def _encoded_symbols(data):
    symbols = []
    for byte in data:
        for start in (0, 4):
            encoded = 0
            for bit in range(start, start + 4):
                encoded = (encoded << 2) | (1 if byte & (1 << bit) else 2)
            symbols.append(encoded)
    return symbols


def _prefix_runs(data):
    runs = []
    for byte in data:
        for bit in range(8):
            value = (byte >> bit) & 1
            for level in (1 - value, value):
                if runs and runs[-1][0] == level:
                    runs[-1][1] += HALF_BIT_CLOCKS
                else:
                    runs.append([level, HALF_BIT_CLOCKS])
    return runs


def _pack_prefix_runs(runs, group):
    """Group full high/low pairs while reserving call setup on a direct run."""
    parts = []
    offset = 0
    while offset < len(runs):
        pairs = 0
        while (pairs < 64 * group and offset + 2 * pairs + 1 < len(runs) and
               runs[offset + 2 * pairs] == [1, 6] and runs[offset + 2 * pairs + 1] == [0, 6]):
            pairs += 1
        count = pairs // group
        if count * group >= 3 and parts and parts[-1][0] == "drive":
            parts.append(("pairs", count))
            offset += 2 * count * group
        else:
            parts.append(("drive", *runs[offset]))
            offset += 1
    return parts


def _emit_repeated_response(program):
    """Emit a common frame prefix and a command-selected encoded tail."""
    tails = [_encoded_symbols(repeated_reply(bit)[59:]) for bit in (0, 1)]
    # Preserve the command bit before replacing the captured frame prefix
    # with the encoded final payload octet and its matching FCS.
    # The CRC byte index in scratch 6 finishes at four. Read the command
    # from buffer[4 + 10] without moving the sequential pointer.
    program.emit(data_read_indexed(6, base=10), 0xC00008, data_seek(0))
    previous = None
    for value in tails[0]:
        if value != previous:
            program.emit(load_byte(value))
        program.emit(data_write())
        previous = value
    program.emit(0xC00000)
    program.target(branch_bit, "repeat_tx", 7, 0)
    previous = None
    previous_index = -2
    for index, (base, selected) in enumerate(zip(*tails)):
        if base == selected:
            continue
        if index != previous_index + 1:
            program.emit(data_seek(index))
        if selected != previous:
            program.emit(load_byte(selected))
        program.emit(data_write())
        previous, previous_index = selected, index

    program.label("repeat_tx")
    program.emit(data_seek(0), *configure_burst(HALF_BIT_CLOCKS, tx=TX))
    runs = _prefix_runs(b"\x55" * 7 + b"\xd5" + REPEAT_REPLY_PREFIX)
    choices = [(_pack_prefix_runs(runs, group), group) for group in range(1, 9)]
    parts, group = min(choices, key=lambda item: sum(2 if p[0] == "pairs" else 1 for p in item[0])
                       + 2 * item[1] + 5)
    for index, part in enumerate(parts):
        if part[0] == "pairs":
            program.emit(0x8B0000 | part[1])
            program.target(call, "repeat_reply_pairs")
        else:
            _, level, clocks = part
            if index + 1 < len(parts) and parts[index + 1][0] == "pairs":
                clocks -= 2
            program.emit(drive(level, clocks, TX))
    program.emit(burst_transfer(len(tails[0]), timed_tx=True),
                 set_pins((1 << TX) | (1 << DONE) | (1 << SFD),
                          enables=(1 << DONE) | (1 << SFD), levels=1 << DONE))
    program.target(jump, "rearm")
    program.label("repeat_reply_pairs")
    for index in range(group):
        program.emit(drive(1, 6, TX), drive(0, 2 if index == group - 1 else 6, TX))
    program.emit(data_read_indexed(6, advance=True), 0xC00006)
    program.target(lambda target: 0xC80000 | (7 << 7) | (target & 0x7F) |
                   ((target & 0x80) << 3), "repeat_reply_return")
    program.target(jump, "repeat_reply_pairs")
    program.label("repeat_reply_return")
    program.emit(0xA40000)


def _emit_arbitrary_response(program, patches):
    """Check the received FCS, recompute it for swapped MACs, and send the body."""
    # A full sequential pointer distinguishes the second CRC pass. Its
    # byte reader is indexed, so the pointer is otherwise undisturbed.
    program.target(branch_data_end, "arbitrary_fcs_ready")
    program.emit(0x8B0000)
    program.label("arbitrary_compare_fcs")
    program.emit(data_read_indexed(6, base=60), 0xC00008,
                 data_read_indexed(6, advance=True))
    program.target(lambda target: 0xC80000 | (target & 0x7F) |
                   ((target & 0x80) << 3), "arbitrary_fcs_match")
    program.target(jump, "crc_bad")
    program.label("arbitrary_fcs_match")
    program.emit(0xC00006)
    program.target(branch_eq, "arbitrary_reseed", 4)
    program.target(jump, "arbitrary_compare_fcs")

    # The reply uses the same arbitrary type and payload, but exchanges
    # the two matched MACs. Seed from the known outgoing header and run the
    # same CRC algorithm over bytes 12–59 again to generate its own FCS.
    program.label("arbitrary_reseed")
    seed = int(f"{crc32(REPEAT_PEER_MAC + REPEAT_LOCAL_MAC):032b}"[::-1], 2)
    program.emit(drive(1, 1, CRC_OK))
    # Optional uploaded response policy: replace selected type/payload
    # octets after checking the incoming FCS, before computing the new one.
    for offset, byte in patches:
        program.emit(data_seek(offset), load_byte(_wire_order_bytes(bytes([byte]))[0]), data_write())
    program.emit(data_seek(0))
    for byte in seed.to_bytes(4, "big"):
        program.emit(load_byte(byte), data_write())
    program.emit(data_seek(63), data_read(), 0x8B000C)
    program.target(jump, "filtered_crc_byte")

    program.label("arbitrary_fcs_ready")
    program.emit(data_seek(60), 0x8B0000)
    program.label("arbitrary_write_fcs")
    program.emit(data_read_indexed(6, advance=True), data_write())
    program.target(branch_data_end, "arbitrary_tx_start")
    program.target(jump, "arbitrary_write_fcs")

    _emit_arbitrary_tx(program)


def _emit_configured_response(program):
    """Check saved FCS, swap the MACs, and run the CRC over the outgoing frame."""
    program.target(branch_data_end, "arbitrary_tx_start")
    program.emit(0x8B0000)
    program.label("configured_compare_fcs")
    program.emit(data_read_indexed(6, base=60), 0xC00008,
                 data_read_indexed(6, advance=True))
    program.target(lambda target: 0xC80000 | (target & 0x7F) |
                   ((target & 0x80) << 3), "configured_fcs_match")
    program.target(jump, "crc_bad")
    program.label("configured_fcs_match")
    program.emit(0xC00006)
    program.target(branch_eq, "configured_swap", 4)
    program.target(jump, "configured_compare_fcs")

    program.label("configured_swap")
    program.emit(drive(1, 1, CRC_OK), data_seek(0))
    program.label("configured_copy_source")
    # The FCS comparison leaves index 6 at four. Starting at base two
    # therefore reads six source bytes from addresses 6–11.
    program.emit(data_read_indexed(6, base=2, advance=True), data_write(), 0xC00006)
    program.target(branch_eq, "configured_write_local", 10)
    program.target(jump, "configured_copy_source")
    program.label("configured_write_local")
    program.emit(0x8B0001)  # mode 1: write the configured local MAC
    program.target(jump, "configured_mac_sequence")
    program.label("configured_after_mac_write")
    # A second pass starts with the complete reply header in the buffer.
    # Seed to zero (the complemented CRC representation) and process all
    # 60 body bytes. The result is already stored in the FCS field.
    program.emit(data_seek(60), load_byte(0), *(data_write() for _ in range(4)), 0x8B0000)
    program.target(jump, "filtered_crc_byte")
    _emit_arbitrary_tx(program, configured=True)

    # The six local-address immediates are shared by the receive filter
    # and the reply header writer. Mode 2 remembers a mismatch until the
    # complete sequence returns, avoiding an outstanding subroutine call.
    program.label("configured_mac_byte")
    program.emit(0xC00008, 0xC00007)
    program.target(branch_eq, "configured_mac_store", 1)
    program.emit(data_read())
    program.target(lambda target: 0xC80000 | (target & 0x7F) |
                   ((target & 0x80) << 3), "configured_mac_return")
    program.emit(0x8B0002, 0xA40000)
    program.label("configured_mac_store")
    program.emit(0xC00000, data_write())
    program.label("configured_mac_return")
    program.emit(0xA40000)


def _emit_arbitrary_tx(program, *, configured=False):
    program.label("arbitrary_tx_start")
    program.emit(data_seek(0 if configured else 12))
    if configured:
        # Preamble and the alternating part of SFD have 31 full
        # high/low pairs. The inline loop needs no CALL/RET overhead.
        program.emit(drive(0, 2, TX), 0x8B0000)
        program.label("configured_preamble_pairs")
        program.emit(drive(1, 6, TX), drive(0, 2, TX),
                     data_read_indexed(6, advance=True), 0xC00006)
        program.target(branch_eq, "configured_sfd_tail", 31)
        program.target(jump, "configured_preamble_pairs")
        program.label("configured_sfd_tail")
        program.emit(wait_clocks(1), drive(1, 3, TX), drive(0, 2, TX))
    else:
        prefix = b"\x55" * 7 + b"\xd5" + REPEAT_PEER_MAC + REPEAT_LOCAL_MAC
        runs = _prefix_runs(prefix)
        assert runs[-3:] == [[1, 6], [0, 6], [1, 3]]
        # Leave the final pair direct so the last low run can include the
        # first byte's end check. The final high half is shared with the byte loop.
        parts = _pack_prefix_runs(runs[:-3], 1)
        for index, part in enumerate(parts):
            if part[0] == "pairs":
                program.emit(0x8B0000 | part[1])
                program.target(call, "arbitrary_reply_pairs")
            else:
                _, level, clocks = part
                if index + 1 < len(parts) and parts[index + 1][0] == "pairs":
                    clocks -= 2
                program.emit(drive(level, clocks, TX))
        program.emit(drive(1, 6, TX), drive(0, 5, TX))

    # A byte's first wire bit is emitted directly. At its midpoint, the
    # shift register has seven remaining bits followed by a marker one.
    # On the last bit the register is 0x40 or 0xC0, so the same loop can
    # fetch a new byte or finish without a separate unrolled bit counter.
    for bit in (1, 0):
        program.label(f"arbitrary_last_{bit}")
        program.target(branch_data_end, f"arbitrary_finish_{bit}")
        program.emit(drive(bit, 1, TX), data_read())
        program.target(branch_bit, f"arbitrary_first_{1 - bit}", 7, 1 - bit)
        program.label(f"arbitrary_first_{bit}")
        program.emit(drive(1 - bit, 2, TX), sample_in(CRC_ONE), drive(bit, 1, TX))
        program.target(jump, "arbitrary_tx_bit")

    program.label("arbitrary_tx_bit")
    program.target(branch_bit, "arbitrary_tx_one", 7, 1)
    for bit in (0, 1):
        if bit:
            program.label("arbitrary_tx_one")
        program.emit(drive(1 - bit, 1, TX))
        program.target(branch_eq, f"arbitrary_last_{bit}", 0x40 | (bit << 7))
        program.emit(sample_in(CRC_ZERO), drive(bit, 1, TX))
        program.target(jump, "arbitrary_tx_bit")

    program.label("arbitrary_finish_0")
    program.emit(drive(0, 2, TX))
    program.target(jump, "arbitrary_tx_done")
    program.label("arbitrary_finish_1")
    program.emit(drive(1, 3, TX))
    program.label("arbitrary_tx_done")
    program.emit(set_pins(CRC_FEEDBACK_MASK | (1 << TX) | (1 << DONE) | (1 << SFD),
                          enables=(1 << DONE) | (1 << SFD), levels=1 << DONE))
    program.target(jump, "rearm")

    if not configured:
        program.label("arbitrary_reply_pairs")
        program.emit(drive(1, 6, TX), drive(0, 2, TX),
                     data_read_indexed(6, advance=True), 0xC00006)
        program.target(lambda target: 0xC80000 | (7 << 7) | (target & 0x7F) |
                       ((target & 0x80) << 3), "arbitrary_reply_return")
        program.target(jump, "arbitrary_reply_pairs")
        program.label("arbitrary_reply_return")
        program.emit(0xA40000)


def manchester_receive_upload(length, *, detect_sfd=False, validate_fcs=False, respond=False,
                              repeat=False, arbitrary=False, patches=(), local_mac=None):
    """Capture length bytes from an idle-low stream, optionally after the SFD.

    The first wire bit occupies bit 7 of each captured byte. Raw capture
    sends those bytes on READBACK; validation checks CRC-32, and responder
    mode emits the fixed lab frame only for a valid FCS.
    """
    if type(length) is not int or not 1 <= length <= MAX_DATA_BYTES:
        raise ValueError(f"Manchester RX requires 1–{MAX_DATA_BYTES} bytes")
    if local_mac is not None:
        local_mac = bytes(local_mac)
        if len(local_mac) != 6 or local_mac[0] & 1:
            raise ValueError("A configurable local MAC must contain six unicast address bytes")
        arbitrary = True
    patches = tuple(patches)
    if patches and not arbitrary:
        raise ValueError("Response patches require the arbitrary responder")
    if local_mac is not None and patches:
        raise ValueError("The configurable-address responder uses all 256 words; response patches are unavailable")
    if len(patches) > 2 or any(type(offset) is not int or type(byte) is not int or
                               not 12 <= offset < 60 or not 0 <= byte < 256
                               for offset, byte in patches):
        raise ValueError("Use up to two response patches at byte offsets 12–59, with byte values 0–255")
    repeat = repeat or arbitrary
    respond = respond or repeat
    if respond and length != MAX_DATA_BYTES:
        raise ValueError("The Ethernet responder requires a 64-byte frame")
    validate_fcs = validate_fcs or respond
    if validate_fcs and length < 4:
        raise ValueError("FCS validation requires at least four received bytes")
    detect_sfd = detect_sfd or validate_fcs

    program = Assembler(pins={"RX": RX, "READBACK": READBACK,
                              "READY": READY, "DONE": DONE, "SFD": SFD})
    rx = program.pin("RX")

    def capture_edge(level, after):
        # E: synchronized mid-bit edge. E+1: sample its new level.
        # E+2: join the two polarities while retaining the captured bit.
        program.emit(wait_edge(rx, level), sample_in(rx))
        program.target(jump, after)

    def capture_bit(name):
        # E+4 of the preceding mid-bit edge: the optional boundary edge has
        # passed. Arm the opposite edge at E+5, before the next midpoint.
        program.target(branch_pin, f"{name}_rise", rx, 0)
        capture_edge(0, f"{name}_captured")
        program.label(f"{name}_rise")
        capture_edge(1, f"{name}_captured")
        program.label(f"{name}_captured")

    program.emit(drive(1, 1, program.pin("READY")))
    if repeat:
        program.label("rearm")
        program.emit(data_seek(0))

    if detect_sfd:
        # Qualify eight alternating pairs. The second rising transition is
        # a midpoint whether the first rising transition was a midpoint or
        # the start of a shortened preamble beginning with a zero.
        pair_count = 0
        program.label("find_idle")
        # The reusable receiver counts from 56 to 64. Out-of-bounds
        # indexed reads leave the index unchanged, so it saturates at 64.
        program.emit(0x883800 if repeat else 0x880000)
        program.label("idle_check")
        for _ in range(9):
            program.target(branch_pin, "idle_check", rx, 1)
        program.emit(wait_edge(rx, 1), wait_edge(rx, 1))

        def poll_midpoint(level, destination):
            # E+5, E+6, E+7: accept the next midpoint within the timing
            # window. A missing or mistimed transition restarts idle search.
            for _ in range(3):
                program.target(branch_pin, destination, rx, level)
            program.target(jump, "find_idle")

        if repeat:
            program.label("repeat_preamble_one")
            program.emit(wait_clocks(3))
            program.target(branch_pin, "repeat_delimiter", rx, 0)
            poll_midpoint(0, "repeat_preamble_zero")
            program.label("repeat_preamble_zero")
            program.emit(data_read_indexed(pair_count, advance=True), 0xC00000 | pair_count,
                         wait_clocks(1))
            program.target(branch_pin, "find_idle", rx, 1)
            poll_midpoint(1, "repeat_preamble_one")
            program.label("repeat_delimiter")
            poll_midpoint(1, "repeat_delimiter_check")
            program.label("repeat_delimiter_check")
            program.target(branch_eq, "payload_start", 64)
            program.target(jump, "find_idle")
        else:
            program.label("qualify_one")
            program.emit(wait_clocks(3))  # E+1 through E+3.
            program.target(branch_pin, "find_idle", rx, 0)  # E+4: no boundary edge.
            poll_midpoint(0, "qualify_zero")

            program.label("qualify_zero")
            # The indexed read increments a scratch register without changing
            # the data buffer or its sequential pointer. Its value is discarded.
            program.emit(data_read_indexed(pair_count, advance=True), 0xC00000 | pair_count)
            program.target(branch_eq, "qualified_zero", 8)
            program.target(branch_pin, "find_idle", rx, 1)
            poll_midpoint(1, "qualify_one")

            program.label("locked_zero")
            program.emit(wait_clocks(3))
            program.label("qualified_zero")
            program.target(branch_pin, "find_idle", rx, 1)  # Repeated zero is invalid.
            poll_midpoint(1, "locked_one")

            program.label("locked_one")
            program.emit(wait_clocks(3))
            # A falling boundary after a one indicates a repeated one. Its
            # rising midpoint terminates the qualified alternating preamble.
            program.target(branch_pin, "delimiter", rx, 0)
            poll_midpoint(0, "locked_zero")
            program.label("delimiter")
            poll_midpoint(1, "payload_start")

        program.label("payload_start")
        if repeat:
            program.emit(set_pins((1 << SFD) | (1 << DONE) | (1 << CRC_OK),
                                  enables=(1 << SFD) | (1 << DONE) | (1 << CRC_OK), levels=1 << SFD))
            if local_mac is not None:
                program.target(jump, "repeat_first_select")
            else:
                program.emit(wait_clocks(1))
            _emit_repeated_frame_capture(program, rx, compact_entry=local_mac is not None)
        elif respond:
            program.emit(load_byte(1), drive(1, 1, program.pin("SFD")), wait_clocks(1))
            _emit_compact_frame_capture(program, rx)
        else:
            program.emit(drive(1, 1, program.pin("SFD")), wait_clocks(2))
            capture_bit("first_payload")
    else:
        # The first bit of a normal preamble is one. Synchronize from idle
        # low without qualifying the preamble in the raw capture mode.
        capture_edge(1, "bit0_captured")

    if not respond:
        program.label("bit0_captured")
        program.emit(wait_clocks(1))  # E+3, then select the next edge at E+4.

        for bit in range(1, 7):
            capture_bit(f"bit{bit}")
            if bit != 6:
                program.emit(wait_clocks(1))

        # The preload length is one less than the expected receive length.
        # At bit 6 of the last byte, choose a final-bit path without using
        # any additional cycles between mid-bit transitions.
        program.target(branch_data_end, "final_bit")
        capture_bit("bit7")
        program.emit(data_write())
        program.target(branch_pin, "bit0_rise", rx, 0)
        capture_edge(0, "bit0_captured")
        program.label("bit0_rise")
        capture_edge(1, "bit0_captured")

        program.label("final_bit")
        capture_bit("last")
        program.emit(data_write())
    if validate_fcs:
        if local_mac is not None:
            program.emit(data_seek(0), 0x8B0000)
            program.label("configured_mac_sequence")
            for byte in _wire_order_bytes(local_mac):
                program.emit(load_byte(byte))
                program.target(call, "configured_mac_byte")
            program.emit(0xC00007)
            program.target(branch_eq, "configured_after_mac_write", 1)
            program.target(branch_eq, "crc_bad", 2)
        elif repeat:
            # Match the programmed local and peer MACs. Their first eleven
            # wire-order bytes are 0x55; the peer's last octet AB is D5.
            program.emit(0x8B0000)
            program.label("mac_filter")
            program.emit(data_read_indexed(6, advance=True))
            program.target(branch_eq, "mac_byte_ok", 0x55)
            program.target(jump, "crc_bad")
            program.label("mac_byte_ok")
            program.emit(0xC00006)
            program.target(branch_eq, "mac_last", 11)
            program.target(jump, "mac_filter")
            program.label("mac_last")
            program.emit(data_read_indexed(6))
            program.target(branch_eq, "mac_ok", 0xD5)
            program.target(jump, "crc_bad")
            program.label("mac_ok")
        if repeat:
            _emit_filtered_crc32(program, arbitrary=arbitrary, local_mac=local_mac)
        else:
            _emit_crc32(program)
        if not arbitrary:
            for register, expected in enumerate(CRC_RESIDUE):
                program.emit(data_read() if repeat else 0xC00000 | register)
                program.target(branch_eq, f"crc_match_{register}", expected)
                program.target(jump, "crc_bad")
                program.label(f"crc_match_{register}")
        if respond:
            if local_mac is not None:
                _emit_configured_response(program)
            elif arbitrary:
                _emit_arbitrary_response(program, patches)
            elif repeat:
                program.emit(set_pins(CRC_FEEDBACK_MASK | (1 << CRC_OK),
                                      enables=1 << CRC_OK, levels=1 << CRC_OK))
                _emit_repeated_response(program)
            else:
                program.emit(set_pins(CRC_FEEDBACK_MASK | (1 << CRC_OK),
                                      enables=1 << CRC_OK, levels=1 << CRC_OK))
                _emit_fixed_frame_response(program)
            program.label("crc_bad")
            if repeat:
                program.emit(set_pins(CRC_FEEDBACK_MASK | (1 << CRC_OK) | (1 << DONE) | (1 << SFD),
                                      enables=(1 << CRC_OK) | (1 << DONE) | (1 << SFD), levels=1 << DONE))
                program.target(jump, "rearm")
            else:
                program.emit(set_pins(CRC_FEEDBACK_MASK | (1 << CRC_OK) | (1 << DONE),
                                      enables=(1 << CRC_OK) | (1 << DONE), levels=1 << DONE), HALT)
        else:
            program.emit(drive(1, 1, CRC_OK))
            program.target(jump, "crc_done")
            program.label("crc_bad")
            program.emit(drive(0, 1, CRC_OK))
            program.label("crc_done")
            program.emit(set_pins(CRC_FEEDBACK_MASK, enables=0, levels=0),
                         drive(1, 1, program.pin("DONE")), HALT)
        if repeat and not arbitrary:
            _emit_crc_rotate_subroutines(program)
        elif not arbitrary:
            _emit_crc32_subroutines(program)
    else:
        program.emit(drive(1, 1, program.pin("DONE")), data_seek(0),
                     *configure_burst(READBACK_CLOCKS, tx=program.pin("READBACK")),
                     burst_transfer(length, timed_tx=True), HALT)
    return program.assemble(), bytes(length if repeat else length - 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("byte", nargs="*", type=lambda value: int(value, 0),
                        help=f"One to {MAX_PAYLOAD_BYTES} raw bytes, for example 0x55 0xD5")
    parser.add_argument("--receive", type=int, metavar="LENGTH",
                        help=f"Receive 1–{MAX_DATA_BYTES} bytes and read them back")
    parser.add_argument("--detect-sfd", action="store_true",
                        help="Find the Ethernet preamble and SFD before capturing bytes")
    parser.add_argument("--crc32", action="store_true", help="Generate the FCS for up to 60 body bytes")
    parser.add_argument("--frame", action="store_true",
                        help="Generate FCS and transmit a complete 60-byte body plus FCS")
    parser.add_argument("--validate-fcs", action="store_true",
                        help="Find SFD and validate the received frame including its four FCS bytes")
    parser.add_argument("--respond", action="store_true", help="Receive 64 bytes and send the fixed lab reply after valid FCS")
    parser.add_argument("--repeat-responder", action="store_true",
                        help="Filter MAC addresses and repeatedly answer command-selected requests")
    parser.add_argument("--arbitrary-responder", action="store_true",
                        help="Reply with arbitrary received type/payload, swapped MACs and generated FCS")
    parser.add_argument("--local-mac", type=lambda value: bytes.fromhex(value.replace(":", "").replace("-", "")),
                        help="Configure the local MAC for replies to arbitrary sources")
    parser.add_argument("--patch", action="append", nargs=2, type=lambda value: int(value, 0),
                        default=[], metavar=("OFFSET", "BYTE"),
                        help="Replace up to two reply octets at offsets 12–59")
    args = parser.parse_args()
    try:
        if args.receive is not None and (args.byte or args.crc32 or args.frame):
            parser.error("Choose transmit bytes or --receive LENGTH")
        if args.frame and args.crc32:
            parser.error("Choose --frame or --crc32")
        if (args.detect_sfd or args.validate_fcs or args.respond or args.repeat_responder or
                args.arbitrary_responder or args.patch or args.local_mac is not None) and args.receive is None:
            parser.error("Receive mode flags require --receive LENGTH")
        if args.receive is not None:
            words, data = manchester_receive_upload(args.receive, detect_sfd=args.detect_sfd,
                                                     validate_fcs=args.validate_fcs, respond=args.respond,
                                                     repeat=args.repeat_responder, arbitrary=args.arbitrary_responder,
                                                     patches=args.patch, local_mac=args.local_mac)
        elif args.crc32:
            words, data = crc32_generate_upload(args.byte)
        elif args.frame:
            words, data = ethernet_frame_upload(args.byte)
        else:
            words, data = manchester_upload(args.byte)
        print_upload(words, data=data, extended=True)
    except ValueError as error:
        parser.error(str(error))
