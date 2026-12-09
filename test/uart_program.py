"""Encode Vicarius pin instructions and loader frames."""

import argparse

HALT = 0
UART_BIT_CLOCKS = 174


def drive(level, clocks):
    if level not in (0, 1) or not 1 <= clocks <= 0xFFFF:
        raise ValueError("DRIVE requires level 0 or 1 and 1–65535 clocks")
    return 0x100000 | (level << 16) | clocks


def open_drain(pull_low, clocks):
    if pull_low not in (0, 1) or not 1 <= clocks <= 0xFFFF:
        raise ValueError("OPEN_DRAIN requires pull_low 0 or 1 and 1–65535 clocks")
    return 0x200000 | (pull_low << 16) | clocks


def branch_pin(pin, level, target):
    if pin not in (0, 1) or level not in (0, 1) or not 0 <= target < 16:
        raise ValueError("BRANCH_PIN requires pin and level 0 or 1 and a target address 0–15")
    return 0x300000 | (pin << 17) | (level << 16) | target


def uart_tx(byte):
    if not 0 <= byte <= 0xFF:
        raise ValueError("UART transmit requires one byte")
    data_bits = [(byte >> bit) & 1 for bit in range(8)]
    levels = [1, 0, *data_bits, 1]  # Idle, start, eight data bits, stop.
    return [drive(level, UART_BIT_CLOCKS) for level in levels] + [HALT]


def upload_nibbles(program):
    if not 1 <= len(program) <= 16:
        raise ValueError("Program must contain 1–16 words")
    nibbles = [len(program) & 0xF, len(program) >> 4]
    for word in program:
        if not 0 <= word <= 0xFFFFFF:
            raise ValueError("Instructions must fit in 24 bits")
        nibbles.extend((word >> shift) & 0xF for shift in range(0, 24, 4))
    return nibbles + [0xA]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Print the upload nibbles for one UART byte.")
    parser.add_argument("byte", type=lambda value: int(value, 0), help="Byte, for example 0x55")
    args = parser.parse_args()
    try:
        nibbles = upload_nibbles(uart_tx(args.byte))
    except ValueError as error:
        parser.error(str(error))
    print(" ".join(f"{nibble:X}" for nibble in nibbles))
