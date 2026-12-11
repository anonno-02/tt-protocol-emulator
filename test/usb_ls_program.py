"""Generate and transmit low-speed USB device packets using frozen Vicarius RTL."""

import argparse

from assembler import Assembler
from uart_program import (
    HALT, branch_bit, branch_data_end, branch_pin, data_read, jump, print_upload,
    set_pins, wait_clocks,
)

D_MINUS, D_PLUS = 0, 1
DATA_PIDS = {"DATA0": 0xC3, "DATA1": 0x4B}
HANDSHAKE_PIDS = {"ACK": 0xD2, "NAK": 0x5A, "STALL": 0x1E}
PIDS = DATA_PIDS | HANDSHAKE_PIDS
BIT_CLOCKS = (13, 14, 13) * 2  # Six bits in 80 clocks at 20 MHz.


def _crc16(payload):
    crc = 0xFFFF
    for byte in payload:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return (crc ^ 0xFFFF).to_bytes(2, "little")


def _packed_packet(pid, payload):
    if pid not in PIDS:
        raise ValueError(f"Unsupported USB packet ID {pid!r}")
    if not isinstance(payload, bytes) or len(payload) > 8:
        raise ValueError("Low-speed USB data payload must be 0–8 bytes")
    if pid in HANDSHAKE_PIDS and payload:
        raise ValueError("USB handshake packets have no payload")

    packet = bytes((0x80, PIDS[pid]))  # SYNC followed by the PID.
    if pid in DATA_PIDS:
        packet += payload + _crc16(payload)

    stuffed = []
    ones = 0
    for byte in packet:
        for index in range(8):
            bit = (byte >> index) & 1
            stuffed.append(bit)
            ones = ones + 1 if bit else 0
            if ones == 6:
                stuffed.append(0)
                ones = 0

    group_size = len(BIT_CLOCKS)
    # Ones before SYNC keep the bus idle and align the last bit to a group boundary.
    bits = [1] * (-len(stuffed) % group_size) + stuffed
    return bytes(
        sum(bit << index for index, bit in enumerate(bits[start:start + group_size]))
        for start in range(0, len(bits), group_size)
    )


def _transmitter():
    program = Assembler(pins={"D_MINUS": D_MINUS, "D_PLUS": D_PLUS})
    d_minus = program.pin("D_MINUS")
    j_level, k_level = 1 << d_minus, 1 << program.pin("D_PLUS")
    mask = j_level | k_level
    drive_j = set_pins(mask, enables=mask, levels=j_level)
    drive_k = set_pins(mask, enables=mask, levels=k_level)
    drive_se0 = set_pins(mask, enables=mask, levels=0)
    release = set_pins(mask, enables=0, levels=0)
    emit, label, target = program.emit, program.label, program.target

    target(branch_data_end, "done")
    label("group")
    emit(data_read())
    for bit, period in enumerate(BIT_CLOCKS):
        # The end check, loop branch and next DATA_READ use three clocks.
        budget = period - 3 if bit == len(BIT_CLOCKS) - 1 else period
        keep, to_k, next_bit = (f"keep_{bit}", f"to_k_{bit}", f"next_{bit}")
        target(branch_bit, keep, bit, 1)
        # Pad feedback reads the current differential state. Zero flips J/K.
        target(branch_pin, to_k, d_minus, 1)
        emit(drive_j, wait_clocks(budget - 4))
        target(jump, next_bit)
        label(to_k)
        emit(drive_k, wait_clocks(budget - 4))
        target(jump, next_bit)
        label(keep)
        emit(wait_clocks(budget - 1))
        label(next_bit)

    target(branch_data_end, "eop")
    target(jump, "group")
    label("eop")
    # Align SE0 to the same boundary a subsequent data bit would have used.
    emit(wait_clocks(4), drive_se0, wait_clocks(26), drive_j, wait_clocks(12), release)
    label("done")
    emit(HALT)
    return program.assemble()


def usb_ls_packet(pid, payload=b""):
    """Return the instruction program and packed, bit-stuffed preload data."""
    return _transmitter(), _packed_packet(pid, payload)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate one low-speed USB device packet upload.")
    parser.add_argument("pid", type=str.upper, choices=tuple(PIDS))
    parser.add_argument("payload", nargs="?", default="", help="Payload as hex bytes, for example FF00")
    args = parser.parse_args()
    try:
        instructions, data = usb_ls_packet(args.pid, bytes.fromhex(args.payload))
        print_upload(instructions, data=data)
    except ValueError as error:
        parser.error(str(error))
