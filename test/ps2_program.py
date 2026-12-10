"""Build a PS/2 keyboard-to-host transmitter from Vicarius instructions."""

import argparse

from assembler import Assembler
from uart_program import (
    DATA_BUFFER_BYTES, HALT, branch_bit, branch_data_end, branch_eq, branch_pin,
    call, data_read, jump, load_byte, open_drain, print_upload,
)

DATA, CLOCK = 0, 1
SETUP_CLOCKS = 300  # 15 us at the 20 MHz project clock.
LOW_CLOCKS = 600    # 30 us.
HOLD_CLOCKS = 300   # 15 us after the rising edge.
IDLE_TICKS = 4     # 51.2 us in the engine's 256-clock timer units.


def ps2_keyboard():
    """Send the preloaded buffer as 11-bit, odd-parity PS/2 frames."""
    program = Assembler(pins={"DATA": DATA, "CLOCK": CLOCK})
    data, clock = program.pin("DATA"), program.pin("CLOCK")
    emit, label, target = program.emit, program.label, program.target
    byte_register, parity_register = 0, 1

    def send_bit(level):
        emit(open_drain(1 - level, SETUP_CLOCKS, pin=data))
        target(call, "clock_pulse")

    label("next_byte")
    target(branch_data_end, "done")
    label("wait_idle")
    target(branch_pin, "wait_idle", clock, 0)
    target(branch_pin, "wait_idle", data, 0)
    emit(0xB00000 | IDLE_TICKS)
    label("check_idle")
    target(branch_pin, "wait_idle", clock, 0)
    target(branch_pin, "wait_idle", data, 0)
    target(lambda address: 0xB80000 | address, "start_frame")
    target(jump, "check_idle")

    label("start_frame")
    # Start with odd parity for zero ones. Toggle it for every transmitted one.
    emit(load_byte(1), 0xC00008 | parity_register, data_read(), 0xC00008 | byte_register)
    send_bit(0)
    for bit in range(8):
        target(branch_bit, f"bit_{bit}_one", bit, 1)
        send_bit(0)
        target(jump, f"bit_{bit}_done")
        label(f"bit_{bit}_one")
        target(call, "toggle_parity")
        send_bit(1)
        label(f"bit_{bit}_done")

    emit(0xC00000 | parity_register)
    target(branch_eq, "parity_one", 1)
    send_bit(0)
    target(jump, "stop")
    label("parity_one")
    send_bit(1)
    label("stop")
    send_bit(1)
    target(jump, "next_byte")
    label("done")
    emit(HALT)

    label("clock_pulse")
    emit(open_drain(1, LOW_CLOCKS, pin=clock), open_drain(0, HOLD_CLOCKS, pin=clock), 0xA40000)
    label("toggle_parity")
    emit(0xC00000 | parity_register)
    target(branch_eq, "set_parity", 0)
    emit(load_byte(0))
    target(jump, "save_parity")
    label("set_parity")
    emit(load_byte(1))
    label("save_parity")
    emit(0xC00008 | parity_register, 0xC00000 | byte_register, 0xA40000)
    return program.assemble()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Print a PS/2 keyboard transmitter upload frame.")
    parser.add_argument("byte", nargs="+", type=lambda value: int(value, 0),
                        help=f"One to {DATA_BUFFER_BYTES} scan-code bytes, for example 0x1C 0xF0 0x1C")
    args = parser.parse_args()
    try:
        print_upload(ps2_keyboard(), data=args.byte)
    except ValueError as error:
        parser.error(str(error))
