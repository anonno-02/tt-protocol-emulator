"""Match one configured low-speed USB SETUP transaction and send ACK in firmware."""

import argparse
from itertools import groupby

from assembler import Assembler
from uart_program import (
    HALT, branch_bit, branch_pin, call, data_read, jump, print_upload,
    set_pins, wait_clocks, wait_edge,
)
from usb_ls_program import DATA_PIDS, HANDSHAKE_PIDS, _crc16

TOKEN_OK, ERROR, PREVIOUS_J = 4, 5, 6
BIT_CLOCKS = (13, 13, 14) * 2


def _line_symbols(packet):
    symbols = []
    line, ones = 1, 0
    for byte in packet:
        for index in range(8):
            bit = (byte >> index) & 1
            if not bit:
                line ^= 3
            symbols.append(line)
            ones = ones + 1 if bit else 0
            if ones == 6:
                line ^= 3
                symbols.append(line)
                ones = 0
    return symbols


def _pack_reference(packet):
    # SOP itself validates the first K. Pack the remaining J/K symbols.
    remaining = _line_symbols(packet)[1:]
    leading = -len(remaining) % len(BIT_CLOCKS)
    symbols = [1] * leading + remaining
    groups = bytes(
        sum((line == 1) << bit for bit, line in enumerate(symbols[start:start + len(BIT_CLOCKS)]))
        for start in range(0, len(symbols), len(BIT_CLOCKS))
    )
    return leading, groups + b"\x80"


def endpoint_zero_token(pid, address):
    crc = 0x1F
    for index in range(11):
        feedback = (crc ^ (address >> index)) & 1
        crc = (crc >> 1) ^ (0x14 if feedback else 0)
    return bytes((0x80, pid)) + (address | ((crc ^ 0x1F) << 11)).to_bytes(2, "little")


def usb_ls_setup(address, request):
    """Return the program and wire references for an endpoint-zero SETUP."""
    if type(address) is not int or not 0 <= address <= 127:
        raise ValueError("USB address must be 0–127")
    if not isinstance(request, bytes) or len(request) != 8:
        raise ValueError("SETUP requires exactly eight request bytes")
    token = endpoint_zero_token(0x2D, address)
    data = bytes((0x80, DATA_PIDS["DATA0"])) + request + _crc16(request)
    token_start, token_reference = _pack_reference(token)
    data_start, data_reference = _pack_reference(data)

    program = Assembler()
    emit, label, target = program.emit, program.label, program.target
    previous, token_ok, fault = 1 << PREVIOUS_J, 1 << TOKEN_OK, 1 << ERROR
    local_outputs = previous | token_ok | fault

    def branch_bus(levels, destination):
        target(lambda address: 0xD00000 | (levels << 7) | address, destination)

    def finish_sop(start_bit, delay):
        emit(set_pins(previous, enables=previous, levels=0), wait_clocks(delay))
        target(jump, f"bit_{start_bit}")

    def drive_bus(levels, clocks):
        emit(set_pins(3, enables=3, levels=levels), wait_clocks(clocks - 1))

    emit(set_pins(local_outputs, enables=local_outputs, levels=previous), data_read())
    label("idle")
    branch_bus(1, "token_sop")
    target(jump, "idle")
    label("token_sop")
    emit(wait_edge(0, 0, other_level=1))
    finish_sop(token_start, 6)

    for bit, period in enumerate(BIT_CLOCKS):
        label(f"bit_{bit}")
        target(branch_bit, f"expect_j_{bit}", bit, 1)
        target(call, "match_k")
        overhead = 3 if bit == len(BIT_CLOCKS) - 1 else 0
        if period - 11 - overhead:
            emit(wait_clocks(period - 11 - overhead))
        target(jump, f"after_{bit}")
        label(f"expect_j_{bit}")
        target(call, "match_j")
        emit(wait_clocks(period - 10 - overhead))
        label(f"after_{bit}")
    # Match the data-read, marker test and branch budget at the group boundary.
    emit(data_read())
    target(branch_bit, "packet_end", 7, 1)
    target(jump, "bit_0")

    for want_j, name in ((False, "k"), (True, "j")):
        symbol = 1 if want_j else 2
        label(f"match_{name}")
        target(branch_pin, f"held_{name}", PREVIOUS_J, int(want_j))
        for _ in range(6):
            branch_bus(symbol, f"edge_{name}")
        target(jump, "fail")
        label(f"held_{name}")
        emit(wait_clocks(4))
        branch_bus(symbol, f"save_{name}")
        target(jump, "fail")
        label(f"edge_{name}")
        emit(wait_clocks(2))
        label(f"save_{name}")
        emit(set_pins(previous, enables=previous, levels=previous if want_j else 0), 0xA40000)

    label("packet_end")
    emit(0xB00001, wait_clocks(7))  # Arm the data deadline before the token EOP.
    branch_bus(0, "second_se0")
    target(jump, "fail")
    label("second_se0")
    emit(wait_clocks(12))
    branch_bus(0, "eop_j")
    target(jump, "fail")
    label("eop_j")
    emit(wait_clocks(12))
    branch_bus(1, "packet_ok")
    target(jump, "fail")
    label("packet_ok")
    target(branch_pin, "ack", TOKEN_OK, 1)
    emit(set_pins(token_ok, enables=token_ok, levels=token_ok), data_read())
    label("data_sop")
    target(lambda address: 0xB80000 | address, "fail")
    branch_bus(2, "data_start")
    target(jump, "data_sop")
    label("data_start")
    finish_sop(data_start, 4)

    label("ack")
    emit(wait_clocks(30))
    ack = _line_symbols(bytes((0x80, HANDSHAKE_PIDS["ACK"])))
    timed_symbols = ((symbol, BIT_CLOCKS[index % len(BIT_CLOCKS)]) for index, symbol in enumerate(ack))
    for symbol, run in groupby(timed_symbols, key=lambda item: item[0]):
        drive_bus(symbol, sum(clocks for _, clocks in run))
    drive_bus(0, 27)
    drive_bus(1, 13)
    emit(set_pins(3, enables=0, levels=0), HALT)
    label("fail")
    emit(set_pins(fault, enables=fault, levels=fault), HALT)
    return program.assemble(), token_reference + data_reference


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Accept one configured USB SETUP transaction.")
    parser.add_argument("request", help="Eight request bytes in hex, in wire order")
    parser.add_argument("--address", type=int, default=0, help="Device address, default 0")
    args = parser.parse_args()
    try:
        instructions, references = usb_ls_setup(args.address, bytes.fromhex(args.request))
        print_upload(instructions, data=references)
    except ValueError as error:
        parser.error(str(error))
