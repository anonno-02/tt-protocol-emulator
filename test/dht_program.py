"""Build a DHT11 or DHT22 single-wire sensor upload for a 60 MHz core."""

import argparse

from assembler import Assembler
from uart_program import (
    branch_bit, branch_eq, branch_pin, call, data_read_indexed, jump,
    load_byte, open_drain, print_upload, set_pins, wait_edge,
)

DATA = 0
CLOCKS_PER_US = 60
START_US = {"dht11": 18_000, "dht22": 800}
INDEX, BYTE, SUM_LOW, SUM_HIGH = range(4)
ADD_TABLE, WRAP_TABLE = 4, 28
RETURN = 0xA40000


def reading_bytes(model, humidity_tenths, temperature_tenths):
    """Encode a reading as four data bytes in wire order."""
    if model not in START_US:
        raise ValueError("Model must be dht11 or dht22")
    if type(humidity_tenths) is not int or not 0 <= humidity_tenths <= 1000:
        raise ValueError("Humidity must be 0–1000 tenths of a percent")
    minimum, maximum = (0, 500) if model == "dht11" else (-400, 800)
    if type(temperature_tenths) is not int or not minimum <= temperature_tenths <= maximum:
        raise ValueError(f"{model} temperature must be {minimum}–{maximum} tenths of a degree")
    if model == "dht11":
        return bytes((*divmod(humidity_tenths, 10), *divmod(temperature_tenths, 10)))
    temperature = abs(temperature_tenths) | (0x8000 if temperature_tenths < 0 else 0)
    return humidity_tenths.to_bytes(2, "big") + temperature.to_bytes(2, "big")


def _load(register):
    return 0xC00000 | register


def _save(register):
    return 0xC00008 | register


def dht_response(payload, *, model="dht22", reactive=False):
    """Respond with four configurable bytes and their on-chip modulo-256 sum.

    The same firmware layout works for either sensor model. Only the start
    qualification threshold changes. All signalling uses one open-drain pin.
    """
    if model not in START_US:
        raise ValueError("Model must be dht11 or dht22")
    payload = bytes(payload)
    if len(payload) != 4:
        raise ValueError("DHT data must contain exactly four bytes")

    # An indexed read performs addition by a fixed offset. The first table
    # preserves carry bit 4; the second wraps the result modulo 16. Keeping
    # the checksum in two nibbles avoids needing an ALU or extra feedback pins.
    data = payload + bytes(range(24)) + bytes(i & 15 for i in range(24))
    program = Assembler()
    emit, label, target = program.emit, program.label, program.target

    def pulse(pull_low, microseconds):
        return open_drain(pull_low, microseconds * CLOCKS_PER_US, DATA)

    def timer_branch(address):
        return 0xB80000 | address

    def initialize(register):
        emit(load_byte(0), _save(register))

    emit(set_pins(1 << DATA, enables=0, levels=0))
    initialize(INDEX)
    initialize(SUM_LOW)
    initialize(SUM_HIGH)
    label("checksum_byte")
    emit(data_read_indexed(INDEX, advance=True), _save(BYTE))
    for bit in range(4):
        done = f"low_{bit}_done"
        emit(_load(BYTE))
        target(branch_bit, done, bit, 0)
        emit(data_read_indexed(SUM_LOW, base=ADD_TABLE + (1 << bit)), _save(SUM_LOW))
        target(branch_bit, done, 4, 0)
        emit(data_read_indexed(SUM_LOW, base=WRAP_TABLE), _save(SUM_LOW),
             data_read_indexed(SUM_HIGH, base=WRAP_TABLE + 1), _save(SUM_HIGH))
        label(done)
    for bit in range(4, 8):
        done = f"high_{bit}_done"
        emit(_load(BYTE))
        target(branch_bit, done, bit, 0)
        emit(data_read_indexed(SUM_HIGH, base=WRAP_TABLE + (1 << (bit - 4))), _save(SUM_HIGH))
        label(done)
    emit(_load(INDEX))
    target(branch_eq, "arm", 4)
    target(jump, "checksum_byte")

    # The timer increments in units of 256 core clocks. Round down so a
    # nominal minimum-width host pulse is accepted despite timer granularity.
    start_ticks = START_US[model] * CLOCKS_PER_US // 256
    label("arm")
    target(branch_pin, "wait_start", DATA, 1)
    emit(wait_edge(DATA, 1))
    label("wait_start")
    target(branch_pin, "start_low", DATA, 0)
    emit(wait_edge(DATA, 0))
    label("start_low")
    emit(0xB00000 | start_ticks)
    label("qualify")
    target(branch_pin, "wait_start", DATA, 1)
    target(timer_branch, "qualified")
    target(jump, "qualify")
    label("qualified")
    target(branch_pin, "respond", DATA, 1)
    emit(wait_edge(DATA, 1))
    label("respond")
    # Wait about 30 us while checking that the host keeps the line released.
    # A second low pulse during turnaround aborts the response and rearms
    # only after the bus returns high.
    emit(0xB00000 | (30 * CLOCKS_PER_US // 256))
    label("turnaround")
    target(branch_pin, "arm", DATA, 0)
    target(timer_branch, "preamble")
    target(jump, "turnaround")
    label("preamble")
    if reactive:
        # Virtual input bits 7:6 reflect the selected rule. Only 01 passes.
        target(branch_pin, "rejected", 7, 1)
        target(branch_pin, "rejected", 6, 0)
    label("preamble_drive")
    emit(pulse(1, 80), pulse(0, 80))
    initialize(INDEX)

    def send_bits(prefix, width):
        for bit in range(width - 1, -1, -1):
            one = f"{prefix}_{bit}_one"
            done = f"{prefix}_{bit}_done"
            target(branch_bit, one, bit, 1)
            target(call, "send_zero")
            target(jump, done)
            label(one)
            target(call, "send_one")
            label(done)

    label("send_byte")
    emit(data_read_indexed(INDEX, advance=True))
    send_bits("data", 8)
    emit(_load(INDEX))
    target(branch_eq, "send_checksum", 4)
    target(jump, "send_byte")
    label("send_checksum")
    emit(_load(SUM_HIGH))
    send_bits("checksum_high", 4)
    emit(_load(SUM_LOW))
    send_bits("checksum_low", 4)
    emit(pulse(1, 50), pulse(0, 4))
    if reactive:
        label("rejected")
        emit(0)  # One qualified transaction per reactive upload.
    else:
        target(jump, "arm")

    label("send_zero")
    emit(pulse(1, 50), pulse(0, 26), RETURN)
    label("send_one")
    emit(pulse(1, 50), pulse(0, 70), RETURN)
    markers = {"respond": 1, "preamble_drive": 2} if reactive else None
    return program.assemble(markers=markers), data


def dht_sensor(*, model="dht22", humidity_tenths=550, temperature_tenths=250, reactive=False):
    return dht_response(reading_bytes(model, humidity_tenths, temperature_tenths),
                        model=model, reactive=reactive)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=START_US, default="dht22")
    parser.add_argument("--humidity-tenths", type=int, default=550)
    parser.add_argument("--temperature-tenths", type=int, default=250)
    args = parser.parse_args()
    try:
        words, data = dht_sensor(model=args.model, humidity_tenths=args.humidity_tenths,
                                 temperature_tenths=args.temperature_tenths)
        print_upload(words, data=data, extended=True)
    except ValueError as error:
        parser.error(str(error))
