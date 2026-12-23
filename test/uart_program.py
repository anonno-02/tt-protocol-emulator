"""Encode Vicarius pin instructions and loader frames."""

import argparse
import sys

from assembler import Assembler, MAX_PROGRAM_WORDS

HALT = 0
UART_BIT_CLOCKS = 174
UART_TX, UART_RX, UART_FRAMING_ERROR = 0, 1, 2
DATA_BUFFER_BYTES = 32
MAX_DATA_BYTES = 64
LEGACY_PROGRAM_WORDS = 128


def drive(level, clocks, pin=0):
    if pin not in range(8):
        raise ValueError("DRIVE requires pin 0–7")
    if level not in (0, 1) or not 1 <= clocks <= 0xFFFF:
        raise ValueError("DRIVE requires level 0 or 1 and 1–65535 clocks")
    return 0x100000 | (pin << 17) | (level << 16) | clocks


def open_drain(pull_low, clocks, pin=0):
    if pin not in range(8):
        raise ValueError("OPEN_DRAIN requires pin 0–7")
    if pull_low not in (0, 1) or not 1 <= clocks <= 0xFFFF:
        raise ValueError("OPEN_DRAIN requires pull_low 0 or 1 and 1–65535 clocks")
    return 0x200000 | (pin << 17) | (pull_low << 16) | clocks


def set_pins(mask, *, enables, levels):
    """Update the direction and level of each selected pin on the same clock."""
    if not all(0 <= value <= 0xFF for value in (mask, enables, levels)):
        raise ValueError("SET_PINS requires three 8-bit masks")
    if enables & ~mask or levels & ~enables:
        raise ValueError("SET_PINS needs enables inside the mask and levels inside enables")

    word = 0xD80000
    for pin in range(8):
        bit = 1 << pin
        if bit & mask:
            action = 1  # Release.
            if bit & enables:
                action = 2 | int(bool(bit & levels))
            word |= action << (2 * pin)
    return word


def branch_pin(pin, level, target):
    if pin not in range(8) or level not in (0, 1) or not 0 <= target < MAX_PROGRAM_WORDS:
        raise ValueError("BRANCH_PIN requires pin 0–7, level 0 or 1 and a target address 0–255")
    return 0x300000 | (pin << 17) | (level << 16) | target


def wait_edge(pin, level, other_level=None):
    if pin not in range(8) or level not in (0, 1) or other_level not in (None, 0, 1):
        raise ValueError("WAIT_EDGE requires pin 0–7 and level 0 or 1")
    if other_level is not None and pin not in (0, 1):
        raise ValueError("A qualified WAIT_EDGE requires pin 0 or 1")
    qualifier = 0 if other_level is None else 2 | other_level
    return 0x400000 | (pin << 17) | (level << 16) | qualifier


def _shift_instruction(opcode, clock_pin, edge_level, bits, data_pin, lsb_first):
    if clock_pin not in range(8) or edge_level not in (0, 1) or not 1 <= bits <= 8:
        raise ValueError("Shift requires clock pin 0–7, edge level 0 or 1 and a width of 1–8")
    if not isinstance(lsb_first, bool):
        raise ValueError("lsb_first must be True or False")
    if data_pin is None and clock_pin in (0, 1):
        data_pin = 1 - clock_pin
    if data_pin not in range(8) or data_pin == clock_pin:
        raise ValueError("Shift requires a data pin 0–7 distinct from the clock pin")

    word = opcode | (clock_pin << 17) | (edge_level << 16) | (bits - 1)
    legacy_pins = data_pin == 1 - clock_pin and (opcode == 0x500000 or clock_pin == 1)
    if legacy_pins and not lsb_first:
        return word
    return word | 0x4000 | (int(lsb_first) << 13) | (data_pin << 10)


def shift_in(clock_pin, edge_level, bits=1, *, data_pin=None, lsb_first=False):
    """Sample the data pin on each selected clock edge."""
    return _shift_instruction(0x500000, clock_pin, edge_level, bits, data_pin, lsb_first)


def sample_in(pin):
    if pin not in range(8):
        raise ValueError("SAMPLE_IN requires input pin 0–7")
    return 0x508000 | (pin << 17)


def branch_byte(mask, value, target):
    if not 0 <= mask <= 0xFF or not 0 <= value <= 0xFF or value & ~mask or not 0 <= target < 16:
        raise ValueError("BRANCH_BYTE requires a masked byte value and a target address 0–15")
    return 0x600000 | (mask << 12) | (value << 4) | target


def branch_eq(value, target):
    if not 0 <= value <= 0xFF or not 0 <= target < MAX_PROGRAM_WORDS:
        raise ValueError("BRANCH_EQ requires a byte and a target address 0–255")
    if target < 64:
        return 0x700000 | (value << 6) | target
    return 0x780000 | (value << 7) | (target & 0x7F) | ((target & 0x80) << 8)


def branch_bit(bit, level, target):
    if bit not in range(8) or level not in (0, 1) or not 0 <= target < MAX_PROGRAM_WORDS:
        raise ValueError("BRANCH_BIT requires bit 0–7, level 0 or 1 and a target address 0–255")
    return 0xE00000 | (bit << 8) | (level << 7) | (target & 0x7F) | ((target & 0x80) << 4)


def wait_clocks(clocks):
    if not isinstance(clocks, int) or not 1 <= clocks <= 0xFFFF:
        raise ValueError("WAIT_CLOCKS requires 1–65535 clocks")
    return 0xB10000 | clocks


def load_byte(value):
    if not 0 <= value <= 0xFF:
        raise ValueError("LOAD_BYTE requires one byte")
    return 0x800000 | value


def data_seek(address):
    if not isinstance(address, int) or not 0 <= address < MAX_DATA_BYTES:
        raise ValueError("DATA_SEEK requires a buffer address 0–63")
    return 0x8C0000 | address


def data_read():
    return 0x8D0000


def data_write():
    return 0x8D0001


def _data_indexed(register, base, advance, write):
    if type(register) is not int or not 0 <= register < 8:
        raise ValueError("Indexed data access requires scratch register 0–7")
    if type(base) is not int or not 0 <= base < MAX_DATA_BYTES:
        raise ValueError("Indexed data access requires a base address 0–63")
    if type(advance) is not bool:
        raise ValueError("Index advance flag must be a boolean")
    return 0x8D0010 | (base << 6) | (advance << 5) | (write << 3) | register


def data_read_indexed(register, base=0, *, advance=False):
    """Read buffer[base + scratch[register]] in an extended upload."""
    return _data_indexed(register, base, advance, 0)


def data_write_indexed(register, base=0, *, advance=False):
    """Write buffer[base + scratch[register]] in an extended upload."""
    return _data_indexed(register, base, advance, 1)


def branch_data_end(target):
    if not isinstance(target, int) or not 0 <= target < MAX_PROGRAM_WORDS:
        raise ValueError("BRANCH_DATA_END requires a target address 0–255")
    return 0x8E0000 | target


def jump(target):
    if not isinstance(target, int) or not 0 <= target < MAX_PROGRAM_WORDS:
        raise ValueError("JUMP requires a target address 0–255")
    return 0xA00000 | target


def call(target):
    return 0x080000 | jump(target)


def shift_out(edge_level, bits=8, *, clock_pin=1, data_pin=None, lsb_first=False):
    """Drive zero or release the data pin on each selected clock edge."""
    return _shift_instruction(0x900000, clock_pin, edge_level, bits, data_pin, lsb_first)


def uart_tx(byte):
    if not 0 <= byte <= 0xFF:
        raise ValueError("UART transmit requires one byte")
    data_bits = [(byte >> bit) & 1 for bit in range(8)]
    levels = [1, 0, *data_bits, 1]  # Idle, start, eight data bits, stop.
    program = Assembler(pins={"TX": UART_TX})
    tx = program.pin("TX")
    program.emit(*(drive(level, UART_BIT_CLOCKS, pin=tx) for level in levels), HALT)
    return program.assemble()


def uart_echo():
    """Receive 115200 baud 8N1 and echo each accepted byte."""
    program = Assembler(pins={"TX": UART_TX, "RX": UART_RX, "FRAMING_ERROR": UART_FRAMING_ERROR})
    tx, rx, error = program.pin("TX"), program.pin("RX"), program.pin("FRAMING_ERROR")
    bit_clocks = UART_BIT_CLOCKS
    half_bit = bit_clocks // 2
    program.emit(drive(1, 1, tx), drive(0, 1, error))

    program.label("wait_idle")
    program.target(branch_pin, "wait_idle", rx, 0)
    program.emit(wait_edge(rx, 0), wait_clocks(half_bit))
    program.target(branch_pin, "wait_idle", rx, 1)  # Reject a short start pulse.

    program.emit(wait_clocks(bit_clocks - 1))
    for _ in range(8):
        program.emit(sample_in(rx), wait_clocks(bit_clocks - 1))
    program.target(branch_pin, "framing_error", rx, 0)
    program.emit(drive(0, 1, error), wait_clocks(half_bit), drive(0, bit_clocks - 1, tx))

    # SAMPLE_IN shifts left. Bit 7 now contains the first (least significant) wire bit.
    for bit in range(7, -1, -1):
        program.label(f"tx_bit_{bit}")
        program.target(branch_bit, f"tx_high_{bit}", bit, 1)
        program.emit(drive(0, bit_clocks - 2, tx))
        program.target(jump, f"tx_bit_{bit - 1}" if bit else "stop")
        program.label(f"tx_high_{bit}")
        program.emit(drive(1, bit_clocks - 1, tx))

    program.label("stop")
    program.emit(wait_clocks(1), drive(1, bit_clocks, tx))
    program.target(jump, "wait_idle")

    program.label("framing_error")
    program.emit(drive(1, 1, error))
    program.target(jump, "wait_idle")
    return program.assemble()


def upload_nibbles(program, *, data=(), extended=False, marked=False):
    if not 1 <= len(program) <= MAX_PROGRAM_WORDS:
        raise ValueError(f"Program uses {len(program)} instruction slots (requires 1–{MAX_PROGRAM_WORDS})")
    data = tuple(data)
    if len(data) > MAX_DATA_BYTES or any(
        not isinstance(byte, int) or not 0 <= byte <= 0xFF for byte in data
    ):
        raise ValueError("Data must contain up to 64 byte values")
    extended = extended or marked or len(program) > LEGACY_PROGRAM_WORDS or len(data) > DATA_BUFFER_BYTES
    length = len(program) - int(extended)
    nibbles = [length & 0xF, length >> 4]
    if extended:
        nibbles = [0, 0, 2 if marked else 1, *nibbles, len(data) & 0xF, len(data) >> 4]
    width = 32 if marked else 24
    for word in program:
        if type(word) is not int or not 0 <= word < (1 << width):
            raise ValueError(f"Instructions must fit in {width} bits")
        nibbles.extend((word >> shift) & 0xF for shift in range(0, width, 4))
    if data:
        if not extended:
            nibbles.extend((0xB, len(data) & 0xF, len(data) >> 4))
        for byte in data:
            nibbles.extend((byte & 0xF, byte >> 4))
    return nibbles + [0xA]


def print_upload(program, *, data=(), extended=False, marked=False):
    """Write a loader frame on stdout and its instruction usage on stderr."""
    frame = upload_nibbles(program, data=data, extended=extended, marked=marked)
    used = len(program)
    capacity = MAX_PROGRAM_WORDS if frame[:2] == [0, 0] else LEGACY_PROGRAM_WORDS
    free = capacity - used
    print(f"Instructions: {used}/{capacity} slots used ({free} free)", file=sys.stderr)
    print(" ".join(f"{nibble:X}" for nibble in frame))


def dual_upload_nibbles(program_a, program_b, *, mode, data_a=(), data_b=(),
                        pins_a=(), pins_b=()):
    """Encode version 3 with local pin declarations and private marked images."""
    if type(mode) is not int or mode not in (1, 2):
        raise ValueError("Dual mode must be 1 (6+2) or 2 (4+4)")
    for pins, limit in ((pins_a, 6 if mode == 1 else 4), (pins_b, 2 if mode == 1 else 4)):
        if any(type(pin) is not int or not 0 <= pin < limit for pin in pins):
            raise ValueError("Declared local pin outside selected allocation")
    a = upload_nibbles(program_a, data=data_a, marked=True)
    b = upload_nibbles(program_b, data=data_b, marked=True)
    return [0, 0, 3, mode, *a[3:], *b[3:]]


def _timing_config(rules, feedback):
    """Pack two timing rules and both feedback selectors."""
    if len(rules) != 2 or len(feedback) != 2:
        raise ValueError("Specify two timing rules and two lane feedback selectors")
    config = []
    for rule in rules:
        if rule is None:
            fields = (0, 0, 0, 0)
        else:
            start, stop, minimum, maximum = rule
            if (any(type(value) is not int for value in rule) or
                    not 0 < start <= 0xFFFF or not 0 < stop <= 0xFFFF or
                    not 0 <= minimum <= maximum <= 0xFFFFFF):
                raise ValueError("Invalid timing rule")
            fields = rule
        for value, width in zip(fields, (16, 16, 24, 24)):
            config.extend((value >> shift) & 15 for shift in range(0, width, 4))
    if any(type(s) is not int or s not in (0, 1, 2) or
           (s and rules[s - 1] is None) for s in feedback):
        raise ValueError("Feedback selector must be 0 or an enabled rule (1, 2)")
    return [feedback[0] | feedback[1] << 2, *config]


def timed_dual_upload_nibbles(program_a, program_b, *, rules, feedback=(0, 0), **options):
    """Version 4: two (start, stop, minimum, maximum) rules, or None to disable."""
    config = _timing_config(rules, feedback)
    frame = dual_upload_nibbles(program_a, program_b, **options)
    return [0, 0, 4, frame[3], *config, *frame[4:]]


def event_upload_nibbles(program_a, program_b=None, *, mode=0, enable=True,
                         rules=(None, None), feedback=(0, 0), data_a=(), data_b=(),
                         pins_a=(), pins_b=()):
    """Version 5: event capture on the shared timeline, with one or two engines."""
    config = _timing_config(rules, feedback)
    if type(enable) is not bool:
        raise ValueError("Event enable must be Boolean")
    if type(mode) is not int or mode not in (0, 1, 2):
        raise ValueError("Engine mode must be 0, 1 or 2")
    if mode == 0:
        if program_b is not None or data_b or pins_b or any(feedback):
            raise ValueError("Single-engine mode has no lane B or virtual feedback")
        if any(type(pin) is not int or not 0 <= pin < 8 for pin in pins_a):
            raise ValueError("Declared local pin outside selected allocation")
        images = upload_nibbles(program_a, data=data_a, marked=True)[3:]
    else:
        if program_b is None:
            raise ValueError("Split mode requires two program images")
        images = dual_upload_nibbles(program_a, program_b, mode=mode,
                                     data_a=data_a, data_b=data_b,
                                     pins_a=pins_a, pins_b=pins_b)[4:]
    return [0, 0, 5, int(enable), mode, *config, *images]


def waveform_upload_nibbles(program_a, program_b=None, *, divider=60, pre=128,
                            event_mask=0, rule=0, rise=0, fall=0, manual=False,
                            enable=True, **options):
    """Version 6: independent waveform ring and configurable triggers."""
    fields = ((divider, 1, 1024), (pre, 0, 255), (event_mask, 0, 65535),
              (rise, 0, 255), (fall, 0, 255))
    if any(type(v) is not int or not low <= v <= high for v, low, high in fields):
        raise ValueError("Invalid waveform divider, history length or mask")
    if type(rule) is not int or rule not in (0, 1, 2, 3, 5, 6, 7):
        raise ValueError("Invalid waveform rule selector")
    if type(manual) is not bool:
        raise ValueError("Manual trigger enable must be Boolean")
    frame = event_upload_nibbles(program_a, program_b, enable=enable, **options)
    config = []
    for value, nibbles in ((divider-1, 3), (pre, 2), (event_mask, 4),
                           (rule, 1), (rise, 2), (fall, 2), (int(manual), 1)):
        config.extend((value >> shift) & 15 for shift in range(0, 4*nibbles, 4))
    return [0, 0, 6, frame[3], *config, *frame[4:]]


def dual_trace_upload_nibbles(program_a, program_b=None, *, event_enable=True,
                              waveform_enable=True, **options):
    """Version 7: two independent trace banks on the same source timeline."""
    if type(event_enable) is not bool or type(waveform_enable) is not bool:
        raise ValueError("Recorder enables must be Boolean")
    frame = waveform_upload_nibbles(program_a, program_b, enable=waveform_enable, **options)
    return [0, 0, 7, int(event_enable) | int(waveform_enable) << 1, *frame[4:]]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Print a UART transmit or receive-and-echo frame.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("byte", nargs="?", type=lambda value: int(value, 0), help="Byte, for example 0x55")
    mode.add_argument("--echo", action="store_true", help="Receive and echo bytes at 115200 baud, 8N1")
    args = parser.parse_args()
    try:
        print_upload(uart_echo() if args.echo else uart_tx(args.byte))
    except ValueError as error:
        parser.error(str(error))
