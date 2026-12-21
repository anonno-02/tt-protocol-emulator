"""DS18B20 standard-speed 1-Wire uploads for a 60 MHz core."""

import argparse

from assembler import Assembler
from uart_program import (
    branch_bit, branch_eq, branch_pin, call, data_read, data_read_indexed, data_seek,
    data_write, data_write_indexed, drive, jump,
    load_byte, open_drain, print_upload, sample_in, set_pins, wait_clocks, wait_edge,
)

DQ, SELECTED = 0, 1
CLOCKS_PER_US = 60
RESET_TICKS = 112  # 256-clock timer ticks, about 477.87 us.
DEFAULT_SERIAL = bytes.fromhex("0123456789ab")
READ_ROM, MATCH_ROM, SKIP_ROM, SEARCH_ROM, ALARM_SEARCH = 0x33, 0x55, 0xCC, 0xF0, 0xEC
CONVERT_T, READ_SCRATCHPAD, WRITE_SCRATCHPAD = 0x44, 0xBE, 0x4E
COPY_SCRATCHPAD, RECALL_E2, READ_POWER_SUPPLY = 0x48, 0xB8, 0xB4
MODE, ROM_INDEX, BIT_INDEX, RX_SHIFT, ROM_SHIFT = range(5)
CONVERSION, SLOT_INNER, SLOT_OUTER = range(5, 8)
CRC_ZERO, CRC_ONE = 5, 6
CRC_FEEDBACK = (1 << CRC_ZERO) | (1 << CRC_ONE)
SCRATCHPAD, EEPROM, TEMPERATURE_TABLE, BIT_COUNT_TABLE = 8, 17, 20, 28
DEFAULT_CONVERSION_US = 750_000
RETURN = 0xA40000
RESET = 2


def crc8(data):
    """Dallas/Maxim reflected CRC-8 (polynomial x^8+x^5+x^4+1)."""
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8C if crc & 1 else 0)
    return crc


def rom_code(serial=DEFAULT_SERIAL):
    serial = bytes(serial)
    if len(serial) != 6:
        raise ValueError("DS18B20 serial number must contain six bytes")
    body = b"\x28" + serial
    return body + bytes([crc8(body)])


def reverse_byte(value):
    return int(f"{value:08b}"[::-1], 2)


def _load(register):
    return 0xC00000 | register


def _save(register):
    return 0xC00008 | register


def _branch_scratch(register, target):
    return 0xC80000 | (register << 7) | (target & 127) | ((target & 128) << 3)


def _ds18b20(serial, *, alarm=False, temperature_raw=None, conversion_us=DEFAULT_CONVERSION_US):
    """Build the discovery-only or combined DS18B20 image.

    Bytes are stored in wire-bit order to use the existing left-shift
    sample instruction. Alarm Search eligibility is an upload setting.
    """
    if type(alarm) is not bool:
        raise ValueError("Alarm eligibility must be a boolean")
    rom = rom_code(serial)
    data = bytes(reverse_byte(byte) for byte in rom)
    sensor = temperature_raw is not None
    if sensor:
        if type(temperature_raw) is not int or not -55 * 16 <= temperature_raw <= 125 * 16:
            raise ValueError("Temperature must be in DS18B20 range, in sixteenths of a degree")
        if type(conversion_us) is not int or not 1000 <= conversion_us <= DEFAULT_CONVERSION_US:
            raise ValueError("12-bit conversion time must be 1000–750000 microseconds")
        initial = bytes.fromhex("50054b467fff0c1000")
        # Store one signed wire-format temperature for each resolution.
        targets = b"".join(((temperature_raw & 0xFFFF) & ~((1 << (3 - code)) - 1)).to_bytes(2, "little")
                           for code in range(4))
        data += bytes(reverse_byte(byte) for byte in initial + initial[2:5] + targets)
        # The final-bit marker avoids reloading the index after each increment.
        data += bytes([0] * 7 + [1])
    program = Assembler()
    emit, label, target = program.emit, program.label, program.target

    def slot(name):
        target(call, name)
        target(branch_eq, "reset", RESET)

    def initialize(register, value=0):
        emit(load_byte(value), _save(register))

    def pair(register, first, second):
        emit(0x880000 | ((register // 2) << 16) | (first << 8) | second)

    def next_bit(destination):
        if sensor:
            emit(data_read_indexed(BIT_INDEX, base=BIT_COUNT_TABLE, advance=True))
            target(branch_eq, destination, 1)
        else:
            emit(data_read_indexed(BIT_INDEX, advance=True), _load(BIT_INDEX))
            target(branch_eq, destination, 8)

    emit(set_pins((1 << DQ) | (1 << SELECTED), enables=1 << SELECTED, levels=0))
    label("wait_reset")
    slot("receive")
    target(jump, "wait_reset")

    label("reset")
    emit(set_pins((1 << DQ) | (1 << SELECTED), enables=1 << SELECTED, levels=0))
    target(branch_pin, "presence", DQ, 1)
    emit(wait_edge(DQ, 1))
    label("presence")
    emit(open_drain(0, 30 * CLOCKS_PER_US, DQ),
         open_drain(1, 120 * CLOCKS_PER_US, DQ),
         open_drain(0, 4, DQ))
    # Other devices can extend the presence pulse on a multidrop bus.
    target(branch_pin, "command", DQ, 1)
    emit(wait_edge(DQ, 1))
    label("command")
    if sensor:
        target(call, "update_conversion")
        target(jump, "scratch_crc")
        label("rom_command")
    pair(MODE, 0, 0)
    label("read_byte")
    pair(BIT_INDEX, 0, 0)
    label("receive_byte_bit")
    slot("receive")
    next_bit("received_byte")
    target(jump, "receive_byte_bit")
    label("received_byte")
    emit(_load(MODE))
    target(branch_eq, "match_byte", 1)
    if sensor:
        target(branch_eq, "function_command", 4)
        target(branch_eq, "write_data", 5)
    emit(_load(RX_SHIFT))
    commands = [(READ_ROM, "read_rom"), (MATCH_ROM, "match_rom"), (SKIP_ROM, "selected")]
    commands.extend([(SEARCH_ROM, "search_rom"),
                     (ALARM_SEARCH, "search_rom" if alarm else "wait_reset")])
    for command, destination in commands:
        target(branch_eq, destination, reverse_byte(command))
    target(jump, "wait_reset")

    label("match_rom")
    pair(MODE, 1, 0)
    target(jump, "read_byte")
    label("match_byte")
    emit(data_read_indexed(ROM_INDEX, advance=True))
    target(_branch_scratch, "matched_byte", RX_SHIFT)
    target(jump, "wait_reset")
    label("matched_byte")
    emit(_load(ROM_INDEX))
    target(branch_eq, "selected", 8)
    target(jump, "read_byte")

    label("read_rom")
    pair(MODE, 2, 0)
    target(jump, "send_byte")
    label("search_rom")
    pair(MODE, 3, 0)
    label("send_byte")
    emit(data_read_indexed(ROM_INDEX, advance=True), _save(ROM_SHIFT))
    pair(BIT_INDEX, 0, 0)
    label("send_bit")
    emit(_load(ROM_SHIFT))
    target(branch_bit, "send_one_bit", 7, 1)
    slot("send_zero")
    emit(_load(MODE))
    target(branch_eq, "search_zero", 3)
    target(jump, "advance_bit")
    label("send_one_bit")
    slot("send_one")
    emit(_load(MODE))
    target(branch_eq, "search_one", 3)
    target(jump, "advance_bit")
    label("search_zero")
    slot("send_one")  # Complement of a zero ROM bit.
    slot("receive")   # Master chooses the branch.
    emit(_load(RX_SHIFT))
    target(branch_bit, "wait_reset", 0, 1)
    target(jump, "advance_bit")
    label("search_one")
    slot("send_zero")
    slot("receive")
    emit(_load(RX_SHIFT))
    target(branch_bit, "wait_reset", 0, 0)
    label("advance_bit")
    # The appended bit is irrelevant until the next ROM byte is loaded.
    emit(_load(ROM_SHIFT), sample_in(DQ), _save(ROM_SHIFT))
    next_bit("sent_byte")
    target(jump, "send_bit")
    label("sent_byte")
    emit(_load(ROM_INDEX))
    target(branch_eq, "sent_rom", 8)
    if sensor:
        target(branch_eq, "wait_reset", SCRATCHPAD + 9)
    target(jump, "send_byte")
    label("sent_rom")
    emit(_load(MODE))
    target(branch_eq, "wait_reset", 3)  # Search requires another reset.
    label("selected")
    emit(drive(1, 1, SELECTED))
    if sensor:
        pair(MODE, 4, 0)
        target(jump, "read_byte")
        label("function_command")
        emit(_load(RX_SHIFT))
        for code, destination in (
            (CONVERT_T, "convert"), (READ_SCRATCHPAD, "read_scratchpad"),
            (WRITE_SCRATCHPAD, "write_scratchpad"), (COPY_SCRATCHPAD, "copy"),
            (RECALL_E2, "recall"), (READ_POWER_SUPPLY, "wait_reset"),
        ):
            target(branch_eq, destination, reverse_byte(code))
        target(jump, "wait_reset")
        label("read_scratchpad")
        pair(MODE, 4, SCRATCHPAD)
        target(jump, "send_byte")
        label("write_scratchpad")
        pair(MODE, 5, SCRATCHPAD + 2)
        target(jump, "read_byte")
        label("write_data")
        emit(_load(ROM_INDEX))
        target(branch_eq, "write_config", SCRATCHPAD + 4)
        emit(_load(RX_SHIFT), data_write_indexed(ROM_INDEX, advance=True))
        target(jump, "read_byte")
        label("write_config")
        emit(_load(RX_SHIFT))
        target(branch_bit, "config_high", 1, 1)
        target(branch_bit, "config_10", 2, 1)
        emit(load_byte(0xF8))
        target(jump, "store_config")
        label("config_10")
        emit(load_byte(0xFC))
        target(jump, "store_config")
        label("config_high")
        target(branch_bit, "config_12", 2, 1)
        emit(load_byte(0xFA))
        target(jump, "store_config")
        label("config_12")
        emit(load_byte(0xFE))
        label("store_config")
        emit(data_write_indexed(ROM_INDEX))
        target(jump, "wait_reset")

        label("copy")
        pair(MODE, 4, SCRATCHPAD + 2)
        emit(data_seek(EEPROM))
        target(jump, "copy_byte")
        label("recall")
        pair(MODE, 4, EEPROM)
        emit(data_seek(SCRATCHPAD + 2))
        label("copy_byte")
        emit(data_read_indexed(ROM_INDEX, advance=True),
             data_write(), _load(ROM_INDEX))
        target(branch_eq, "wait_reset", SCRATCHPAD + 5)
        target(branch_eq, "wait_reset", EEPROM + 3)
        target(jump, "copy_byte")

        label("convert")
        emit(data_read_indexed(ROM_INDEX, base=SCRATCHPAD + 4))
        for code, config in enumerate((0xF8, 0xFC, 0xFA)):
            target(branch_eq, f"conversion_{code}", config)
        emit(load_byte(TEMPERATURE_TABLE + 6))
        target(jump, "start_conversion")
        for code in range(3):
            label(f"conversion_{code}")
            emit(load_byte(TEMPERATURE_TABLE + 2 * code))
            if code != 2:
                target(jump, "start_conversion")
        label("start_conversion")
        emit(_save(CONVERSION), 0xB00000)
        label("conversion_poll")
        target(call, "update_conversion")
        target(branch_eq, "wait_reset", 1)
        target(branch_pin, "conversion_poll", DQ, 1)
        slot("send_zero")
        target(jump, "conversion_poll")

        label("update_conversion")
        emit(_load(CONVERSION))
        target(branch_eq, "update_done", 0)
        for code in range(3):
            target(branch_eq, f"check_conversion_{code}", TEMPERATURE_TABLE + 2 * code)
        for code in (3, 0, 1, 2):
            label(f"check_conversion_{code}")
            divisor = 1 << (3 - code)
            ticks = (conversion_us * CLOCKS_PER_US + 256 * divisor - 1) // (256 * divisor)
            emit(0xF00000 | ticks)
            target(lambda address: 0xB40000 | address, "commit_temperature")
            target(jump, "update_busy")
        label("update_busy")
        emit(load_byte(0), RETURN)
        label("commit_temperature")
        emit(data_seek(SCRATCHPAD), data_read_indexed(CONVERSION, advance=True), data_write(),
             data_read_indexed(CONVERSION), data_write(), load_byte(0), _save(CONVERSION))
        label("update_done")
        emit(load_byte(1), RETURN)

        # The master leaves at least 480 us after reset release. Recompute
        # during the gap after presence, before accepting a ROM command.
        # The wire-order byte is MSB-first internally, so the polynomial is
        # 0x31. Rotate the eight CRC bits through the constant feedback pins
        # and invert only the three polynomial taps when feedback is set.
        label("scratch_crc")
        emit(set_pins(CRC_FEEDBACK, enables=CRC_FEEDBACK, levels=1 << CRC_ONE))
        pair(MODE, 0, SCRATCHPAD)
        pair(SLOT_INNER, 0, 0)
        label("crc_byte")
        emit(data_read_indexed(ROM_INDEX, advance=True), _save(ROM_SHIFT))
        pair(BIT_INDEX, 0, 0)
        label("crc_bit")
        emit(_load(ROM_SHIFT))
        target(branch_bit, "crc_input_one", 7, 1)
        emit(_load(SLOT_OUTER))
        target(branch_bit, "crc_feedback", 7, 1)
        target(jump, "crc_shift")
        label("crc_input_one")
        emit(_load(SLOT_OUTER))
        target(branch_bit, "crc_feedback", 7, 0)
        label("crc_shift")
        emit(sample_in(CRC_ZERO))
        target(jump, "crc_save")
        label("crc_feedback")
        emit(sample_in(CRC_ZERO))
        for bit in range(7, -1, -1):
            target(call, "crc_invert_rotate" if 0x31 & (1 << bit) else "crc_rotate")
        label("crc_save")
        emit(_save(SLOT_OUTER), _load(ROM_SHIFT), sample_in(CRC_ZERO), _save(ROM_SHIFT))
        next_bit("crc_byte_done")
        target(jump, "crc_bit")
        label("crc_byte_done")
        emit(_load(ROM_INDEX))
        target(branch_eq, "crc_done", SCRATCHPAD + 8)
        target(jump, "crc_byte")
        label("crc_done")
        emit(_load(SLOT_OUTER), data_write_indexed(ROM_INDEX),
             set_pins(CRC_FEEDBACK, enables=0, levels=0))
        target(jump, "rom_command")
        for name, zero, one in (("crc_rotate", CRC_ZERO, CRC_ONE),
                                ("crc_invert_rotate", CRC_ONE, CRC_ZERO)):
            label(name)
            target(branch_bit, name + "_one", 7, 1)
            emit(sample_in(zero), RETURN)
            label(name + "_one")
            emit(sample_in(one), RETURN)
    else:
        target(jump, "wait_reset")

    # These leaf subroutines always return, including when a reset interrupts
    # a command or a transmitted bit, so the single return address is free.
    for name in ("receive", "send_zero", "send_one"):
        label(name)
        if name == "receive":
            emit(_load(RX_SHIFT))
        target(branch_pin, name + "_start", DQ, 0)
        emit(wait_edge(DQ, 0))
        label(name + "_start")
        if not sensor:
            emit(0xB00000 | RESET_TICKS)
        if name == "receive":
            emit(wait_clocks(30 * CLOCKS_PER_US - 1), sample_in(DQ), _save(RX_SHIFT))
        elif name == "send_zero":
            emit(open_drain(1, 45 * CLOCKS_PER_US, DQ), open_drain(0, 4, DQ))
        if name != "send_one":
            target(jump, "slot_end")
    label("slot_end")
    if sensor:
        # The separate software counter preserves the conversion timer.
        pair(SLOT_INNER, 0, 0)
    label("qualify_low")
    target(branch_pin, "slot_complete", DQ, 1)
    if sensor:
        emit(data_read_indexed(SLOT_INNER, advance=True), _load(SLOT_INNER))
        target(branch_eq, "slot_outer", 64)
        emit(wait_clocks(3))
        target(jump, "qualify_low")
        label("slot_outer")
        emit(data_read_indexed(SLOT_OUTER, advance=True), _load(SLOT_OUTER))
        target(branch_eq, "slot_reset", 48)
        initialize(SLOT_INNER)
        target(jump, "qualify_low")
    else:
        target(lambda address: 0xB80000 | address, "slot_reset")
        target(jump, "slot_end")
    label("slot_complete")
    emit(load_byte(0), RETURN)
    label("slot_reset")
    emit(load_byte(RESET), RETURN)
    return program.assemble(), data


def ds18b20_rom(serial=DEFAULT_SERIAL, *, alarm=False):
    """Return the ROM-only compatibility upload."""
    return _ds18b20(serial, alarm=alarm)


def ds18b20_sensor(serial=DEFAULT_SERIAL, *, temperature_raw=400,
                  conversion_us=DEFAULT_CONVERSION_US, alarm=False):
    """Return the combined ROM discovery, scratchpad and conversion upload."""
    return _ds18b20(serial, alarm=alarm, temperature_raw=temperature_raw,
                    conversion_us=conversion_us)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", default=DEFAULT_SERIAL.hex(), help="Six serial bytes in hexadecimal, wire order")
    parser.add_argument("--sensor", action="store_true", help="Combined ROM discovery, scratchpad and conversion upload")
    parser.add_argument("--temperature-raw", type=int, default=400, help="Target temperature in sixteenths of a degree Celsius")
    parser.add_argument("--conversion-us", type=int, default=DEFAULT_CONVERSION_US, help="12-bit conversion duration in microseconds")
    parser.add_argument("--alarm", action="store_true", help="Participate in Alarm Search")
    args = parser.parse_args()
    try:
        if args.sensor:
            words, data = ds18b20_sensor(bytes.fromhex(args.serial), temperature_raw=args.temperature_raw,
                                        conversion_us=args.conversion_us, alarm=args.alarm)
        else:
            words, data = ds18b20_rom(bytes.fromhex(args.serial), alarm=args.alarm)
        print_upload(words, data=data, extended=True)
    except ValueError as error:
        parser.error(str(error))
