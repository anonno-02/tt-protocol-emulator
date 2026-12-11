"""Receive low-speed USB NRZI with Vicarius and decode the capture in Python."""

import argparse
from dataclasses import dataclass

from assembler import Assembler
from uart_program import HALT, branch_pin, call, jump, print_upload, set_pins, wait_clocks, wait_edge
from usb_ls_program import D_MINUS, D_PLUS, DATA_PIDS, HANDSHAKE_PIDS

RX_BIT, RX_STROBE, RX_DONE, RX_ERROR, RX_PREVIOUS_J = range(2, 7)
TOKEN_PIDS = {"OUT": 0xE1, "IN": 0x69, "SETUP": 0x2D}
PID_NAMES = {code: name for name, code in (DATA_PIDS | HANDSHAKE_PIDS | TOKEN_PIDS).items()}


def usb_ls_receiver():
    """Build the one-packet receiver, which streams decoded bits on a strobe."""
    program = Assembler(pins={
        "D_MINUS": D_MINUS, "D_PLUS": D_PLUS, "BIT": RX_BIT, "STROBE": RX_STROBE,
        "DONE": RX_DONE, "ERROR": RX_ERROR, "PREVIOUS_J": RX_PREVIOUS_J,
    })
    minus = program.pin("D_MINUS")
    plus = program.pin("D_PLUS")
    previous_pin = program.pin("PREVIOUS_J")
    bit, strobe = 1 << program.pin("BIT"), 1 << program.pin("STROBE")
    done, error = 1 << program.pin("DONE"), 1 << program.pin("ERROR")
    previous_j = 1 << previous_pin
    report_mask = bit | strobe | previous_j
    outputs = report_mask | done | error
    emit, label, target = program.emit, program.label, program.target

    def branch_bus(name, levels):
        # BRANCH_PINS compares both synchronized USB pins (uio[1:0]).
        target(lambda value, address: 0xD00000 | (value << 7) | address, name, levels)

    clear_strobe = set_pins(strobe, enables=strobe, levels=0)
    emit(set_pins(outputs, enables=outputs, levels=previous_j))
    label("wait_idle")
    branch_bus("wait_sync", 0b01)
    target(jump, "wait_idle")
    label("wait_sync")
    # SOP supplies the first zero and anchors the first edge-search window.
    emit(wait_edge(minus, 0, other_level=1), 0xB00008, wait_clocks(3))
    branch_bus("first_bit", 0b10)
    target(jump, "invalid_line")
    label("first_bit")
    emit(set_pins(report_mask, enables=report_mask, levels=strobe), clear_strobe, wait_clocks(1))

    label("receive")
    # An unchanged symbol consumes 12 clocks including CALL and RETURN.
    # The caller supplies 1, 1 and 2 extra clocks for a 40-clock group.
    for _ in range(2):
        target(call, "receive_bit")
        emit(wait_clocks(1))
    target(call, "receive_bit")
    target(lambda address: 0xB80000 | address, "error")
    target(jump, "receive")

    label("receive_bit")
    target(branch_pin, "previous_j", previous_pin, 1)
    for old_j, name in ((False, "k"), (True, "j")):
        if old_j:
            label("previous_j")
        # Probe both sides of the predicted transition, at CALL cycles 2–7.
        for _ in range(6):
            target(branch_pin, f"changed_from_{name}", minus, int(not old_j))
        target(branch_pin, "invalid_line", plus, int(old_j))
        levels = strobe | bit | (previous_j if old_j else 0)
        emit(set_pins(report_mask, enables=report_mask, levels=levels), clear_strobe, 0xA40000)

    for old_j, name in ((False, "k"), (True, "j")):
        label(f"changed_from_{name}")
        # A transition at cycle 4 leaves the period on schedule. Earlier or
        # later detections advance the next window by up to 2 clocks or delay it by 3.
        emit(wait_clocks(3))
        target(branch_pin, "invalid_line", plus, int(not old_j))
        levels = strobe | (0 if old_j else previous_j)
        emit(set_pins(report_mask, enables=report_mask, levels=levels), clear_strobe, 0xA40000)

    label("invalid_line")
    target(branch_pin, "error", minus, 1)  # SE1 or a late J-to-K change.
    branch_bus("check_second_se0", 0)
    target(jump, "error")
    label("check_second_se0")
    # Two dispatch clocks plus the wait and branch give a 13-clock interval.
    emit(wait_clocks(10))
    branch_bus("check_eop_j", 0)
    target(jump, "error")
    label("check_eop_j")
    emit(wait_clocks(12))
    branch_bus("done", 0b01)
    label("error")
    emit(set_pins(done | error, enables=done | error, levels=done | error), HALT)
    label("done")
    emit(set_pins(done, enables=done, levels=done), HALT)
    return program.assemble()


@dataclass(frozen=True)
class ReceivedPacket:
    pid: str
    payload: bytes = b""
    address: int | None = None
    endpoint: int | None = None


def _crc_residue(data, width, polynomial):
    mask = (1 << width) - 1
    state = mask
    for byte in data:
        for index in range(8):
            feedback = (state >> (width - 1)) ^ ((byte >> index) & 1)
            state = ((state << 1) & mask) ^ (polynomial if feedback else 0)
    return state


def decode_usb_bits(bits):
    """Remove stuffing and validate a captured, already NRZI-decoded packet."""
    unstuffed = []
    ones = 0
    for bit in bits:
        if bit not in (0, 1):
            raise ValueError("Captured data must contain only zero and one bits")
        if ones == 6:
            if bit:
                raise ValueError("Missing USB stuffed zero")
            ones = 0
        else:
            unstuffed.append(bit)
            ones = ones + 1 if bit else 0
    if ones == 6:
        raise ValueError("Missing final USB stuffed zero")
    if len(unstuffed) < 16 or len(unstuffed) % 8:
        raise ValueError("USB packet must contain complete SYNC, PID and byte fields")
    packet = bytes(sum(bit << index for index, bit in enumerate(unstuffed[i:i + 8]))
                   for i in range(0, len(unstuffed), 8))
    if packet[0] != 0x80:
        raise ValueError("Invalid USB SYNC")
    pid_byte = packet[1]
    if (pid_byte >> 4) ^ (pid_byte & 0xF) != 0xF:
        raise ValueError("Invalid USB PID complement")
    pid = PID_NAMES.get(pid_byte)
    if pid in DATA_PIDS:
        if not 4 <= len(packet) <= 12:
            raise ValueError("Invalid low-speed USB data length")
        if _crc_residue(packet[2:], 16, 0x8005) != 0x800D:
            raise ValueError("Invalid USB CRC-16")
        return ReceivedPacket(pid, packet[2:-2])
    if pid in TOKEN_PIDS:
        if len(packet) != 4:
            raise ValueError("Invalid USB token length")
        if _crc_residue(packet[2:], 5, 0x05) != 0x0C:
            raise ValueError("Invalid USB CRC-5")
        token = int.from_bytes(packet[2:], "little")
        return ReceivedPacket(pid, address=token & 0x7F, endpoint=(token >> 7) & 0xF)
    if pid in HANDSHAKE_PIDS and len(packet) == 2:
        return ReceivedPacket(pid)
    raise ValueError("Unsupported USB PID or handshake length")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build a USB receiver upload or decode a bit capture.")
    parser.add_argument("--decode", metavar="BITS", help="Bits sampled at rising RX_STROBE, in wire order")
    args = parser.parse_args()
    try:
        if args.decode is None:
            print_upload(usb_ls_receiver())
        else:
            print(decode_usb_bits(int(bit) for bit in "".join(args.decode.split())))
    except ValueError as error:
        parser.error(str(error))
