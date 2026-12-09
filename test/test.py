# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

from uart_program import HALT, branch_pin, drive, open_drain, uart_tx, upload_nibbles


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

    async def start(self, program):
        frame = upload_nibbles(program)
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
async def test_loader_bounds_and_reset(dut):
    host = LoaderHost(dut)
    for low, high in ((0, 0), (1, 1)):  # Invalid lengths 0 and 17.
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
    await host.upload([drive(1, 1)] + [drive(0, 1)] * 14 + [drive(1, 1)])
    # The last slot executes, and the instruction pointer cannot wrap to slot zero.
    assert await host.sample_pin(34) == [1] + [0] * 14 + [1] * 19

    await host.reset()
    await host.upload([drive(0, 1)])
    assert await host.sample_pin(20) == [0] * 20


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
