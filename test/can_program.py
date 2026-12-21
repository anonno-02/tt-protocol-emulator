"""Generate a standard Classic CAN data-frame upload for a 60 MHz core."""

import argparse

from assembler import Assembler
from burst_program import burst_transfer, configure_burst
from uart_program import (
    HALT, branch_bit, branch_byte, branch_eq, branch_pin, call, data_read,
    data_read_indexed, data_seek, data_write, data_write_indexed, drive, jump,
    load_byte, print_upload, sample_in, set_pins, wait_clocks, wait_edge,
)

CAN_TX = 0
CAN_RX = 1
CAN_DONE = 2
CAN_READY = 3
CAN_READBACK = 4
CAN_ZERO = 5
CAN_ONE = 6
CAN_VALID = 7
CAN_ERROR = CAN_READBACK
CAN_ARB_LOST = CAN_READY
BIT_CLOCKS = {500_000: 120, 1_000_000: 60}
CAPTURE_BYTES = 17
READBACK_CLOCKS = 12
CRC_FEEDBACK = (1 << CAN_ZERO) | (1 << CAN_ONE)
TX_BUFFER = 16
RX_STATUS = 17
RX_DECODED = RX_STATUS + 1
RX_DLC_TABLE = 32
RX_RESULT_BYTES = 14

READ_INDEX, READ_BYTE, READ_MARKER, CRC_HIGH, CRC_LOW, WRITE_BYTE, HISTORY, WRITE_INDEX = range(8)
RETURN = 0xA40000


def _load(register):
    return 0xC00000 | register


def _save(register):
    return 0xC00008 | register


def _branch_scratch(register, target):
    return 0xC80000 | (register << 7) | (target & 0x7F) | ((target & 0x80) << 3)


def _pack_bits(bits):
    return bytes(sum(bit << (7 - index) for index, bit in enumerate(bits[start:start + 8]))
                 for start in range(0, len(bits), 8))


def msb_bits(value, width):
    return [(value >> bit) & 1 for bit in range(width - 1, -1, -1)]


def crc15(bits):
    """CAN CRC-15, initialized to zero, polynomial 0x4599."""
    remainder = 0
    for bit in bits:
        feedback = bit ^ (remainder >> 14)
        remainder = (remainder << 1) & 0x7FFF
        if feedback:
            remainder ^= 0x4599
    return remainder


def stuff_bits(bits):
    """Insert a complementary bit after five consecutive equal wire bits."""
    result = []
    previous = None
    run = 0
    for bit in bits:
        run = run + 1 if bit == previous else 1
        result.append(bit)
        previous = bit
        if run == 5:
            previous = bit ^ 1
            result.append(previous)
            run = 1
    return result


def _standard_body(identifier, payload):
    if type(identifier) is not int or not 0 <= identifier <= 0x7FF:
        raise ValueError("CAN identifier must be an 11-bit integer")
    payload = bytes(payload)
    if len(payload) > 8:
        raise ValueError("Classic CAN payload must contain zero to eight bytes")

    # SOF, identifier, RTR=0, IDE=0, r0=0 and four-bit DLC.
    body = [0, *msb_bits(identifier, 11), 0, 0, 0, *msb_bits(len(payload), 4)]
    for byte in payload:
        body.extend(msb_bits(byte, 8))
    return body


def standard_frame_bits(identifier, payload):
    """TXD bits for one data frame and three recessive intermission bits."""
    body = _standard_body(identifier, payload)
    protected = body + msb_bits(crc15(body), 15)
    # CRC delimiter, TX recessive ACK slot, ACK delimiter, EOF and intermission.
    return stuff_bits(protected) + [1] * 13


def can_transmit(identifier, payload=b"", *, bitrate=500_000):
    """Upload a pre-encoded frame and send it using the timed TX datapath."""
    if bitrate not in BIT_CLOCKS:
        raise ValueError("CAN bitrate must be 500000 or 1000000")
    bits = standard_frame_bits(identifier, payload)
    # The burst sends whole bytes. Any extra bits extend the recessive idle.
    bits.extend([1] * (-len(bits) % 8))
    data = _pack_bits(bits)
    period = BIT_CLOCKS[bitrate]
    words = [
        drive(1, 11 * period, CAN_TX),
        *configure_burst(period, tx=CAN_TX),
        burst_transfer(len(data), timed_tx=True),
        drive(1, 1, CAN_DONE),
        HALT,
    ]
    return words, data


def can_receive(*, bitrate=500_000):
    """Capture a stuffed CAN wire stream after a qualified SOF."""
    if bitrate not in BIT_CLOCKS:
        raise ValueError("CAN bitrate must be 500000 or 1000000")
    period = BIT_CLOCKS[bitrate]
    ready = 1 << CAN_READY
    idle = (1 << CAN_TX) | (1 << CAN_READBACK)
    outputs = idle | ready | (1 << CAN_DONE)
    program = Assembler()
    _emit_capture(program, period, outputs, idle)
    program.target(branch_eq, "readback", 0)
    program.emit(HALT)

    # The capture occupies bytes 0–16. DONE marks the next core clock
    # as the beginning of a continuous 5 Mbit/s diagnostic TX burst.
    program.label("readback")
    program.emit(data_seek(0), *configure_burst(READBACK_CLOCKS, tx=CAN_READBACK),
                 drive(1, 1, CAN_DONE), burst_transfer(CAPTURE_BYTES, timed_tx=True),
                 HALT)
    return program.assemble(), b""


def _emit_capture(program, period, outputs, idle, *, compact=False):
    program.emit(set_pins(outputs, enables=outputs, levels=idle),
                 *configure_burst(period, rx=CAN_RX))
    # 23 checks spaced half a bit apart qualify 11 recessive bit periods.
    # The half-bit cadence also detects a dominant bit during an active frame.
    program.label("idle")
    program.emit(drive(0, 1, CAN_READY))
    if compact:
        program.emit(load_byte(0), _save(READ_INDEX))
        program.label("idle_check")
        program.target(branch_pin, "idle", CAN_RX, 0)
        program.emit(data_read_indexed(READ_INDEX, advance=True), _load(READ_INDEX))
        program.target(branch_eq, "armed", 23)
        program.emit(wait_clocks(period // 2 - 5))
        program.target(jump, "idle_check")
    else:
        for check in range(23):
            program.target(branch_pin, "idle", CAN_RX, 0)
            if check != 22:
                program.emit(wait_clocks(period // 2 - 1))
    program.label("armed")
    program.emit(drive(1, 1, CAN_READY))
    # Handle a falling edge during the READY update, as well as a later edge.
    program.target(branch_pin, "candidate", CAN_RX, 0)
    program.emit(wait_edge(CAN_RX, 0))
    program.label("candidate")
    # Reject short dominant spikes and place the first raw burst sample
    # around 5/8 of the SOF bit cell, allowing for synchronizer latency.
    program.emit(wait_clocks(period // 8 - 3))
    program.target(branch_pin, "idle", CAN_RX, 1)
    program.emit(drive(0, 1, CAN_READY),
                 burst_transfer(CAPTURE_BYTES, timed_rx=True))


def _emit_reader_reset(program, start):
    program.emit(load_byte(start), _save(READ_INDEX), load_byte(0), _save(READ_MARKER))


def _emit_bit_io(program):
    """Read and write MSB-first bytes through indexed data memory."""
    program.label("read_bit")
    program.emit(_load(READ_MARKER))
    program.target(branch_eq, "read_refill", 0)
    program.emit(sample_in(CAN_ZERO), _save(READ_MARKER))
    program.target(jump, "read_extract")
    program.label("read_refill")
    program.emit(data_read_indexed(READ_INDEX, advance=True), _save(READ_BYTE),
                 load_byte(2), _save(READ_MARKER))
    program.label("read_extract")
    program.emit(_load(READ_BYTE))
    program.target(branch_bit, "read_one", 7, 1)
    program.emit(sample_in(CAN_ZERO), _save(READ_BYTE), load_byte(0), RETURN)
    program.label("read_one")
    program.emit(sample_in(CAN_ZERO), _save(READ_BYTE), load_byte(1), RETURN)

    # The writer's sentinel starts at bit 0. When it reaches bit 7 the
    # next logical bit completes a byte and advances the output cursor.
    program.label("write_bit")
    program.target(branch_eq, "write_one", 1)
    for bit, pin in ((0, CAN_ZERO), (1, CAN_ONE)):
        if bit:
            program.label("write_one")
        program.emit(_load(WRITE_BYTE))
        program.target(branch_bit, f"write_full_{bit}", 7, 1)
        program.emit(sample_in(pin), _save(WRITE_BYTE), RETURN)
        program.label(f"write_full_{bit}")
        program.emit(sample_in(pin), data_write_indexed(WRITE_INDEX, advance=True),
                     load_byte(1), _save(WRITE_BYTE), RETURN)


def _emit_crc_pass(program, start, *, end=None):
    """Compute a left-aligned CRC-15 with two scratch bytes and pad feedback."""
    _emit_reader_reset(program, start)
    program.emit(load_byte(0), _save(CRC_HIGH), _save(CRC_LOW))
    program.label("crc_bit")
    program.target(call, "read_bit")
    program.target(branch_eq, "crc_input_one", 1)
    program.emit(_load(CRC_HIGH))
    program.target(branch_bit, "crc_feedback", 7, 1)
    program.target(jump, "crc_shift_only")
    program.label("crc_input_one")
    program.emit(_load(CRC_HIGH))
    program.target(branch_bit, "crc_feedback", 7, 0)
    program.label("crc_shift_only")
    program.target(call, "crc_shift")
    program.target(jump, "crc_next")
    program.label("crc_feedback")
    program.target(call, "crc_shift")
    # State is CRC << 1. XOR the aligned polynomial 0x8B32 by rotating
    # each byte through its eight positions with the selected tap inverted.
    for register, polynomial in ((CRC_HIGH, 0x8B), (CRC_LOW, 0x32)):
        program.emit(_load(register))
        for bit in range(7, -1, -1):
            program.target(call, "invert_rotate" if polynomial & (1 << bit) else "rotate")
        program.emit(_save(register))
    program.label("crc_next")
    program.emit(_load(READ_MARKER))
    program.target(branch_eq, "crc_check_end", 0)
    program.target(jump, "crc_bit")
    program.label("crc_check_end")
    program.emit(_load(READ_INDEX))
    if end is None:
        program.target(_branch_scratch, "crc_complete", WRITE_INDEX)
    else:
        program.target(branch_eq, "crc_complete", end)
    program.target(jump, "crc_bit")
    program.label("crc_complete")


def _emit_crc_subroutines(program):
    program.label("crc_shift")
    program.emit(_load(CRC_LOW))
    program.target(branch_bit, "crc_carry", 7, 1)
    program.emit(_load(CRC_HIGH), sample_in(CAN_ZERO))
    program.target(jump, "crc_save_high")
    program.label("crc_carry")
    program.emit(_load(CRC_HIGH), sample_in(CAN_ONE))
    program.label("crc_save_high")
    program.emit(_save(CRC_HIGH), _load(CRC_LOW), sample_in(CAN_ZERO), _save(CRC_LOW), RETURN)
    for name, zero, one in (("rotate", CAN_ZERO, CAN_ONE),
                            ("invert_rotate", CAN_ONE, CAN_ZERO)):
        program.label(name)
        program.target(branch_bit, name + "_one", 7, 1)
        program.emit(sample_in(zero), RETURN)
        program.label(name + "_one")
        program.emit(sample_in(one), RETURN)


def _emit_stuff_dispatch(program):
    """Short masked branches use two entry trampolines below slot 16."""
    program.target(jump, "main")
    program.label("five_zeros")
    program.target(jump, "stuff_one")
    program.label("five_ones")
    program.target(jump, "stuff_zero")
    program.label("main")


def _emit_append_data_bit(program, next_label):
    """Append a logical bit to the output and to the wire history."""
    program.target(branch_eq, "append_one", 1)
    for bit, pin in ((0, CAN_ZERO), (1, CAN_ONE)):
        if bit:
            program.label("append_one")
        program.emit(_load(HISTORY), sample_in(pin), _save(HISTORY), load_byte(bit))
        program.target(call, "write_bit")
        if not bit:
            program.target(jump, next_label)
    program.label(next_label)
    program.emit(_load(HISTORY))
    program.target(branch_byte, "five_zeros", 0x1F, 0)
    program.target(branch_byte, "five_ones", 0x1F, 0x1F)


def can_transmit_encoded(identifier, payload=b"", *, bitrate=500_000):
    """Build CRC and stuffing on-chip before transmitting the packed frame."""
    if bitrate not in BIT_CLOCKS:
        raise ValueError("CAN bitrate must be 500000 or 1000000")
    body = _pack_bits([0] * 5 + _standard_body(identifier, payload))
    program = Assembler()
    _emit_stuff_dispatch(program)
    program.emit(set_pins(CRC_FEEDBACK | (1 << CAN_TX),
                          enables=CRC_FEEDBACK | (1 << CAN_TX),
                          levels=(1 << CAN_ONE) | (1 << CAN_TX)))
    _emit_crc_pass(program, 0, end=len(body))
    program.emit(data_seek(len(body)), _load(CRC_HIGH), data_write(),
                 _load(CRC_LOW), data_write())

    _emit_reader_reset(program, 0)
    program.emit(load_byte(TX_BUFFER), _save(WRITE_INDEX),
                 load_byte(1), _save(WRITE_BYTE), load_byte(0x55), _save(HISTORY))
    # Five leading zero bits align the body with bytes for the CRC pass.
    # The first actual SOF is the sixth bit of that source stream.
    for _ in range(5):
        program.target(call, "read_bit")
    program.label("stuff_data")
    program.target(call, "read_bit")
    _emit_append_data_bit(program, "stuff_check")
    program.label("stuff_next")
    program.emit(_load(READ_INDEX))
    program.target(branch_eq, "stuff_check_last", len(body) + 2)
    program.target(jump, "stuff_data")
    program.label("stuff_check_last")
    program.emit(_load(READ_MARKER))
    program.target(branch_eq, "stuff_finish", 128)
    program.target(jump, "stuff_data")
    for bit, pin in ((0, CAN_ZERO), (1, CAN_ONE)):
        program.label("stuff_one" if bit else "stuff_zero")
        program.emit(_load(HISTORY), sample_in(pin), _save(HISTORY), load_byte(bit))
        program.target(call, "write_bit")
        program.target(jump, "stuff_next")
    program.label("stuff_finish")
    program.emit(_load(WRITE_BYTE))
    program.target(branch_eq, "transmit", 1)
    program.emit(load_byte(1))
    program.target(call, "write_bit")
    program.target(jump, "stuff_finish")
    # The rest of the preloaded TX buffer is recessive. This provides the
    # fixed-form trailer, intermission, and additional idle to byte 17.
    program.label("transmit")
    program.emit(set_pins(CRC_FEEDBACK, enables=0, levels=0),
                 drive(1, 11 * BIT_CLOCKS[bitrate], CAN_TX), data_seek(TX_BUFFER),
                 *configure_burst(BIT_CLOCKS[bitrate], tx=CAN_TX),
                 burst_transfer(CAPTURE_BYTES, timed_tx=True),
                 drive(1, 1, CAN_DONE), HALT)
    _emit_bit_io(program)
    _emit_crc_subroutines(program)
    data = body.ljust(TX_BUFFER, b"\0") + bytes([0xFF]) * CAPTURE_BYTES
    return program.assemble(), data


def can_receive_checked(*, bitrate=500_000):
    """Capture a CAN frame, remove stuffing and check CRC-15 on-chip."""
    if bitrate not in BIT_CLOCKS:
        raise ValueError("CAN bitrate must be 500000 or 1000000")
    program = Assembler()
    _emit_stuff_dispatch(program)
    valid = 1 << CAN_VALID
    done = 1 << CAN_DONE
    idle = (1 << CAN_TX) | (1 << CAN_READBACK)
    outputs = idle | (1 << CAN_READY) | done | valid | CRC_FEEDBACK
    _emit_capture(program, BIT_CLOCKS[bitrate], outputs, idle | (1 << CAN_ONE), compact=True)
    program.target(branch_eq, "unstuff_init", 0)
    program.target(jump, "frame_error")
    program.label("unstuff_init")
    _emit_reader_reset(program, 0)
    # A five-zero prefix aligns the unstuffed header to three whole bytes.
    program.emit(load_byte(RX_DECODED), _save(WRITE_INDEX),
                 load_byte(0x20), _save(WRITE_BYTE),
                 load_byte(0x55), _save(HISTORY),
                 load_byte(0xFF), _save(CRC_HIGH))
    program.label("unstuff_data")
    program.target(call, "read_bit")
    _emit_append_data_bit(program, "unstuff_check")
    program.label("unstuff_next")
    program.emit(_load(WRITE_INDEX))
    program.target(branch_eq, "header_complete", RX_DECODED + 3)
    program.target(_branch_scratch, "check_last_crc_bit", CRC_HIGH)
    program.target(jump, "unstuff_data")
    for bit, pin in ((0, CAN_ZERO), (1, CAN_ONE)):
        program.label("stuff_one" if bit else "stuff_zero")
        program.target(call, "read_bit")
        program.target(branch_eq, f"valid_stuff_{bit}", bit)
        program.target(jump, "stuff_error")
        program.label(f"valid_stuff_{bit}")
        program.emit(_load(HISTORY), sample_in(pin), _save(HISTORY))
        program.target(jump, "unstuff_next")

    program.label("header_complete")
    program.emit(_load(WRITE_BYTE))
    program.target(branch_eq, "parse_header", 1)
    program.target(jump, "unstuff_data")
    program.label("parse_header")
    program.emit(data_seek(RX_DECODED), data_read())
    program.target(branch_bit, "frame_error", 2, 1)
    # Last header byte: identifier bit 0, three dominant control bits, DLC.
    program.emit(data_seek(RX_DECODED + 2), data_read())
    for bit in (6, 5, 4):
        program.target(branch_bit, "frame_error", bit, 1)
    program.target(branch_bit, "dlc_ready", 7, 0)
    program.emit(sample_in(CAN_ZERO))
    for _ in range(7):
        program.target(call, "rotate")
    program.label("dlc_ready")
    program.emit(_save(CRC_LOW), data_read_indexed(CRC_LOW, base=RX_DLC_TABLE))
    program.target(branch_eq, "frame_error", 0)
    program.emit(_save(CRC_HIGH))
    program.target(jump, "unstuff_data")

    program.label("check_last_crc_bit")
    program.emit(_load(WRITE_BYTE))
    program.target(branch_bit, "unstuff_complete", 7, 1)
    program.target(jump, "unstuff_data")
    program.label("unstuff_complete")
    # Append a zero to align the 15-bit CRC. A valid remainder stays zero.
    program.emit(load_byte(0))
    program.target(call, "write_bit")
    # CRC delimiter and remaining fixed-form bits. ACK may have either level.
    for bit in range(13):
        program.target(call, "read_bit")
        if bit != 1:
            program.target(branch_eq, "frame_error", 0)
    _emit_crc_pass(program, RX_DECODED)
    program.emit(_load(CRC_HIGH))
    program.target(branch_eq, "crc_check_low", 0)
    program.target(jump, "crc_error")
    program.label("crc_check_low")
    program.emit(_load(CRC_LOW))
    program.target(branch_eq, "result", 0)
    program.label("crc_error")
    program.emit(load_byte(2))
    program.target(jump, "result")
    program.label("stuff_error")
    program.emit(load_byte(1))
    program.target(jump, "result")
    program.label("frame_error")
    program.emit(load_byte(3))

    # The result status precedes the unstuffed header, payload and CRC bytes.
    program.label("result")
    program.emit(data_seek(RX_STATUS), data_write(), data_seek(RX_STATUS),
                 *configure_burst(READBACK_CLOCKS, tx=CAN_READBACK))
    program.target(branch_eq, "valid_result", 0)
    program.emit(set_pins(CRC_FEEDBACK | valid | done, enables=valid | done, levels=done))
    program.target(jump, "result_burst")
    program.label("valid_result")
    program.emit(set_pins(CRC_FEEDBACK | valid | done, enables=valid | done, levels=valid | done),
                 wait_clocks(1))
    program.label("result_burst")
    program.emit(burst_transfer(RX_RESULT_BYTES, timed_tx=True), HALT)
    _emit_bit_io(program)
    _emit_crc_subroutines(program)
    table = bytes(RX_DECODED + 4 + length for length in range(9)) + bytes(7)
    data = bytes(RX_DLC_TABLE) + table
    return program.assemble(), data


def can_transmit_active(identifier, payload=b"", *, bitrate=500_000):
    """Transmit a standard frame with bus monitoring at each sample point."""
    if bitrate not in BIT_CLOCKS:
        raise ValueError("CAN bitrate must be 500000 or 1000000")
    period = BIT_CLOCKS[bitrate]
    sample = period * 5 // 8 + 2  # Account for two synchronized input clocks.
    wire = standard_frame_bits(identifier, payload)
    body = _standard_body(identifier, payload)
    # Only recessive identifier/RTR data bits participate in arbitration.
    arbitration_slots = {len(stuff_bits(body[:index]))
                         for index in range(1, 13) if body[index]}
    ack_index = len(wire) - 12
    program = Assembler()
    tx, done, lost, error, valid = (1 << pin for pin in
                                  (CAN_TX, CAN_DONE, CAN_ARB_LOST, CAN_ERROR, CAN_VALID))
    program.emit(set_pins(tx | done | lost | error | valid,
                          enables=tx | done | lost | error | valid, levels=tx))
    program.label("idle")
    # Check bus idle at half-bit intervals before initiating transmission.
    for check in range(23):
        program.target(branch_pin, "idle", CAN_RX, 0)
        if check != 22:
            program.emit(wait_clocks(period // 2 - 1))
    for index, bit in enumerate(wire):
        if index == ack_index:
            target = "ack"
        elif index in arbitration_slots:
            target = "arbitrate"
        else:
            target = "send_one" if bit else "send_zero"
        program.target(call, target)
    program.emit(set_pins(done | valid, enables=done | valid, levels=done | valid), HALT)
    # From the drive edge: sample at S, wait at S+1, RETURN and the next
    # CALL occupy the two cycles immediately before the next drive.
    for name, level, observed, failure in (
        ("send_zero", 0, 0, "tx_error"), ("send_one", 1, 1, "tx_error"),
        ("arbitrate", 1, 1, "arbitration_lost"), ("ack", 1, 0, "tx_error"),
    ):
        program.label(name)
        program.emit(drive(level, sample, CAN_TX))
        program.target(branch_pin, failure, CAN_RX, 1 - observed)
        program.emit(wait_clocks(period - sample - 3), RETURN)
    program.label("arbitration_lost")
    program.emit(set_pins(done | lost, enables=done | lost, levels=done | lost), HALT)
    program.label("tx_error")
    program.emit(wait_clocks(period - sample - 1),
                 drive(0, 6 * period, CAN_TX), drive(1, 11 * period, CAN_TX),
                 set_pins(done | error, enables=done | error, levels=done | error), HALT)
    return program.assemble(), b""


# CRC chunks hold bits 14:12, 11:8, 7:4 and 3:0 of the 15-bit state.
# The corresponding polynomial chunks are 4, 5, 9 and 9.
LIVE_CRC = (0, 1, 2, 3)
LIVE_HISTORY, LIVE_COUNT, LIVE_MODE, LIVE_HEADER = range(4, 8)
# Repeated rows overlap: XOR with the top bit of a chunk is a rotation
# by half its range. This leaves space for the sixteen-entry DLC table.
LIVE_DLC_TABLE = 46
LIVE_TABLE = bytes(
    [value & 7 for value in range(20)]
    + [(value & 7) ^ 2 for value in range(16)]
    + [value & 3 for value in range(10)]
    + [49] + [64 - 8 * length for length in range(1, 9)] + [0xFF] * 7
)


def _emit_live_crc_group_step(program, *, feedback):
    """Advance four CRC chunks in 21 cycles through shared lookup tables.

    Lookup returns the low width-1 bits XOR the upper polynomial taps.
    SAMPLE_IN appends the carry XOR the lowest tap. Update high to low so
    every carry comes from the old state.
    """
    widths = (3, 4, 4, 4)
    taps = (4, 5, 9, 9)
    bases = (38, 20, 4, 4) if feedback else (36, 0, 0, 0)
    for group, (register, base, tap) in enumerate(zip(LIVE_CRC, bases, taps)):
        invert = bool(feedback and tap & 1)
        if group == 3:
            program.emit(data_read_indexed(register, base=base),
                         sample_in(CAN_ONE if invert else CAN_ZERO), _save(register))
            continue
        high = f"carry_{int(feedback)}_{group}"
        finish = f"carry_done_{int(feedback)}_{group}"
        program.emit(_load(LIVE_CRC[group + 1]))
        program.target(branch_bit, high, widths[group + 1] - 1, 1)
        program.emit(data_read_indexed(register, base=base),
                     sample_in(CAN_ONE if invert else CAN_ZERO), _save(register))
        program.target(jump, finish)
        program.label(high)
        program.emit(data_read_indexed(register, base=base),
                     sample_in(CAN_ZERO if invert else CAN_ONE), _save(register),
                     wait_clocks(1))
        program.label(finish)


def can_receive_active(*, bitrate=500_000):
    """Check a standard frame while it arrives and acknowledge a valid CRC."""
    if bitrate not in BIT_CLOCKS:
        raise ValueError("CAN bitrate must be 500000 or 1000000")
    period = BIT_CLOCKS[bitrate]
    sample = period * 5 // 8
    remaining = period - sample
    program = Assembler()
    e, l, t = program.emit, program.label, program.target
    # Masked branches can target only the first sixteen instruction slots.
    for name, target in (("entry", "live_main"), ("five_zeros", "stuff_one_pad"),
                         ("five_ones", "stuff_zero_pad"), ("controls_ok", "clear_header")):
        l(name)
        t(jump, target)
    l("live_main")
    tx, ready, done, error, valid = (1 << pin for pin in
                                   (CAN_TX, CAN_READY, CAN_DONE, CAN_ERROR, CAN_VALID))
    outputs = tx | ready | done | error | valid | CRC_FEEDBACK
    e(set_pins(outputs, enables=outputs, levels=tx | (1 << CAN_ONE)))
    l("live_idle")
    e(drive(0, 1, CAN_READY), load_byte(0), _save(LIVE_COUNT),
      *(_save(register) for register in LIVE_CRC), _save(LIVE_HEADER), _save(LIVE_MODE),
      load_byte(0x55), _save(LIVE_HISTORY))
    l("live_idle_check")
    t(branch_pin, "live_idle", CAN_RX, 0)
    e(data_read_indexed(LIVE_COUNT, advance=True), _load(LIVE_COUNT))
    t(branch_eq, "live_arm", 23)
    e(wait_clocks(period // 2 - 5))
    t(jump, "live_idle_check")
    l("live_arm")
    e(load_byte(45), _save(LIVE_COUNT), drive(1, 1, CAN_READY))
    t(branch_pin, "live_candidate", CAN_RX, 0)
    e(wait_edge(CAN_RX, 0))
    l("live_candidate")
    e(wait_clocks(sample - 5))
    t(branch_pin, "live_idle", CAN_RX, 1)
    e(drive(0, 1, CAN_READY))

    l("sample_load")
    e(_load(LIVE_HISTORY))
    l("sample_data")
    e(sample_in(CAN_RX), _save(LIVE_HISTORY))
    t(branch_bit, "live_input_one", 0, 1)
    for bit, pin in ((0, CAN_ZERO), (1, CAN_ONE)):
        if bit:
            l("live_input_one")
        e(_load(LIVE_HEADER), sample_in(pin), _save(LIVE_HEADER), _load(LIVE_CRC[0]))
        t(branch_bit, "live_feedback", 2, 1 - bit)
        t(jump, "live_no_feedback")
    l("live_feedback")
    e(wait_clocks(1))
    _emit_live_crc_group_step(program, feedback=True)
    t(jump, "live_count")
    l("live_no_feedback")
    _emit_live_crc_group_step(program, feedback=False)
    t(jump, "live_count")

    # Cycle 31 from sample_data. Header count runs 45..64, payload count
    # starts at 64 - 8*DLC, and CRC count runs 49..64.
    l("live_count")
    e(data_read_indexed(LIVE_COUNT, advance=True), _load(LIVE_COUNT))
    t(branch_eq, "live_boundary", 64)
    t(branch_eq, "live_control_check", 60)
    e(wait_clocks(15))
    t(jump, "live_post")
    l("live_control_check")
    e(_load(LIVE_MODE))
    t(branch_eq, "live_controls", 0)
    e(wait_clocks(13))
    t(jump, "live_post")
    l("live_controls")
    e(_load(LIVE_HEADER))
    t(branch_byte, "controls_ok", 7, 0)
    t(jump, "header_error")
    l("clear_header")
    e(load_byte(0), _save(LIVE_HEADER), wait_clocks(8))
    t(jump, "live_post")
    l("live_boundary")
    e(_load(LIVE_MODE))
    t(branch_eq, "live_dlc", 0)
    t(branch_eq, "live_payload_end", 1)
    e(load_byte(3), _save(LIVE_MODE), wait_clocks(11))
    t(jump, "live_post")
    l("live_payload_end")
    e(load_byte(49), _save(LIVE_COUNT), load_byte(2), _save(LIVE_MODE), wait_clocks(9))
    t(jump, "live_post")
    l("live_dlc")
    e(data_read_indexed(LIVE_HEADER, base=LIVE_DLC_TABLE))
    t(branch_eq, "header_error", 0xFF)
    e(_save(LIVE_COUNT))
    t(branch_eq, "live_empty", 49)
    e(load_byte(1))
    t(jump, "live_save_mode")
    l("live_empty")
    e(load_byte(2), wait_clocks(1))
    l("live_save_mode")
    e(_save(LIVE_MODE), wait_clocks(7))
    t(jump, "live_post")

    # Cycle 51. Select the next physical sample at exactly the bit period.
    l("live_post")
    e(_load(LIVE_HISTORY))
    t(branch_byte, "five_zeros", 0x1F, 0)
    t(branch_byte, "five_ones", 0x1F, 0x1F)
    e(_load(LIVE_MODE))
    t(branch_eq, "delimiter_pad", 3)
    e(wait_clocks(period - 58))
    t(jump, "sample_load")
    l("delimiter_pad")
    e(wait_clocks(period - 57))
    t(jump, "delimiter")
    for bit in (1, 0):
        l("stuff_one_pad" if bit else "stuff_zero_pad")
        e(wait_clocks(period - (55 if bit else 56)), _load(LIVE_HISTORY),
          sample_in(CAN_RX), _save(LIVE_HISTORY))
        t(branch_bit, "stuff_error_live", 0, 1 - bit)
        e(_load(LIVE_MODE))
        t(branch_eq, "stuff_delimiter", 3)
        e(wait_clocks(period - 7))
        t(jump, "sample_load")
    l("stuff_delimiter")
    e(wait_clocks(period - 6))
    t(jump, "delimiter")

    l("delimiter")
    t(branch_pin, "form_error_live", CAN_RX, 0)
    for index, register in enumerate(LIVE_CRC):
        e(_load(register))
        t(branch_eq, f"crc_zero_{index}", 0)
        # A CRC error is signaled after the ACK delimiter, not in ACK.
        e(wait_clocks(remaining + 2 * period - (4 + 2 * index)))
        t(jump, "error_flag")
        l(f"crc_zero_{index}")
    e(wait_clocks(remaining - 9), drive(0, period, CAN_TX),
      drive(1, sample, CAN_TX))
    for index in range(11):
        t(branch_pin, "form_error_live", CAN_RX, 0)
        if index != 10:
            e(wait_clocks(period - 1))
    e(set_pins(CRC_FEEDBACK | valid | done, enables=valid | done, levels=valid | done), HALT)
    l("stuff_error_live")
    e(wait_clocks(remaining - 4))
    t(jump, "error_flag")
    l("form_error_live")
    e(wait_clocks(remaining - 2))
    t(jump, "error_flag")
    l("header_error")
    # Unsupported frame format suppresses ACK and reports a local rejection.
    e(set_pins(CRC_FEEDBACK | done | error, enables=done | error, levels=done | error), HALT)
    l("error_flag")
    e(drive(0, 6 * period, CAN_TX), drive(1, 11 * period, CAN_TX),
      set_pins(CRC_FEEDBACK | done | error, enables=done | error, levels=done | error), HALT)
    return program.assemble(), LIVE_TABLE


def decode_capture(data):
    """Extract the first standard data frame from a packed MSB-first capture."""
    wire = iter(bit for byte in data for bit in msb_bits(byte, 8))

    def read_bit():
        bit = next(wire, None)
        if bit is None:
            raise ValueError("Truncated CAN capture")
        return bit

    decoded = []
    protected_length = 19
    previous, run = None, 0
    while len(decoded) < protected_length:
        bit = read_bit()
        decoded.append(bit)
        run = run + 1 if bit == previous else 1
        previous = bit
        if run == 5:
            previous = read_bit()
            if previous == bit:
                raise ValueError("Invalid CAN stuff bit")
            run = 1
        if len(decoded) == 19:
            if decoded[0] or any(decoded[12:15]):
                raise ValueError("Expected a standard CAN data frame")
            dlc = int("".join(map(str, decoded[15:19])), 2)
            if dlc > 8:
                raise ValueError("Unsupported CAN DLC")
            protected_length = 19 + 8 * dlc + 15

    if crc15(decoded):
        raise ValueError("CAN CRC-15 mismatch")
    trailer = [read_bit() for _ in range(13)]
    if trailer[0] != 1 or any(bit != 1 for bit in trailer[2:]):
        raise ValueError("Invalid CAN frame trailer")
    identifier = int("".join(map(str, decoded[1:12])), 2)
    payload = bytes(int("".join(map(str, decoded[index:index + 8])), 2)
                    for index in range(19, protected_length - 15, 8))
    return identifier, payload, trailer[1] == 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("identifier", nargs="?", type=lambda value: int(value, 0))
    parser.add_argument("byte", nargs="*", type=lambda value: int(value, 0))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--receive", action="store_true", help="Capture 136 raw CAN bits from SOF")
    mode.add_argument("--decode", metavar="HEX", help="Decode a packed capture")
    processing = parser.add_mutually_exclusive_group()
    processing.add_argument("--on-chip", action="store_true",
                            help="Use on-chip CRC and stuffing generation or checking")
    processing.add_argument("--active", action="store_true",
                            help="Monitor bus errors and arbitration, or validate and ACK live")
    parser.add_argument("--bitrate", type=int, choices=BIT_CLOCKS, default=500_000)
    args = parser.parse_args()
    try:
        if args.decode is not None:
            if args.identifier is not None or args.byte or args.on_chip or args.active:
                parser.error("--decode takes only the packed capture")
            identifier, payload, acknowledged = decode_capture(bytes.fromhex(args.decode))
            print(f"ID 0x{identifier:03X}, DLC {len(payload)}, "
                  f"data {payload.hex(' ').upper()}, ACK {'dominant' if acknowledged else 'recessive'}")
        elif args.receive:
            if args.identifier is not None or args.byte:
                parser.error("--receive takes no identifier or payload")
            receive = can_receive_active if args.active else can_receive_checked if args.on_chip else can_receive
            words, data = receive(bitrate=args.bitrate)
            print_upload(words, data=data, extended=True)
        else:
            if args.identifier is None:
                parser.error("Specify an identifier for transmission or --receive")
            transmit = can_transmit_active if args.active else can_transmit_encoded if args.on_chip else can_transmit
            words, data = transmit(args.identifier, args.byte, bitrate=args.bitrate)
            print_upload(words, data=data, extended=True)
    except ValueError as error:
        parser.error(str(error))
