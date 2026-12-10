# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

from hashlib import sha256
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge
from cocotb.utils import get_sim_time

from assembler import Assembler
from i2c_program import address_ack, tmp117_id
from ps2_program import CLOCK as PS2_CLOCK, DATA as PS2_DATA, ps2_keyboard
from spi_program import (
    CS_N, MATCH, MAX_PACKET_BYTES, MISO, MOSI, RECORD_BYTES, SCK,
    spi_exchange, spi_packet,
)
from tmp117_program import read_scenario, tmp117_startup
from uart_program import (
    HALT, UART_BIT_CLOCKS, UART_FRAMING_ERROR, UART_RX, UART_TX,
    branch_data_end, branch_eq, branch_pin, data_read, data_seek, data_write,
    drive, jump, load_byte, open_drain, sample_in, set_pins, shift_in, shift_out,
    uart_echo, uart_tx, upload_nibbles, wait_edge,
)


class LoaderHost:
    def __init__(self, dut):
        self.dut = dut
        self.request = 0
        dut.ena.value = 1
        dut.rst_n.value = 0
        dut.ui_in.value = 0
        dut.uio_in.value = 0
        cocotb.start_soon(Clock(dut.clk, 50, unit="ns").start())

    async def reset(self):
        await FallingEdge(self.dut.clk)
        self.request = 0
        self.dut.rst_n.value = 0
        self.dut.ui_in.value = 0
        await ClockCycles(self.dut.clk, 3)
        await FallingEdge(self.dut.clk)
        assert int(self.dut.uo_out.value) == 0
        assert int(self.dut.uio_oe.value) == 0
        self.dut.rst_n.value = 1

    async def send(self, nibble):
        await FallingEdge(self.dut.clk)
        self.dut.ui_in.value = (self.request << 4) | nibble
        await FallingEdge(self.dut.clk)
        self.request ^= 1
        self.dut.ui_in.value = (self.request << 4) | nibble

        for _ in range(8):
            await FallingEdge(self.dut.clk)
            if (int(self.dut.uo_out.value) & 1) == self.request:
                return
        raise AssertionError(f"No ACK for nibble {nibble:X}")

    async def start(self, program, *, data=()):
        frame = upload_nibbles(program, data=data)
        for nibble in frame[:-1]:
            await self.send(nibble)
            assert int(self.dut.uio_oe.value) == 0
        await self.send(frame[-1])

    async def upload(self, program):
        await self.start(program)
        for _ in range(4):
            await FallingEdge(self.dut.clk)
            if int(self.dut.uio_oe.value) == 1:
                return
        raise AssertionError("Program never enabled uio[0]")

    async def sample_pin(self, clocks):
        values = []
        for _ in range(clocks):
            assert int(self.dut.uio_oe.value) == 1
            values.append(int(self.dut.uio_out.value))
            await FallingEdge(self.dut.clk)
        return values


@cocotb.test()
async def test_ps2_keyboard_on_frozen_rtl(dut):
    repo = Path(__file__).resolve().parents[1]
    snapshot = (repo / "test" / "rtl-freeze.sha256").read_text(encoding="ascii")
    actual = {
        path.relative_to(repo).as_posix(): sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for path in (repo / "src").rglob("*.v")
    }
    expected = {path: digest for digest, path in (line.split() for line in snapshot.splitlines())}
    assert actual == expected, "RTL differs from the recorded PS/2 baseline"

    host = LoaderHost(dut)
    await host.reset()
    data_mask, clock_mask = 1 << PS2_DATA, 1 << PS2_CLOCK
    bus_mask = data_mask | clock_mask
    scan_codes = b"\x1C\xF0\x1C\xE0\x75\x00\xFF"
    dut.uio_in.value = data_mask  # Host inhibits transmission by holding clock low.
    await host.start(ps2_keyboard(), data=scan_codes)
    for _ in range(2400):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 0, "Transmitter drove the inhibited bus"
    dut.uio_in.value = bus_mask

    received, frame = [], []
    last_clock, last_data = True, True
    last_rise, last_fall, last_data_change = 0, None, None
    # Counts below are in 50 ns system clocks at 20 MHz.
    for tick in range(16_000 * len(scan_codes)):
        await FallingEdge(dut.clk)
        enables, outputs = int(dut.uio_oe.value), int(dut.uio_out.value)
        assert enables & ~bus_mask == 0
        assert outputs & enables == 0, "PS/2 pins must be open-drain"
        levels = bus_mask & ~enables  # Pull-ups restore each released line.
        dut.uio_in.value = levels
        clock, data = bool(levels & clock_mask), bool(levels & data_mask)

        if data != last_data:
            assert clock and last_clock, "Data changed at or during a low clock"
            if frame:
                assert 100 <= tick - last_rise <= 500, "Data hold outside 5–25 us"
            last_data_change = tick

        if clock and not last_clock:
            assert last_fall is not None
            assert tick - last_fall == 600, "Expected a 30 us low clock pulse"
            last_rise = tick
        elif last_clock and not clock:
            if frame:
                assert 600 <= tick - last_rise <= 1000, "Clock high outside 30–50 us"
            else:
                assert tick - last_rise >= 1000, "Insufficient idle time before a frame"
            if last_data_change is not None and last_data_change >= last_rise:
                assert 100 <= tick - last_data_change <= 500, "Data setup outside 5–25 us"
            frame.append(data)
            last_fall = tick
            if len(frame) == 11:
                assert (frame[0], frame[-1]) == (False, True), "Invalid start or stop bit"
                assert sum(frame[1:10]) % 2 == 1, "Invalid odd parity"
                received.append(sum(bit << index for index, bit in enumerate(frame[1:9])))
                assert len(received) <= len(scan_codes), "Unexpected extra PS/2 frame"
                frame.clear()

        last_clock, last_data = clock, data
        if len(received) == len(scan_codes) and not frame and clock and tick - last_rise >= 1500:
            assert levels == bus_mask
            assert bytes(received) == scan_codes
            break
    else:
        raise AssertionError(f"PS/2 transmitter did not finish: received {bytes(received).hex(' ')}")

@cocotb.test()
async def test_timed_instructions(dut):
    host = LoaderHost(dut)
    await host.reset()
    # A word after HALT must never be executed.
    await host.upload([drive(1, 4), drive(0, 6), HALT, drive(1, 1)])
    assert await host.sample_pin(14) == [1] * 4 + [0] * 10
    await host.reset()


@cocotb.test()
async def test_uploaded_uart_bytes(dut):
    host = LoaderHost(dut)
    bit_clocks = 174
    for byte in (0x55, 0xA3):
        await host.reset()
        await host.upload(uart_tx(byte))
        samples = await host.sample_pin(11 * bit_clocks)
        intervals = [samples[start:start + bit_clocks] for start in range(0, len(samples), bit_clocks)]
        bits = [interval[bit_clocks // 2] for interval in intervals]
        for interval, bit in zip(intervals, bits):
            assert all(sample == bit for sample in interval), "A UART transition fell inside a bit"
        assert (bits[0], bits[1], bits[10]) == (1, 0, 1)
        received = sum(bit << index for index, bit in enumerate(bits[2:10]))
        assert received == byte, f"Expected {byte:#04x}, received {received:#04x}"
        assert await host.sample_pin(4) == [1] * 4


@cocotb.test()
async def test_uart_echo_receive(dut):
    host = LoaderHost(dut)
    await host.reset()
    dut.uio_in.value = 1 << UART_RX
    await host.start(uart_echo())
    await ClockCycles(dut.clk, 12, rising=False)

    for byte, bit_clocks in ((0xA3, 174), (0x00, 171), (0xFF, 177), (0x56, 174)):
        echo = cocotb.start_soon(read_uart_echo(dut))
        await send_uart_frame(dut, byte, bit_clocks=bit_clocks)
        assert await echo == byte
        assert int(dut.uio_out.value) & (1 << UART_FRAMING_ERROR) == 0
        await ClockCycles(dut.clk, 12, rising=False)


@cocotb.test()
async def test_uart_echo_framing_error(dut):
    host = LoaderHost(dut)
    tx_mask = 1 << UART_TX
    error_mask = 1 << UART_FRAMING_ERROR
    await host.reset()
    dut.uio_in.value = 1 << UART_RX
    await host.start(uart_echo())
    await ClockCycles(dut.clk, 12, rising=False)

    # A start pulse that ends before the midpoint should produce neither echo nor error.
    dut.uio_in.value = 0
    await ClockCycles(dut.clk, UART_BIT_CLOCKS // 4, rising=False)
    dut.uio_in.value = 1 << UART_RX
    for _ in range(11 * UART_BIT_CLOCKS):
        await FallingEdge(dut.clk)
        assert int(dut.uio_out.value) == tx_mask

    malformed = cocotb.start_soon(send_uart_frame(dut, 0x56, stop=0))
    for _ in range(12 * UART_BIT_CLOCKS):
        await FallingEdge(dut.clk)
        assert int(dut.uio_out.value) & tx_mask
    await malformed
    assert int(dut.uio_out.value) == tx_mask | error_mask

    dut.uio_in.value = 1 << UART_RX
    await ClockCycles(dut.clk, 2 * UART_BIT_CLOCKS, rising=False)
    assert int(dut.uio_out.value) == tx_mask | error_mask
    echo = cocotb.start_soon(read_uart_echo(dut))
    await send_uart_frame(dut, 0x63)
    assert await echo == 0x63
    assert int(dut.uio_out.value) == tx_mask


async def send_uart_frame(dut, byte, *, bit_clocks=UART_BIT_CLOCKS, stop=1):
    for level in (0, *((byte >> bit) & 1 for bit in range(8)), stop):
        dut.uio_in.value = level << UART_RX
        await ClockCycles(dut.clk, bit_clocks, rising=False)


async def read_uart_echo(dut):
    tx_mask = 1 << UART_TX
    expected_outputs = tx_mask | (1 << UART_FRAMING_ERROR)
    for _ in range(12 * UART_BIT_CLOCKS):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) == expected_outputs
        if not (int(dut.uio_out.value) & tx_mask):
            break
    else:
        raise AssertionError("UART echo did not start")

    bits = []
    for _ in range(10):
        level = int(bool(int(dut.uio_out.value) & tx_mask))
        bits.append(level)
        for _ in range(UART_BIT_CLOCKS):
            assert int(bool(int(dut.uio_out.value) & tx_mask)) == level
            await FallingEdge(dut.clk)
    assert (bits[0], bits[-1]) == (0, 1)
    return sum(level << bit for bit, level in enumerate(bits[1:-1]))


@cocotb.test()
async def test_loader_bounds_and_reset(dut):
    host = LoaderHost(dut)
    for low, high in ((0, 0), (1, 8)):  # Invalid lengths 0 and 129.
        await host.reset()
        for nibble in [low, high, *upload_nibbles([drive(1, 4)])]:
            await host.send(nibble)
        await ClockCycles(dut.clk, 4)
        assert int(dut.uio_oe.value) == 0

    await host.reset()
    frame = upload_nibbles([drive(1, 4), HALT])
    for nibble in frame[:8]:  # Length and just the first instruction.
        await host.send(nibble)
    await host.send(0xA)
    await ClockCycles(dut.clk, 4)
    assert int(dut.uio_oe.value) == 0

    await host.reset()
    await host.upload([drive(1, 1)] + [drive(0, 1)] * 126 + [drive(1, 1)])
    # The last slot executes, and the instruction pointer cannot wrap to slot zero.
    assert await host.sample_pin(146) == [1] + [0] * 126 + [1] * 19

    await host.reset()
    await host.upload([drive(0, 1)])
    assert await host.sample_pin(20) == [0] * 20


@cocotb.test()
async def test_data_loader_bounds(dut):
    host = LoaderHost(dut)
    program = [drive(1, 1), HALT]
    prefix = upload_nibbles(program)[:-1]
    for bad_size in (0, 33):
        await host.reset()
        for nibble in [*prefix, 0xB, bad_size & 0xF, bad_size >> 4, 0xA]:
            await host.send(nibble)
        await ClockCycles(dut.clk, 6, rising=False)
        assert int(dut.uio_oe.value) == 0

    await host.reset()
    frame = upload_nibbles(program, data=b"\xBA\xAB")
    # A and B inside the data section are payload, even after a pause.
    for nibble in frame[:-1]:
        await host.send(nibble)
        await ClockCycles(dut.clk, 4, rising=False)
        assert int(dut.uio_oe.value) == 0
    await host.send(frame[-1])
    await ClockCycles(dut.clk, 5, rising=False)
    assert int(dut.uio_oe.value) == 1
    assert int(dut.uio_out.value) == 1


@cocotb.test()
async def test_buffered_packet_transmit(dut):
    host = LoaderHost(dut)
    clock_pin, data_pin = 7, 5
    clock_mask, data_mask, done_mask = 1 << clock_pin, 1 << data_pin, 1 << 3
    program = [
        branch_data_end(4),
        data_read(),
        shift_out(0, clock_pin=clock_pin, data_pin=data_pin),
        0xA00000,  # Jump to the end check before reading the next byte.
        set_pins(done_mask | data_mask, enables=done_mask, levels=done_mask),
        HALT,
    ]
    # The same six instructions send a full buffer, a shorter packet, or nothing.
    for payload in (bytes(range(32)), b"\xAF\x35\x80", b""):
        await host.reset()
        dut.uio_in.value = clock_mask
        await host.start(program, data=payload)
        await ClockCycles(dut.clk, 8, rising=False)

        for byte in payload:
            actual = 0
            for _ in range(8):
                assert int(dut.uio_oe.value) & done_mask == 0
                dut.uio_in.value = 0
                await ClockCycles(dut.clk, 3, rising=False)
                assert int(dut.uio_out.value) & data_mask == 0
                actual = (actual << 1) | int(not (int(dut.uio_oe.value) & data_mask))
                dut.uio_in.value = clock_mask
                await ClockCycles(dut.clk, 6, rising=False)
            assert actual == byte

        assert int(dut.uio_oe.value) == done_mask
        assert int(dut.uio_out.value) == done_mask


@cocotb.test()
async def test_runtime_buffer_write_and_reset(dut):
    host = LoaderHost(dut)
    await host.reset()
    await host.start([
        data_seek(31),
        shift_in(7, 1, 8, data_pin=5),
        data_write(),
        load_byte(0xE1),
        data_write(),      # The pointer is at 32, so this must not overwrite byte 0.
        data_read(),       # Address 32 returns zero, and the pointer stays at 32.
        branch_eq(0, 8),
        HALT,
        branch_data_end(10),
        HALT,
        data_seek(0),
        data_read(),
        branch_eq(0x5A, 14),
        HALT,
        data_read(),       # Address 1 is an unwritten hole below the end.
        branch_eq(0, 17),
        HALT,
        data_seek(31),
        data_read(),
        branch_eq(0xC3, 21),
        HALT,
        drive(1, 1),
        HALT,
    ], data=b"\x5A")

    for bit in range(7, -1, -1):
        pins = ((0xC3 >> bit) & 1) << 5
        dut.uio_in.value = pins
        await ClockCycles(dut.clk, 5, rising=False)
        dut.uio_in.value = pins | (1 << 7)
        await ClockCycles(dut.clk, 5, rising=False)
    await ClockCycles(dut.clk, 24, rising=False)
    assert int(dut.uio_oe.value) == 1
    assert int(dut.uio_out.value) == 1

    await host.reset()
    await host.start([data_seek(31), data_read(), branch_eq(0, 4), HALT, drive(1, 1)])
    await ClockCycles(dut.clk, 8, rising=False)
    assert int(dut.uio_oe.value) == 1
    assert int(dut.uio_out.value) == 1


@cocotb.test()
async def test_programmable_pin_directions(dut):
    host = LoaderHost(dut)
    await host.reset()
    await host.start([
        set_pins(0xFF, enables=0xFF, levels=0xA5),
        set_pins(0xC3, enables=0x40, levels=0x40),
        drive(1, 1, pin=1),
        open_drain(1, 2, pin=7),
        open_drain(0, 1, pin=7),
        HALT,
    ])

    for _ in range(4):
        if int(dut.uio_oe.value) != 0:
            break
        await FallingEdge(dut.clk)

    # Each tuple is the complete output byte and direction byte for one clock.
    # The second instruction drives bit 6 and releases bits 7, 1 and 0 together.
    for levels, enables in (
        (0xA5, 0xFF),
        (0x64, 0x7C),
        (0x66, 0x7E),
        (0x66, 0xFE),
        (0x66, 0xFE),
        (0x66, 0x7E),
        (0x66, 0x7E),
    ):
        assert int(dut.uio_out.value) == levels
        assert int(dut.uio_oe.value) == enables
        await FallingEdge(dut.clk)

    await host.reset()
    assert int(dut.uio_out.value) == 0


@cocotb.test()
async def test_programmable_pin_inputs(dut):
    host = LoaderHost(dut)
    await host.reset()
    await host.start([
        wait_edge(7, 1),
        branch_pin(6, 1, 3),
        HALT,
        sample_in(5),
        branch_eq(1, 6),
        HALT,
        drive(1, 1, pin=4),
        HALT,
    ])

    # A matching edge on pin 0 must not wake an instruction waiting on pin 7.
    dut.uio_in.value = 0x01
    for _ in range(8):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 0

    dut.uio_in.value = 0xE0
    for _ in range(10):
        await FallingEdge(dut.clk)
        if int(dut.uio_oe.value) != 0:
            break
    assert int(dut.uio_oe.value) == 0x10
    assert int(dut.uio_out.value) == 0x10


@cocotb.test()
async def test_programmable_shift_in(dut):
    host = LoaderHost(dut)
    serial_bits = (1, 0, 1, 1, 0, 0, 1, 0)
    for clock_pin, data_pin, edge, lsb_first, count, expected in (
        (7, 5, 1, False, 8, 0xB2),
        (4, 6, 0, True, 8, 0x4D),
        (2, 7, 1, True, 3, 0xA0),
    ):
        await host.reset()
        idle_clock = (1 - edge) << clock_pin
        active_clock = edge << clock_pin
        unrelated_clock = 1 << (clock_pin ^ 1)
        dut.uio_in.value = idle_clock
        await host.start([
            shift_in(clock_pin, edge, count, data_pin=data_pin, lsb_first=lsb_first),
            branch_eq(expected, 3),
            HALT,
            drive(1, 1, pin=3),
            HALT,
        ])

        for index, bit in enumerate(serial_bits[:count]):
            inputs = bit << data_pin
            dut.uio_in.value = idle_clock | inputs | unrelated_clock
            await ClockCycles(dut.clk, 5, rising=False)
            assert int(dut.uio_oe.value) == 0
            dut.uio_in.value = active_clock | inputs
            await ClockCycles(dut.clk, 6, rising=False)
            if index + 1 < count:
                assert int(dut.uio_oe.value) == 0
                dut.uio_in.value = idle_clock | ((1 - bit) << data_pin)
                await ClockCycles(dut.clk, 5, rising=False)

        assert int(dut.uio_oe.value) == 0x08
        assert int(dut.uio_out.value) == 0x08


@cocotb.test()
async def test_programmable_shift_out(dut):
    host = LoaderHost(dut)
    for clock_pin, data_pin, edge, lsb_first, count, serial_bits in (
        (7, 5, 0, False, 8, (0, 0, 1, 1, 0, 0, 1, 0)),
        (4, 6, 1, True, 3, (0, 1, 0)),
    ):
        await host.reset()
        idle_clock = (1 - edge) << clock_pin
        active_clock = edge << clock_pin
        unrelated_clock = 1 << (clock_pin ^ 1)
        data_mask = 1 << data_pin
        dut.uio_in.value = idle_clock
        await host.start([
            load_byte(0x32),
            shift_out(edge, count, clock_pin=clock_pin, data_pin=data_pin, lsb_first=lsb_first),
            drive(1, 1, pin=3),
            HALT,
        ])

        prior_enables = 0
        for index, bit in enumerate(serial_bits):
            dut.uio_in.value = idle_clock | unrelated_clock
            await ClockCycles(dut.clk, 5, rising=False)
            assert int(dut.uio_oe.value) == prior_enables

            dut.uio_in.value = active_clock
            await ClockCycles(dut.clk, 5, rising=False)
            prior_enables = 0 if bit else data_mask
            finished = 0x08 if index + 1 == count else 0
            assert int(dut.uio_oe.value) == prior_enables | finished
            assert int(dut.uio_out.value) == finished


@cocotb.test()
async def test_open_drain_response_to_scl_edge(dut):
    host = LoaderHost(dut)
    await host.reset()
    dut.uio_in.value = 0b11  # SCL high and an external pull-up on SDA.
    await host.start([
        branch_pin(1, 1, 0),  # Wait until SCL is low, even if it starts high.
        branch_pin(1, 0, 1),  # Then wait for it to return high.
        open_drain(1, 4),     # Pull SDA low for four system clocks.
        open_drain(0, 1),     # Release SDA before halting.
        HALT,
    ])

    for _ in range(8):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 0
    dut.uio_in.value = 0b01
    for _ in range(8):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 0

    dut.uio_in.value = 0b11
    for _ in range(3):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 0
    for _ in range(4):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 1
        assert int(dut.uio_out.value) == 0
        dut.uio_in.value = 0b10  # With SDA driven low, the pad reads low.
    for _ in range(4):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 0
        dut.uio_in.value = 0b11  # Once released, the pull-up restores SDA high.


class I2cController:
    # System clocks per low and high SCL phase. Fast-mode needs at least
    # 1.3 us low, so an even 25/25 split at 20 MHz is too short.
    SCL_CLOCKS = {100_000: (100, 100), 400_000: (26, 24)}

    def __init__(self, dut, bus_hz=100_000):
        self.dut = dut
        self.low_clocks, self.high_clocks = self.SCL_CLOCKS[bus_hz]

    async def phase(self, scl, controller_low, *, clocks=None):
        dut = self.dut
        if clocks is None:
            clocks = self.high_clocks if scl else self.low_clocks
        started_ps = get_sim_time(unit="ps")
        samples = []
        for _ in range(clocks):
            oe = int(dut.uio_oe.value)
            assert oe in (0, 1), "The target drove a pin other than SDA"
            if oe:
                assert int(dut.uio_out.value) == 0, "The target drove SDA high"
            sda = int(not (controller_low or oe))
            dut.uio_in.value = (scl << 1) | sda
            samples.append((sda, oe))
            await FallingEdge(dut.clk)
        assert get_sim_time(unit="ps") - started_ps == clocks * 50_000
        return samples

    async def start(self):
        await self.phase(1, False)
        await self.phase(1, True)

    async def stop(self):
        await self.phase(0, True)
        await self.phase(1, True)
        # After STOP, keep both lines released for the bus-free interval.
        assert await self.phase(1, False, clocks=self.low_clocks) == [(1, 0)] * self.low_clocks

    async def write_byte(self, byte, ack):
        for shift in range(7, -1, -1):
            bit = (byte >> shift) & 1
            low = await self.phase(0, not bit)
            assert low[-10:] == [(bit, 0)] * 10
            assert await self.phase(1, not bit) == [(bit, 0)] * self.high_clocks

        expected = (int(not ack), int(ack))
        low = await self.phase(0, False)
        assert low[-10:] == [expected] * 10, "SDA missed ninth-clock setup"
        assert await self.phase(1, False) == [expected] * self.high_clocks

    async def read_byte(self, ack):
        result = 0
        for _ in range(8):
            low = await self.phase(0, False)
            sda, drive = low[-1]
            assert low[-10:] == [(sda, drive)] * 10
            assert await self.phase(1, False) == [(sda, drive)] * self.high_clocks
            result = (result << 1) | sda
        low = await self.phase(0, ack)
        expected = (int(not ack), 0)
        assert low[-10:] == [expected] * 10, "Target did not release SDA for controller ACK"
        assert await self.phase(1, ack) == [expected] * self.high_clocks
        return result

    async def read_register(self, pointer):
        await self.start()
        await self.write_byte(0x90, ack=True)
        await self.write_byte(pointer, ack=True)
        await self.phase(0, False)
        await self.start()
        await self.write_byte(0x91, ack=True)
        high = await self.read_byte(ack=True)
        low = await self.read_byte(ack=False)
        await self.stop()
        return (high << 8) | low

    async def idle_ms(self, milliseconds):
        await ClockCycles(self.dut.clk, 20_000 * milliseconds)
        await FallingEdge(self.dut.clk)

    async def soft_reset(self):
        config = await self.read_register(0x01)
        await self.start()
        await self.write_byte(0x90, ack=True)
        await self.write_byte(0x01, ack=True)
        await self.write_byte(config >> 8, ack=True)
        await self.write_byte((config & 0xFF) | 0x02, ack=True)
        await self.stop()
        await self.idle_ms(2)


@cocotb.test()
async def test_i2c_address_ack(dut):
    host = LoaderHost(dut)
    bus = I2cController(dut)
    for configured, sent, read in ((0x48, 0x48, 0), (0x48, 0x48, 1),
                                   (0x48, 0x49, 0), (0x49, 0x49, 0)):
        await host.reset()
        dut.uio_in.value = 0b11
        await host.start(address_ack(configured))
        await bus.start()
        await bus.write_byte((sent << 1) | read, ack=configured == sent)
        release = await bus.phase(0, False)
        assert release[8:] == [(1, 0)] * (bus.low_clocks - 8)
        await bus.stop()


@cocotb.test()
async def test_tmp117_device_id(dut):
    host = LoaderHost(dut)
    bus = I2cController(dut)

    for pointer in (0x00, 0x0F):
        await host.reset()
        dut.uio_in.value = 0b11
        await host.start(tmp117_id())
        await bus.start()
        await bus.write_byte(0x90, ack=True)
        await bus.write_byte(pointer, ack=pointer == 0x0F)
        if pointer == 0x0F:
            await bus.phase(0, False)
            await bus.start()  # Repeated START without STOP.
            await bus.write_byte(0x91, ack=True)
            assert await bus.read_byte(ack=True) == 0x01
            assert await bus.read_byte(ack=False) == 0x17
        await bus.stop()


@cocotb.test()
async def test_tmp117_driver_startup(dut):
    await check_tmp117_driver_startup(dut, 100_000)


@cocotb.test()
async def test_tmp117_driver_startup_400khz(dut):
    await check_tmp117_driver_startup(dut, 400_000)


async def check_tmp117_driver_startup(dut, bus_hz):
    host = LoaderHost(dut)
    bus = I2cController(dut, bus_hz)

    await host.reset()
    dut.uio_in.value = 0b11
    await host.start(tmp117_startup(conversion_ms=8))
    # The driver's I2C-device probe writes only the address and then stops.
    await bus.start()
    await bus.write_byte(0x90, ack=True)
    await bus.stop()
    assert await bus.read_register(0x0F) == 0x0117

    await bus.soft_reset()
    early_config = await bus.read_register(0x01)
    assert early_config == 0x0220
    assert await bus.read_register(0x00) == 0x8000
    for _ in range(12):
        await bus.idle_ms(1)
        if (await bus.read_register(0x01)) & 0x2000:
            break
    else:
        raise AssertionError("TMP117 never reported Data_Ready after reset")

    assert await bus.read_register(0x01) == 0x0220  # Ready cleared by the previous read.
    assert await bus.read_register(0x00) == 0x0C80  # 25 °C.

    await bus.soft_reset()
    await bus.idle_ms(8)
    assert await bus.read_register(0x00) == 0x0C80
    assert await bus.read_register(0x01) == 0x0220  # A temperature read also clears ready.


@cocotb.test()
async def test_tmp117_fan_scenario(dut):
    await check_tmp117_fan_scenario(dut, 100_000)


@cocotb.test()
async def test_tmp117_fan_scenario_400khz(dut):
    await check_tmp117_fan_scenario(dut, 400_000)


async def check_tmp117_fan_scenario(dut, bus_hz):
    host = LoaderHost(dut)
    bus = I2cController(dut, bus_hz)
    scenario = Path(__file__).resolve().parents[1] / "examples" / "fan_cycle.toml"
    _, steps = read_scenario(scenario)
    accelerated = [(at_ms // 250, celsius) for at_ms, celsius in steps]
    await host.reset()
    dut.uio_in.value = 0b11
    await host.start(tmp117_startup(8, accelerated))
    await bus.soft_reset()
    assert await bus.read_register(0x00) == 0x8000

    temperatures, fan_output = [], []
    for delay in (7, 12, 12):
        await bus.idle_ms(delay)
        assert await bus.read_register(0x01) == 0x2220
        raw = await bus.read_register(0x00)
        signed = raw if raw < 0x8000 else raw - 0x10000
        temperature = signed / 128
        temperatures.append(temperature)
        fan_output.append(temperature >= 50)
        assert await bus.read_register(0x01) == 0x0220

    assert temperatures == [25, 80, 25]
    assert fan_output == [False, True, False]


@cocotb.test()
async def test_spi_mode0_exchange(dut):
    host = LoaderHost(dut)
    half_bit = 100
    for transmitted, expected_reply, peripheral_reply in (
        (0x96, 0x35, 0x35),
        (0xA7, 0xC2, 0xC2),
        (0x96, 0x35, 0x34),
    ):
        await host.reset()
        await host.start(spi_exchange(transmitted, expected_reply))
        received_bits = []
        selected = False
        last_sck = 0
        last_edge = None
        cs_asserted = None
        cs_released = False

        for tick in range(2000):
            await FallingEdge(dut.clk)
            oe, out = int(dut.uio_oe.value), int(dut.uio_out.value)
            assert oe & ~0b11101 == 0, "SPI drove an input or unused pin"
            cs_active = bool(oe & (1 << CS_N)) and not out & (1 << CS_N)
            sck = (out >> SCK) & 1
            mosi = (out >> MOSI) & 1

            if cs_active:
                assert oe & (1 << SCK)
                if not selected:
                    assert sck == 0 and cs_asserted is None
                    cs_asserted = tick
                    dut.uio_in.value = ((peripheral_reply >> 7) & 1) << MISO
                if sck != last_sck:
                    assert tick - (last_edge if last_edge is not None else cs_asserted) == half_bit
                    last_edge = tick
                    if sck:
                        assert oe & (1 << MOSI) and len(received_bits) < 8
                        received_bits.append(mosi)
                    elif len(received_bits) < 8:
                        bit = (peripheral_reply >> (7 - len(received_bits))) & 1
                        dut.uio_in.value = bit << MISO
                if sck:
                    assert mosi == received_bits[-1], "MOSI changed during SCK high"
            elif selected:
                assert sck == 0 and len(received_bits) == 8
                assert tick - last_edge == half_bit
                cs_released = True

            if oe & (1 << MATCH):
                assert cs_released and not cs_active
                assert received_bits == [(transmitted >> bit) & 1 for bit in range(7, -1, -1)]
                assert ((out >> MATCH) & 1) == int(expected_reply == peripheral_reply)
                break
            selected = cs_active
            last_sck = sck
        else:
            raise AssertionError("SPI firmware did not finish the exchange")


async def run_spi_peripheral(dut, mode, reply):
    """Drive MISO on the shift edge and capture MOSI on the sample edge."""
    idle, sample_level = [(0, 1), (0, 0), (1, 0), (1, 1)][mode]
    bits = [(byte >> bit) & 1 for byte in reply for bit in range(7, -1, -1)]
    received = []
    previous_sck = idle
    selected_at = last_edge = None
    deselected = False
    edge_count = 0

    for tick in range(2000 * len(reply) + 300):
        await FallingEdge(dut.clk)
        enables, levels = int(dut.uio_oe.value), int(dut.uio_out.value)
        assert enables & (1 << MISO) == 0
        active = bool(enables & (1 << CS_N)) and not levels & (1 << CS_N)
        sck = (levels >> SCK) & 1
        if active:
            assert enables & (1 << SCK)
            assert not deselected, "CS pulsed high between bytes"
            if selected_at is None:
                assert sck == idle
                selected_at = tick
                if sample_level != idle:  # CPHA=0 needs the first MISO bit before the first edge.
                    dut.uio_in.value = bits[0] << MISO
            if sck != previous_sck:
                edge_count += 1
                if last_edge is None:
                    assert tick - selected_at >= 100
                elif sck != idle and len(received) and len(received) % 8 == 0:
                    assert tick - last_edge >= 100  # Byte bookkeeping can extend idle.
                else:
                    assert tick - last_edge == 100
                last_edge = tick
                if sck == sample_level:
                    assert enables & (1 << MOSI)
                    received.append((levels >> MOSI) & 1)
                elif len(received) < len(bits):
                    dut.uio_in.value = bits[len(received)] << MISO
        elif selected_at is not None and not deselected:
            assert sck == idle
            assert edge_count == 2 * len(bits)
            assert len(received) == len(bits)
            deselected = True

        previous_sck = sck
        if enables & (1 << MATCH):
            assert deselected and not active
            sent = bytes(sum(bit << (7 - index) for index, bit in enumerate(received[start:start + 8]))
                         for start in range(0, len(received), 8))
            return sent, bool(levels & (1 << MATCH))

    raise AssertionError("Buffered SPI exchange did not finish")


@cocotb.test()
async def test_spi_buffered_modes(dut):
    host = LoaderHost(dut)
    tx, reply = b"\x96\x00\xA7", b"\x35\xFF\xC2"
    for mode in range(4):
        await host.reset()
        program, data = spi_packet(tx, reply, mode=mode)
        await host.start(program, data=data)
        assert await run_spi_peripheral(dut, mode, reply) == (tx, True)


@cocotb.test()
async def test_spi_buffer_bounds_and_rx_capture(dut):
    host = LoaderHost(dut)
    tx = bytes(range(MAX_PACKET_BYTES))
    expected = bytes(range(0x80, 0x80 + MAX_PACKET_BYTES))
    await host.reset()
    program, data = spi_packet(tx, expected, mode=2)
    await host.start(program, data=data)
    assert await run_spi_peripheral(dut, 2, expected) == (tx, True)

    for reply in (b"\x34\xC2", b"\x35\xC3"):
        await host.reset()
        program, data = spi_packet(b"\x96\xA7", b"\x35\xC2", mode=3)
        # Append a black-box check of captured bytes, including the one that mismatched.
        check = Assembler()
        check.emit(*(jump(len(program)) if word == HALT else word for word in program))
        for index, byte in enumerate(reply):
            check.emit(data_seek(index * RECORD_BYTES + 2), data_read())
            check.target(branch_eq, f"capture_ok_{index}", byte)
            check.emit(HALT)
            check.label(f"capture_ok_{index}")
        check.emit(drive(1, 1, pin=5), HALT)
        await host.start(check.assemble(), data=data)
        assert await run_spi_peripheral(dut, 3, reply) == (b"\x96\xA7", False)
        await ClockCycles(dut.clk, 16, rising=False)
        assert int(dut.uio_oe.value) & (1 << 5)
        assert int(dut.uio_out.value) & (1 << 5)
