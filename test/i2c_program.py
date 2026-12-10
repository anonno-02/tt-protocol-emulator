"""Generate Vicarius I²C target demo programs."""

import argparse

from assembler import Assembler
from uart_program import (
    HALT, branch_byte, branch_eq, branch_pin, load_byte, open_drain,
    print_upload, shift_in, shift_out, wait_edge,
)

SDA = 0
SCL = 1


def address_ack(address=0x48):
    if not 0 <= address <= 0x7F:
        raise ValueError("I²C address must fit in seven bits")
    program = Assembler(pins={"SDA": SDA, "SCL": SCL})
    sda, scl = program.pin("SDA"), program.pin("SCL")
    program.emit(wait_edge(sda, 0, other_level=1))  # START
    program.emit(*([shift_in(scl, 1, data_pin=sda)] * 8))
    program.target(branch_byte, "ack", 0xFE, address << 1)
    program.emit(HALT)
    program.label("ack")
    program.emit(
        wait_edge(scl, 0),
        open_drain(1, 1, pin=sda),
        wait_edge(scl, 1),
        wait_edge(scl, 0),
        open_drain(0, 1, pin=sda),
    )
    return program.assemble()


def tmp117_id():
    """Accept a combined read of register 0x0F and reply with 0x0117."""
    program = Assembler(pins={"SDA": SDA, "SCL": SCL})
    sda, scl = program.pin("SDA"), program.pin("SCL")
    start = wait_edge(sda, 0, other_level=1)
    scl_fall, scl_rise = wait_edge(scl, 0), wait_edge(scl, 1)
    release = open_drain(0, 1, pin=sda)
    ack = [scl_fall, open_drain(1, 1, pin=sda), scl_rise]
    ack_and_release = [*ack, scl_fall, release]
    receive = shift_in(scl, 1, bits=8, data_pin=sda)
    send = shift_out(0, clock_pin=scl, data_pin=sda)
    program.emit(start)

    for expected, label in ((0x90, "ack_write_address"), (0x0F, "ack_pointer")):
        program.emit(receive)
        program.target(branch_eq, label, expected)
        program.emit(HALT)
        program.label(label)
        program.emit(*ack_and_release)

    program.emit(start, receive)
    program.target(branch_eq, "ack_read_address", 0x91)
    program.emit(HALT)
    program.label("ack_read_address")
    program.emit(*ack)
    # SHIFT_OUT sends its first bit on the falling edge ending the preceding ACK.
    program.emit(load_byte(0x01), send, scl_rise, scl_fall, release, scl_rise)
    program.target(branch_pin, "send_second", sda, 0)
    program.emit(HALT)
    program.label("send_second")
    program.emit(load_byte(0x17), send, scl_rise, scl_fall, release, scl_rise, scl_fall, HALT)
    return program.assemble()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Print an I²C target upload frame.")
    parser.add_argument("address", nargs="?", default=0x48, type=lambda value: int(value, 0))
    parser.add_argument("--tmp117-id", action="store_true", help="Generate the ID register demo")
    args = parser.parse_args()
    try:
        print_upload(tmp117_id() if args.tmp117_id else address_ack(args.address))
    except ValueError as error:
        parser.error(str(error))
