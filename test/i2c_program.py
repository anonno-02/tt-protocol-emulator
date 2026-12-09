"""Generate Vicarius I²C target demo programs."""

import argparse

from uart_program import (
    HALT, branch_byte, branch_eq, branch_pin, load_byte, open_drain,
    shift_in, shift_out, upload_nibbles, wait_edge,
)

SDA = 0
SCL = 1


def address_ack(address=0x48):
    if not 0 <= address <= 0x7F:
        raise ValueError("I²C address must fit in seven bits")
    receive = [wait_edge(SDA, 0, other_level=1)]  # START
    receive += [shift_in(SCL, 1)] * 8
    ack_start = len(receive) + 2  # Skip the comparison and mismatch HALT.
    return receive + [
        branch_byte(0xFE, address << 1, ack_start),
        HALT,
        wait_edge(SCL, 0),
        open_drain(1, 1),
        wait_edge(SCL, 1),
        wait_edge(SCL, 0),
        open_drain(0, 1),
    ]


def tmp117_id():
    """Accept a combined read of register 0x0F and reply with 0x0117."""
    start = wait_edge(SDA, 0, other_level=1)
    scl_fall = wait_edge(SCL, 0)
    scl_rise = wait_edge(SCL, 1)
    release = open_drain(0, 1)
    ack = [scl_fall, open_drain(1, 1), scl_rise]
    ack_and_release = [*ack, scl_fall, release]
    program = [start]

    for expected in (0x90, 0x0F):
        program += [shift_in(SCL, 1, bits=8), branch_eq(expected, len(program) + 3), HALT]
        program += ack_and_release

    program += [start, shift_in(SCL, 1, bits=8), branch_eq(0x91, len(program) + 4), HALT]
    program += ack
    # SHIFT_OUT sends its first bit on the falling edge ending the preceding ACK.
    program += [load_byte(0x01), shift_out(0), scl_rise, scl_fall, release, scl_rise]
    program += [branch_pin(SDA, 0, len(program) + 2), HALT]
    program += [load_byte(0x17), shift_out(0), scl_rise, scl_fall, release, scl_rise, scl_fall, HALT]
    return program


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Print an I²C target upload frame.")
    parser.add_argument("address", nargs="?", default=0x48, type=lambda value: int(value, 0))
    parser.add_argument("--tmp117-id", action="store_true", help="Generate the ID register demo")
    args = parser.parse_args()
    try:
        frame = upload_nibbles(tmp117_id() if args.tmp117_id else address_ack(args.address))
    except ValueError as error:
        parser.error(str(error))
    print(" ".join(f"{nibble:X}" for nibble in frame))
