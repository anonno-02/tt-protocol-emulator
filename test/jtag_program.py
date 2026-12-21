"""Assemble a four-wire JTAG TAP with IDCODE and BYPASS for a 60 MHz core."""

import argparse

from assembler import Assembler
from uart_program import (
    branch_bit, branch_byte, branch_eq, branch_pin, data_read_indexed,
    data_write_indexed, jump, load_byte, print_upload, set_pins, shift_in, wait_edge,
)

TCK, TMS, TDI, TDO = 0, 1, 2, 3
DEFAULT_IDCODE = 0x1A2B3C4D  # Synthetic lab identifier.
IDCODE = 0x1
BYPASS = 0xF

# Scratch registers for the latched instruction and the two IDCODE cursors.
ACTIVE, READ, WRITE = 0, 1, 2
LOAD_SCRATCH = 0xC00000
STORE_SCRATCH = 0xC00008


def jtag_tap(idcode=DEFAULT_IDCODE):
    if type(idcode) is not int or not 0 <= idcode <= 0xFFFFFFFF or not idcode & 1:
        raise ValueError("JTAG IDCODE must be a 32-bit integer with bit 0 set")

    program = Assembler()
    rising = wait_edge(TCK, 1)
    falling = wait_edge(TCK, 0)
    sample_tdi = shift_in(TCK, 1, data_pin=TDI, lsb_first=True)
    mask = 1 << TDO
    release = set_pins(mask, enables=0, levels=0)

    def transition(low, high):
        program.emit(rising)
        program.target(branch_pin, high, TMS, 1)
        program.target(jump, low)

    # The program counter encodes the TAP state. Five high TMS clocks reach
    # reset from any state, so the host can restart without another upload.
    program.label("reset")
    program.emit(load_byte(IDCODE), STORE_SCRATCH | ACTIVE)
    transition("idle", "reset")
    program.label("select_idcode")
    program.emit(load_byte(IDCODE), STORE_SCRATCH | ACTIVE)
    # Idle, Update-DR and the end of Update-IR have identical successors.
    program.label("update_dr")
    program.label("idle")
    transition("idle", "select_dr")
    program.label("select_dr")
    transition("capture_dr", "select_ir")
    program.label("select_ir")
    transition("capture_ir", "reset")

    # SHIFT_IN inserts TDI at bit 7. The four-bit IR lives in bits 7:4.
    program.label("capture_ir")
    program.emit(load_byte(0x10))
    transition("shift_ir", "exit1_ir")
    program.label("update_ir")
    program.emit(falling)
    program.target(branch_byte, "select_idcode", 0xF0, IDCODE << 4)
    # All unimplemented instructions select the one-bit bypass path.
    program.emit(load_byte(BYPASS), STORE_SCRATCH | ACTIVE)
    program.target(jump, "idle")

    program.label("capture_dr")
    program.emit(LOAD_SCRATCH | ACTIVE)
    program.target(branch_eq, "capture_bypass", BYPASS)
    program.emit(load_byte(0), STORE_SCRATCH | READ, STORE_SCRATCH | WRITE)
    transition("shift_id", "exit1_id")
    program.label("capture_bypass")
    program.emit(load_byte(0))
    transition("shift_bypass", "exit1_bypass")

    # Each scan path keeps its own pause/resume labels so the shift register
    # survives a pause. Prepare TDO during TCK high and drive only after falling.
    for scan, output_bit in (("ir", 4), ("bypass", 7), ("id", 7)):
        update = "update_ir" if scan == "ir" else "update_dr"
        program.label(f"shift_{scan}")
        if scan == "id":
            # Read the immutable ID first, then replay incoming TDI delayed by
            # 32 shifts. Restart both cursors before reusing the upper half.
            program.emit(LOAD_SCRATCH | WRITE)
            program.target(branch_eq, "wrap", 32)
            program.target(jump, "read_id")
            program.label("wrap")
            program.emit(STORE_SCRATCH | READ, load_byte(0), STORE_SCRATCH | WRITE)
            program.label("read_id")
            program.emit(data_read_indexed(READ, advance=True))

        program.target(branch_bit, f"one_{scan}", output_bit, 1)
        program.emit(falling, set_pins(mask, enables=mask, levels=0))
        program.target(jump, f"sample_{scan}")
        program.label(f"one_{scan}")
        program.emit(falling, set_pins(mask, enables=mask, levels=mask))
        program.label(f"sample_{scan}")
        program.emit(sample_tdi)
        if scan == "id":
            program.emit(data_write_indexed(WRITE, base=32, advance=True))
        program.target(branch_pin, f"exit1_{scan}", TMS, 1)
        program.target(jump, f"shift_{scan}")

        program.label(f"exit1_{scan}")
        program.emit(falling, release)
        transition(f"pause_{scan}", update)
        program.label(f"pause_{scan}")
        transition(f"pause_{scan}", f"exit2_{scan}")
        program.label(f"exit2_{scan}")
        transition(f"shift_{scan}", update)

    data = bytes(((idcode >> bit) & 1) << 7 for bit in range(32))
    return program.assemble(), data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idcode", type=lambda value: int(value, 0), default=DEFAULT_IDCODE)
    args = parser.parse_args()
    try:
        words, data = jtag_tap(args.idcode)
        print_upload(words, data=data, extended=True)
    except ValueError as error:
        parser.error(str(error))
