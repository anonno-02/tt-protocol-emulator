"""Firmware for the TMP117 startup and scripted-temperature demonstration."""

import argparse
from decimal import Decimal, InvalidOperation
from pathlib import Path
import tomllib

from uart_program import (
    branch_eq, branch_pin, load_byte, open_drain, shift_in, shift_out,
    upload_nibbles, wait_edge,
)

SDA, SCL = 0, 1
POINTER, READY_READ, REPLY_HIGH, REPLY_LOW, RX_KIND, RECEIVED = range(6)
ACTIVE_STAGE = RECEIVED  # The receive scratch byte is free during a reply.


def read_scenario(path):
    with Path(path).open("rb") as file:
        profile = tomllib.load(file)
    return profile["first_reading_delay_ms"], [
        (step["at_ms"], step["celsius"]) for step in profile["temperature_steps"]
    ]


def temperature_word(celsius):
    try:
        raw = Decimal(str(celsius)) * 128
    except InvalidOperation as error:
        raise ValueError("A temperature must be a finite number") from error
    if not raw.is_finite() or not -32768 <= raw <= 32767 or raw != raw.to_integral_value():
        raise ValueError("Temperature must fit a signed 16-bit TMP117 value in steps of 1/128 °C")
    return int(raw) & 0xFFFF


def tmp117_startup(conversion_ms=125, temperature_steps=((0, 25),)):
    """Build a firmware image. Step times are relative to the first completed reading."""
    if type(conversion_ms) is not int or not 1 <= conversion_ms <= 838:
        raise ValueError("Conversion delay must be 1–838 ms at 20 MHz")
    delay_ticks = (conversion_ms * 20_000 + 255) // 256
    stages = []
    previous_ms = -1
    for at_ms, celsius in temperature_steps:
        if type(at_ms) is not int or at_ms <= previous_ms or (not stages and at_ms != 0):
            raise ValueError("Step times must be increasing whole milliseconds, starting at zero")
        ticks = delay_ticks + (at_ms * 20_000 + 255) // 256
        if ticks > 0xFFFFF:
            raise ValueError("Scenario exceeds the timer's 20-bit range")
        stages.append((ticks, temperature_word(celsius)))
        previous_ms = at_ms
    if not stages:
        raise ValueError("Provide at least one temperature step")
    words, labels, fixups = [], {}, []

    def label(name):
        labels[name] = len(words)

    def target(encode, name, *args):
        fixups.append((len(words), encode, name, args))
        words.append(None)

    def jump(name):
        target(lambda address: 0xA00000 | address, name)

    def call(name):
        target(lambda address: 0xA80000 | address, name)

    def save(register):
        words.append(0xC00008 | register)

    def restore(register):
        words.append(0xC00000 | register)

    def load_reply(value):
        words.append(0x880000 | ((REPLY_HIGH // 2) << 16) | value)

    def set_reply(value):
        load_reply(value)
        jump("send_reply")

    start = wait_edge(SDA, 0, other_level=1)
    fall, rise = wait_edge(SCL, 0), wait_edge(SCL, 1)
    release = open_drain(0, 1)
    receive = shift_in(SCL, 1, bits=8)
    ret = 0xA40000

    label("conversion_reset")
    words += [0xB00000 | delay_ticks, load_byte(0)]
    save(POINTER)
    save(READY_READ)
    label("listen")
    words.append(start)
    label("address")
    words.append(receive)
    target(branch_eq, "write_address", 0x90)
    target(branch_eq, "read_address", 0x91)
    jump("listen")

    label("write_address")
    words.append(load_byte(0))
    save(RX_KIND)
    call("ack_release")
    jump("write_next")

    # The first high phase after ACK can carry a data bit or a START/STOP.
    # Accept the first data bit only when that high phase ends without an SDA change.
    label("write_next")
    words.append(rise)
    target(branch_pin, "sda_high", SDA, 1)
    label("sda_low")
    target(lambda address: 0xD00180 | address, "listen")   # SCL high, SDA rises: STOP.
    target(branch_pin, "first_zero", SCL, 0)
    jump("sda_low")
    label("sda_high")
    target(lambda address: 0xD00100 | address, "address")  # SCL high, SDA falls: START.
    target(branch_pin, "first_one", SCL, 0)
    jump("sda_high")
    label("first_zero")
    words.append(load_byte(0))
    jump("receive_rest")
    label("first_one")
    words.append(load_byte(1))
    label("receive_rest")
    words.append(shift_in(SCL, 1, bits=7))
    save(RECEIVED)
    restore(RX_KIND)
    target(branch_eq, "write_pointer", 0)
    # Only configuration accepts a write. Writable configuration is limited to reset.
    restore(POINTER)
    target(branch_eq, "write_config", 0x01)
    jump("listen")
    label("write_pointer")
    restore(RECEIVED)
    for register in (0x00, 0x01, 0x0F):
        target(branch_eq, "pointer_ok", register)
    jump("listen")
    label("pointer_ok")
    save(POINTER)
    words.append(load_byte(1))
    save(RX_KIND)
    call("ack_release")
    jump("write_next")
    label("write_config")
    call("ack_release")
    words.append(receive)
    target(lambda address: 0xE00180 | address, "soft_reset")  # Soft_Reset is bit 1.
    call("ack_release")
    jump("listen")
    label("soft_reset")
    call("ack_release")
    jump("conversion_reset")

    label("read_address")
    restore(POINTER)
    target(branch_eq, "read_id", 0x0F)
    # Check later steps first so a read after a long idle returns the newest sample.
    for index in range(len(stages) - 1, 0, -1):
        words.append(0xF00000 | stages[index][0])
        target(lambda address: 0xB40000 | address, f"stage_{index + 1}")
    target(lambda address: 0xB80000 | address, "stage_1")
    load_reply(0x8000)
    words.append(load_byte(0))
    jump("reply_stage")
    for index, (_, temperature) in enumerate(stages, 1):
        label(f"stage_{index}")
        load_reply(temperature)
        words.append(load_byte(index))
        jump("reply_stage")

    label("read_id")
    set_reply(0x0117)
    label("reply_stage")
    save(ACTIVE_STAGE)
    restore(POINTER)
    target(branch_eq, "read_temperature", 0x00)
    restore(ACTIVE_STAGE)
    target(lambda address: 0xC80000 | (READY_READ << 7) | address, "config_clear")
    save(READY_READ)
    set_reply(0x2220)
    label("config_clear")
    set_reply(0x0220)
    label("read_temperature")
    restore(ACTIVE_STAGE)
    save(READY_READ)

    label("send_reply")
    words += [fall, open_drain(1, 1), rise]
    restore(REPLY_HIGH)
    call("send_byte")
    target(branch_pin, "send_second", SDA, 0)
    jump("read_done")
    label("send_second")
    restore(REPLY_LOW)
    call("send_byte")
    label("read_done")
    words.append(fall)
    jump("listen")
    label("ack_release")
    words += [fall, open_drain(1, 1), rise, fall, release, ret]
    label("send_byte")
    words += [shift_out(0), rise, fall, release, rise, ret]

    if len(words) > 128:
        raise ValueError(f"Scenario needs {len(words)} instruction slots (maximum 128)")
    for index, encode, name, args in fixups:
        words[index] = encode(*args, labels[name])
    return words


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Print a TMP117 upload frame.")
    parser.add_argument("--conversion-ms", type=int)
    parser.add_argument("--scenario", type=Path, help="Read temperatures and times from TOML")
    args = parser.parse_args()
    try:
        conversion_ms, steps = read_scenario(args.scenario) if args.scenario else (125, [(0, 25)])
        if args.conversion_ms is not None:
            conversion_ms = args.conversion_ms
        frame = upload_nibbles(tmp117_startup(conversion_ms, steps))
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.error(str(error))
    print(" ".join(f"{nibble:X}" for nibble in frame))
