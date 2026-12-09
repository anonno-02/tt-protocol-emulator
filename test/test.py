# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge

from i2c_program import address_ack, tmp117_id
from tmp117_program import read_scenario, tmp117_startup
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
    half_bit = 100  # 5 us at 20 MHz, giving a 100 kHz bus.

    def __init__(self, dut):
        self.dut = dut

    async def phase(self, scl, controller_low):
        dut = self.dut
        samples = []
        for _ in range(self.half_bit):
            oe = int(dut.uio_oe.value)
            assert oe in (0, 1), "The target drove a pin other than SDA"
            if oe:
                assert int(dut.uio_out.value) == 0, "The target drove SDA high"
            sda = int(not (controller_low or oe))
            dut.uio_in.value = (scl << 1) | sda
            samples.append((sda, oe))
            await FallingEdge(dut.clk)
        return samples

    async def start(self):
        await self.phase(1, False)
        await self.phase(1, True)

    async def stop(self):
        await self.phase(0, True)
        await self.phase(1, True)
        assert await self.phase(1, False) == [(1, 0)] * self.half_bit

    async def write_byte(self, byte, ack):
        for shift in range(7, -1, -1):
            bit = (byte >> shift) & 1
            low = await self.phase(0, not bit)
            assert low[-10:] == [(bit, 0)] * 10
            assert await self.phase(1, not bit) == [(bit, 0)] * self.half_bit

        expected = (int(not ack), int(ack))
        low = await self.phase(0, False)
        assert low[-10:] == [expected] * 10, "SDA missed ninth-clock setup"
        assert await self.phase(1, False) == [expected] * self.half_bit

    async def read_byte(self, ack):
        result = 0
        for _ in range(8):
            low = await self.phase(0, False)
            sda, drive = low[-1]
            assert low[-10:] == [(sda, drive)] * 10
            assert await self.phase(1, False) == [(sda, drive)] * self.half_bit
            result = (result << 1) | sda
        low = await self.phase(0, ack)
        expected = (int(not ack), 0)
        assert low[-10:] == [expected] * 10, "Target did not release SDA for controller ACK"
        assert await self.phase(1, ack) == [expected] * self.half_bit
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
        assert release[8:] == [(1, 0)] * (bus.half_bit - 8)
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
    host = LoaderHost(dut)
    bus = I2cController(dut)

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
    host = LoaderHost(dut)
    bus = I2cController(dut)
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
