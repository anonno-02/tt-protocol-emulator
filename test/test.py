# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge


@cocotb.test()
async def test_uploaded_instruction(dut):
    dut.ena.value = 1
    dut.rst_n.value = 0
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    cocotb.start_soon(Clock(dut.clk, 50, unit="ns").start())

    request = 0

    async def send_nibble(data):
        nonlocal request
        await FallingEdge(dut.clk)
        dut.ui_in.value = (request << 4) | data

        await FallingEdge(dut.clk)
        request ^= 1
        dut.ui_in.value = (request << 4) | data

        for _ in range(8):
            await FallingEdge(dut.clk)
            if (int(dut.uo_out.value) & 1) == request:
                return

        raise AssertionError(f"No ACK for nibble {data:X}")

    for word, level in [(0x110000, 1), (0x100000, 0)]:
        await FallingEdge(dut.clk)
        dut.rst_n.value = 0
        dut.ui_in.value = 0
        request = 0

        await ClockCycles(dut.clk, 3)
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 0
        dut.rst_n.value = 1

        for shift in range(0, 24, 4):
            await send_nibble((word >> shift) & 0xF)
            assert int(dut.uio_oe.value) == 0

        await send_nibble(0xA)
        await ClockCycles(dut.clk, 2)
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) == 1
        assert int(dut.uio_out.value) == level