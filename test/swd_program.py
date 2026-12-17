"""Build a firmware-only SWD IDCODE responder."""

import argparse

from assembler import Assembler
from uart_program import (
    HALT, branch_eq, data_read_indexed, jump, load_byte, print_upload, set_pins,
    shift_in, wait_edge,
)

SWCLK, SWDIO = 0, 1
DEFAULT_IDCODE = 0x2BA01477


def swd_idcode(idcode=DEFAULT_IDCODE):
    if type(idcode) is not int or not 0 <= idcode <= 0xFFFFFFFF or not idcode & 1:
        raise ValueError("SWD IDCODE must be a 32-bit integer with bit 0 set")

    # A byte per wire bit lets the same loop send ACK, data and parity.
    # The value 2 marks the end of the response table.
    data = bytes([1, 0, 0, *((idcode >> bit) & 1 for bit in range(32)), idcode.bit_count() & 1, 2])
    program = Assembler()
    mask = 1 << SWDIO
    rising = wait_edge(SWCLK, 1)
    release = set_pins(mask, enables=0, levels=0)
    index = 0

    program.label("request")
    # Consume a high start bit on a rising edge, then retain it in bit 0
    # as the other seven bits shift in. The IDCODE request is exactly 0xA5,
    # including even parity across APnDP, RnW, and both address bits.
    program.emit(load_byte(0x80), wait_edge(SWCLK, 1, other_level=1),
                 shift_in(SWCLK, 1, 7, data_pin=SWDIO, lsb_first=True))
    program.target(branch_eq, "respond", 0xA5)
    program.emit(HALT)

    program.label("respond")
    program.emit(load_byte(0), 0xC00008 | index)
    program.label("send_bit")
    program.emit(data_read_indexed(index, advance=True))
    program.target(branch_eq, "turn_back", 2)
    program.target(branch_eq, "send_one", 1)
    program.emit(rising, set_pins(mask, enables=mask, levels=0))
    program.target(jump, "send_bit")
    program.label("send_one")
    program.emit(rising, set_pins(mask, enables=mask, levels=mask))
    program.target(jump, "send_bit")

    # The first response bit is launched on the rise after the park bit.
    # Release on the rise that ends the parity bit, then wait one more rise.
    program.label("turn_back")
    program.emit(rising, release, rising)
    program.target(jump, "request")
    return program.assemble(), data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idcode", type=lambda value: int(value, 0), default=DEFAULT_IDCODE)
    args = parser.parse_args()
    try:
        words, data = swd_idcode(args.idcode)
        print_upload(words, data=data, extended=True)
    except ValueError as error:
        parser.error(str(error))
