# SPDX-FileCopyrightText: © 2024 Tiny Tapeout
# SPDX-License-Identifier: Apache-2.0

from pathlib import Path
import sys
from random import Random
from zlib import crc32

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, Timer, with_timeout
from cocotb.utils import get_sim_time

from assembler import Assembler
from burst_program import burst_transfer, configure_burst
from can_program import (
    CAN_ARB_LOST, CAN_DONE, CAN_ERROR, CAN_ONE, CAN_READBACK, CAN_READY, CAN_RX, CAN_TX, CAN_VALID,
    CAPTURE_BYTES, CRC_FEEDBACK as CAN_CRC_FEEDBACK, READBACK_CLOCKS, RX_RESULT_BYTES,
    can_receive, can_receive_active, can_receive_checked, can_transmit, can_transmit_active, can_transmit_encoded,
    decode_capture, standard_frame_bits, stuff_bits as can_stuff_bits,
)
from dht_program import DATA as DHT_DATA, dht_response, dht_sensor
from dual_program import spi_dht22_image
from ethernet_program import (
    CRC_FEEDBACK_MASK as ETHERNET_CRC_FEEDBACK, CRC_OK as ETHERNET_CRC_OK,
    CRC_ONE as ETHERNET_CRC_ONE,
    DONE as ETHERNET_DONE, READBACK as ETHERNET_READBACK,
    READBACK_CLOCKS as ETHERNET_READBACK_CLOCKS, READY as ETHERNET_READY,
    RX as ETHERNET_RX, SFD as ETHERNET_SFD, TX as ETHERNET_TX,
    RESPONDER_FRAME as ETHERNET_RESPONDER_FRAME,
    REPEAT_LOCAL_MAC as ETHERNET_REPEAT_LOCAL, REPEAT_PEER_MAC as ETHERNET_REPEAT_PEER,
    repeated_reply,
    crc32_generate_upload, ethernet_frame_upload, manchester_receive_upload, manchester_upload,
)
from i2c_program import address_ack, tmp117_id
from jtag_program import jtag_tap
from onewire_program import (CRC_FEEDBACK as ONEWIRE_CRC_FEEDBACK, DQ as ONEWIRE_DQ,
                             SELECTED as ONEWIRE_SELECTED, ds18b20_rom, ds18b20_sensor)
from ps2_program import CLOCK as PS2_CLOCK, DATA as PS2_DATA, ps2_keyboard
from spi_program import (
    CS_N, HALF_BIT_CLOCKS, MATCH, MAX_PACKET_BYTES, MISO, MOSI, RECORD_BYTES, SCK, SPI_HZ,
    spi_burst_packet, spi_exchange, spi_packet,
)
from swd_program import SWCLK, SWDIO, swd_idcode
from tmp117_program import read_scenario, tmp117_startup
from usb_ls_buffered_control_program import buffered_control_program
from usb_ls_buffered_descriptor_program import (
    ADDRESS_ACTIVE as BUFFERED_ADDRESS_ACTIVE, COMPLETE as BUFFERED_DESCRIPTOR_COMPLETE,
    usb_ls_buffered_get_device_descriptor,
)
from usb_ls_buffered_setup_program import (
    ERROR as BUFFERED_SETUP_ERROR, FRAME_ERROR as BUFFERED_SETUP_FRAME_ERROR,
    READY as BUFFERED_SETUP_READY, TOKEN_OK as BUFFERED_SETUP_TOKEN_OK, usb_ls_buffered_setup,
)
from usb_ls_combined_program import SHIFT_ONE as COMBINED_SHIFT_ONE, usb_ls_address_and_descriptor
from usb_ls_program import _crc16, usb_ls_packet
from usb_ls_descriptor_program import (
    COMPLETE as DESCRIPTOR_COMPLETE, ERROR as DESCRIPTOR_ERROR,
    SHIFT_ZERO as DESCRIPTOR_SHIFT_ZERO, usb_ls_get_descriptor, usb_ls_get_device_descriptor,
    usb_ls_set_address,
)
from usb_ls_rx_program import (
    RX_BIT, RX_DONE, RX_ERROR, RX_PREVIOUS_J, RX_STROBE,
    ReceivedPacket, decode_usb_bits, usb_ls_receiver,
)
from usb_ls_setup_program import (
    ERROR as SETUP_ERROR, PREVIOUS_J as SETUP_PREVIOUS_J, TOKEN_OK as SETUP_TOKEN_OK,
    _line_symbols, endpoint_zero_token, usb_ls_setup,
)
from uart_program import (
    HALT, UART_BIT_CLOCKS, UART_FRAMING_ERROR, UART_RX, UART_TX,
    branch_data_end, branch_eq, branch_pin, data_read, data_read_indexed, data_seek,
    data_write, data_write_indexed,
    call, drive, jump, load_byte, open_drain, sample_in, set_pins, shift_in, shift_out,
    dual_upload_nibbles, event_upload_nibbles, timed_dual_upload_nibbles, uart_echo, uart_tx, upload_nibbles, wait_edge, wait_clocks,
)


class LoaderHost:
    def __init__(self, dut, *, clock_ps=50_000):
        self.dut = dut
        self.request = 0
        dut.ena.value = 1
        dut.rst_n.value = 0
        dut.ui_in.value = 0
        dut.uio_in.value = 0
        cocotb.start_soon(Clock(dut.clk, clock_ps, unit="ps").start())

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

    async def start(self, program, *, data=(), extended=False, marked=False):
        frame = upload_nibbles(program, data=data, extended=extended, marked=marked)
        await self.start_frame(frame)

    async def start_frame(self, frame):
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

    async def sample_marker(self, *, bank_b=False):
        """Read both halves of the same registered marker before the next edge."""
        select = 64 if bank_b else 0
        self.dut.ui_in.value = (self.request << 4) | select
        await Timer(1, unit="ns")
        low = (int(self.dut.uo_out.value) >> 1) & 15
        self.dut.ui_in.value = (self.request << 4) | select | 32
        await Timer(1, unit="ns")
        high = (int(self.dut.uo_out.value) >> 1) & 15
        return low | (high << 4)

    async def sample_rule(self, rule=0):
        self.dut.ui_in.value = (self.request << 4) | (rule << 6)
        await Timer(1, unit="ns")
        return (int(self.dut.uo_out.value) >> 5) & 7


@cocotb.test()
async def test_ps2_keyboard(dut):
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
async def test_usb_low_speed_packets(dut):
    host = LoaderHost(dut)
    for pid, pid_byte, payload in (
        ("ACK", 0xD2, b""),
        ("NAK", 0x5A, b""),
        ("STALL", 0x1E, b""),
        ("DATA0", 0xC3, b""),
        ("DATA0", 0xC3, b"\x35\x00\xA6"),
        ("DATA1", 0x4B, b"\xFF" * 8),
    ):
        await host.reset()
        dut.uio_in.value = 0b01  # A low-speed device's pull-up establishes J.
        program, data = usb_ls_packet(pid, payload)
        await host.start(program, data=data)
        states, _ = await capture_usb_packet(dut)

        se0 = states.index(0)
        assert states[se0:] == [0] * 27 + [1] * 13, "Wrong EOP or bus release"
        wire_bits = []
        previous = 1
        for index in range(160):
            middle = (40 * index + 20) // 3  # Center recovered from SOP at 1.5 Mb/s.
            if middle >= se0:
                break
            symbol = states[middle]
            wire_bits.append(int(symbol == previous))
            previous = symbol
        assert abs(3 * se0 - 40 * len(wire_bits)) <= 2, "EOP began off the bit grid"
        for tick in range(1, se0):
            if states[tick] != states[tick - 1]:
                boundary = (3 * tick + 20) // 40
                assert abs(3 * tick - 40 * boundary) <= 2, "NRZI edge drifted off the bit grid"

        decoded = []
        ones = stuffed_zeros = 0
        for bit in wire_bits:
            if ones == 6:
                assert bit == 0, "Missing stuffed zero"
                stuffed_zeros += 1
                ones = 0
            else:
                decoded.append(bit)
                ones = ones + 1 if bit else 0
        assert ones != 6 and len(decoded) % 8 == 0
        packet = bytes(sum(bit << index for index, bit in enumerate(decoded[i:i + 8]))
                       for i in range(0, len(decoded), 8))
        assert packet[:2] == bytes((0x80, pid_byte))
        assert ((packet[1] >> 4) ^ (packet[1] & 0xF)) == 0xF
        if pid.startswith("DATA"):
            assert packet[2:-2] == payload and len(packet) == 4 + len(payload)
            # Independent MSB-register check on payload plus transmitted CRC.
            remainder = 0xFFFF
            for byte in packet[2:]:
                for index in range(8):
                    feedback = (remainder >> 15) ^ ((byte >> index) & 1)
                    remainder = ((remainder << 1) & 0xFFFF) ^ (0x8005 if feedback else 0)
            assert remainder == 0x800D, "Incorrect USB CRC-16 residue"
        else:
            assert len(packet) == 2
        if payload == b"\xFF" * 8:
            assert stuffed_zeros >= 10


async def capture_usb_packet(dut, *, auxiliary_mask=0):
    states = []
    start_ns = None
    for _ in range(2500):
        await FallingEdge(dut.clk)
        enables = int(dut.uio_oe.value) & ~auxiliary_mask
        output = int(dut.uio_out.value) & ~auxiliary_mask
        assert enables in (0, 0b11), "USB pins must enable and release together"
        assert output in (0, 1, 2), "Unexpected SE1 or unrelated driven pin"
        feedback = int(dut.uio_out.value) & auxiliary_mask & int(dut.uio_oe.value)
        dut.uio_in.value = feedback | (output if enables else 1)
        if enables:
            if not states:
                assert output == 2, "USB SYNC must start with K"
                start_ns = get_sim_time(unit="ns") - 25  # Outputs changed on the preceding rising edge.
            states.append(output)
        elif states:
            for _ in range(40):
                await FallingEdge(dut.clk)
                assert int(dut.uio_oe.value) & ~auxiliary_mask == 0, "USB outputs drove again after EOP"
            return states, start_ns
    raise AssertionError("USB packet did not start and finish in the expected window")


def usb_host_waveform(packet, *, stuff=True):
    """Make an independent host stimulus from complete packet bytes."""
    bits = []
    for value in packet:
        for index in range(8):
            bits.append((value >> index) & 1)
            if stuff and bits[-6:] == [1] * 6:
                bits.append(0)
    levels = []
    line = 1
    for bit in bits:
        if not bit:
            line ^= 3
        levels.append(line)
    return bits, levels


def usb_bit_boundary_ns(index, drift_ppm, jitter_ns):
    return round(index * 2_000_000_000 / (3 * (1_000_000 + drift_ppm))) + (
        jitter_ns[index % len(jitter_ns)] if index else 0
    )


async def receive_usb_waveform(dut, host, levels, *, phase_ns=0, drift_ppm=0, jitter_ns=(0,)):
    await host.reset()
    dut.uio_in.value = 1
    await host.start(usb_ls_receiver())
    await ClockCycles(dut.clk, 10, rising=False)
    transitions = {}
    previous_level = 1
    for index, level in enumerate(levels):
        if level != previous_level:
            tick, offset = divmod(phase_ns + usb_bit_boundary_ns(index, drift_ppm, jitter_ns), 50)
            transitions[tick] = (offset, level)
            previous_level = level
    line = 1
    previous_strobe = False
    captured, ticks = [], []
    for tick in range(2600):
        await FallingEdge(dut.clk)
        enables = int(dut.uio_oe.value)
        output = int(dut.uio_out.value)
        assert enables & 3 == 0, "USB receive pins must stay released"
        strobe = bool(output & (1 << RX_STROBE))
        if strobe and not previous_strobe:
            captured.append((output >> RX_BIT) & 1)
            ticks.append(tick)
        previous_strobe = strobe
        if output & (1 << RX_DONE):
            assert not strobe
            return captured, ticks, bool(output & (1 << RX_ERROR))
        offset, line = transitions.get(tick, (0, line))
        if offset:
            await Timer(offset, unit="ns")
        dut.uio_in.value = line | (output & (1 << RX_PREVIOUS_J))
    raise AssertionError("USB receiver did not complete")


@cocotb.test()
async def test_usb_low_speed_receive(dut):
    host = LoaderHost(dut)
    # Complete wire bytes include fixed CRC values, independent of the receive decoder.
    for packet, expected, phase_ns in (
        ("80d2", ReceivedPacket("ACK"), 0),
        ("80c30000", ReceivedPacket("DATA0"), 17),
        ("80c33500a61e4b", ReceivedPacket("DATA0", b"\x35\x00\xA6"), 31),
        ("804bfffffffffffffffffe70", ReceivedPacket("DATA1", b"\xFF" * 8), 17),
        ("802d05f9", ReceivedPacket("SETUP", address=5, endpoint=2), 31),
    ):
        bits, levels = usb_host_waveform(bytes.fromhex(packet))
        captured, ticks, error = await receive_usb_waveform(
            dut, host, levels + [0, 0, 1], phase_ns=phase_ns,
            jitter_ns=(0, 25, -25, 15, -10) if phase_ns else (0,),
        )
        assert not error
        assert captured == bits, "On-chip NRZI decode differs from wire bits"
        assert all(10 <= b - a <= 17 for a, b in zip(ticks, ticks[1:]))
        assert decode_usb_bits(captured) == expected


@cocotb.test()
async def test_usb_low_speed_clock_recovery(dut):
    host = LoaderHost(dut)
    payload = b"\xFF" * 8
    bits, levels = usb_host_waveform(bytes.fromhex("804bfffffffffffffffffe70"))
    nominal_packet_ns = usb_bit_boundary_ns(len(bits) - 1, 0, (0,))
    for drift_ppm, jitter in (
        (-15_000, (0, 20, -20, 10, -15)),
        (15_000, (0, -20, 20, -10, 15)),
        (0, (0, 45, -40, 50, -50, -10, 32)),
    ):
        for phase_ns in (0, 17, 34):
            captured, ticks, error = await receive_usb_waveform(
                dut, host, levels + [0, 0, 1], drift_ppm=drift_ppm,
                phase_ns=phase_ns, jitter_ns=jitter,
            )
            assert not error, f"Line framing failed at {drift_ppm} ppm, phase {phase_ns} ns"
            assert captured == bits
            assert decode_usb_bits(captured) == ReceivedPacket("DATA1", payload)
            # An open-loop nominal clock slips by more than a bit over this packet.
            recovered_ns = (ticks[-1] - ticks[0]) * 50
            if drift_ppm:
                assert abs(recovered_ns - nominal_packet_ns) > 650
                assert (recovered_ns < nominal_packet_ns) == (drift_ppm > 0)
            for index, tick in enumerate(ticks):
                boundary = phase_ns + usb_bit_boundary_ns(index, drift_ppm, jitter)
                assert 200 <= tick * 50 - boundary <= 650, (index, tick * 50 - boundary)


@cocotb.test()
async def test_usb_low_speed_receive_errors(dut):
    from pytest import raises

    host = LoaderHost(dut)
    for packet, stuff, expected_error in (
        ("80c33500a61f4b", True, "CRC-16"),
        ("802d05f1", True, "CRC-5"),
        ("804bfffffffffffffffffe70", False, "stuffed zero"),
        ("80c2", True, "PID complement"),
    ):
        bits, levels = usb_host_waveform(bytes.fromhex(packet), stuff=stuff)
        captured, _, error = await receive_usb_waveform(dut, host, levels + [0, 0, 1])
        assert not error and captured == bits
        with raises(ValueError, match=expected_error):
            decode_usb_bits(captured)

    _, levels = usb_host_waveform(bytes.fromhex("80d2"))
    for malformed in (levels + [0, 1], levels[:6] + [3], levels + [1]):
        _, _, error = await receive_usb_waveform(dut, host, malformed)
        assert error, "Expected a receive framing error or timeout"


async def usb_setup_host(dut, host, address, request, token, data, *, drift_ppm=0,
                         phase_ns=0, gap_bits=4):
    await host.reset()
    dut.uio_in.value = 1
    program, reference = usb_ls_setup(address, request)
    await host.start(program, data=reference)
    await ClockCycles(dut.clk, 10, rising=False)

    events = {}
    jitter = (0, 10, -15, 20, -20) if drift_ppm else (0,)
    start = 1000 + phase_ns
    eop_j_ns = None
    for packet in (token, data):
        if packet is None:
            continue
        _, levels = usb_host_waveform(packet)
        previous = None
        for index, level in enumerate(levels + [0, 0, 1]):
            if level != previous:
                at = start + usb_bit_boundary_ns(index, drift_ppm, jitter)
                tick, offset = divmod(at, 50)
                events[tick] = (offset, level, True)
                previous = level
        eop_j_ns = start + usb_bit_boundary_ns(len(levels) + 2, drift_ppm, jitter)
        tick, offset = divmod(start + usb_bit_boundary_ns(len(levels) + 3, drift_ppm, jitter), 50)
        events[tick] = (offset, 1, False)
        start = eop_j_ns + round(gap_bits * 2000 / 3)

    line, host_driving, accepted, fault = 1, False, False, False
    response, turns = [], None
    for tick in range(4400):
        await FallingEdge(dut.clk)
        enables, levels = int(dut.uio_oe.value), int(dut.uio_out.value)
        assert enables & 3 in (0, 3)
        accepted |= bool(levels & (1 << SETUP_TOKEN_OK))
        fault |= bool(levels & (1 << SETUP_ERROR))
        if enables & 3:
            assert not host_driving, "Device and host drove the USB bus together"
            if not response:
                turns = 50 * tick - 25 - eop_j_ns
            response.append(levels & 3)
        elif response:
            break

        offset, line, host_driving = events.get(tick, (0, line, host_driving))
        if offset:
            await Timer(offset, unit="ns")
        bus = levels & 3 if enables & 3 else line
        dut.uio_in.value = bus | (levels & ((1 << SETUP_PREVIOUS_J) | (1 << SETUP_TOKEN_OK)))
    return response, turns, accepted, fault


@cocotb.test()
async def test_usb_low_speed_setup_ack(dut):
    host = LoaderHost(dut)
    for address, request, token, data, drift, phase in (
        (0, "8006000100000800", "802d0010", "80c38006000100000800eb94", 0, 0),
        (0, "8006000100000800", "802d0010", "80c38006000100000800eb94", -15_000, 17),
        (5, "8008000000000100", "802d05d0", "80c380080000000001003fc4", 15_000, 34),
    ):
        response, turnaround_ns, accepted, fault = await usb_setup_host(
            dut, host, address, bytes.fromhex(request), bytes.fromhex(token), bytes.fromhex(data),
            drift_ppm=drift, phase_ns=phase,
        )
        assert accepted and not fault and response, (address, drift, accepted, fault)
        # Measure from the host's SE0-to-J edge to the device's idle-to-K edge.
        assert 2 * 2000 / 3 <= turnaround_ns <= 6.5 * 2000 / 3, turnaround_ns
        assert response[0] == 2
        end = response.index(0)
        assert abs(3 * end - 40 * 16) <= 2
        assert response[end:] == [0] * 27 + [1] * 13
        previous, bits = 1, []
        for index in range(16):
            level = response[(40 * index + 20) // 3]
            bits.append(int(level == previous))
            previous = level
        assert decode_usb_bits(bits) == ReceivedPacket("ACK")
        dut._log.info("SETUP address %d, %d ppm: ACK turnaround %d ns", address, drift, turnaround_ns)


@cocotb.test()
async def test_usb_low_speed_setup_rejects_invalid(dut):
    host = LoaderHost(dut)
    request = bytes.fromhex("8006000100000800")
    token = bytes.fromhex("802d0010")
    data = bytes.fromhex("80c38006000100000800eb94")
    cases = (
        (bytes.fromhex("802d0018"), data, 4, False),  # Bad token CRC.
        (bytes.fromhex("802d05d0"), data, 4, False),  # Correct CRC, wrong address.
        (token, bytes.fromhex("80c38006000100000800eb95"), 4, True),  # Bad data CRC.
        (token, bytes.fromhex("80c38006000200000800af94"), 4, True),  # Different valid request.
        (token, bytes.fromhex("804b8006000100000800eb94"), 4, True),  # DATA1 instead of DATA0.
        (data, None, 4, False),  # DATA0 without a SETUP token.
        (token, data, 25, True),  # DATA0 arrived after the token's response timeout.
    )
    for wire_token, wire_data, gap, token_ok in cases:
        response, _, accepted, fault = await usb_setup_host(
            dut, host, 0, request, wire_token, wire_data, gap_bits=gap,
        )
        assert not response and fault and accepted == token_ok, (wire_token, wire_data, gap)


async def send_descriptor_host_packet(dut, packet, *, drift_ppm=0, inactive_until_eop=0):
    _, symbols = usb_host_waveform(bytes.fromhex(packet))
    events = {}
    last = None
    for index, symbol in enumerate(symbols + [0, 0, 1]):
        if symbol != last:
            tick, offset = divmod(usb_bit_boundary_ns(index, drift_ppm, (0,)), 50)
            events[tick] = (offset, symbol, index == len(symbols) + 2)
            last = symbol

    eop_j = None
    packet_ns = usb_bit_boundary_ns(len(symbols) + 3, drift_ppm, (0,))
    for tick in range((packet_ns + 49) // 50):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) & 3 == 0, "Device drove during the host packet"
        if eop_j is None:
            assert int(dut.uio_out.value) & inactive_until_eop == 0
        if tick in events:
            offset, symbol, is_eop_j = events[tick]
            if offset:
                await Timer(offset, unit="ns")
            dut.uio_in.value = symbol
            if is_eop_j:
                eop_j = get_sim_time(unit="ns")
    assert eop_j is not None
    return eop_j


async def check_usb_control_reply(dut, host_eop, expected, *, extra_feedback=0):
    auxiliary_mask = ((1 << DESCRIPTOR_COMPLETE) | (1 << DESCRIPTOR_ERROR)
                      | (1 << DESCRIPTOR_SHIFT_ZERO) | extra_feedback)
    states, start = await capture_usb_packet(dut, auxiliary_mask=auxiliary_mask)
    turnaround = start - host_eop
    assert 2 * 2000 / 3 <= turnaround <= 6.5 * 2000 / 3, turnaround
    # Extract device bits with an ideal 1.5 Mbit/s host clock and check EOP.
    end = states.index(0)
    bits = []
    previous = 1
    for index in range(120):
        middle = (40 * index + 20) // 3
        if middle >= end:
            break
        symbol = states[middle]
        bits.append(int(symbol == previous))
        previous = symbol
    assert states[end:] == [0] * 27 + [1] * 13
    assert decode_usb_bits(bits) == expected
    dut._log.info("USB control response %s: turnaround %.0f ns", expected.pid, turnaround)


async def descriptor_setup_and_data(dut, host, drift_ppm):
    await host.reset()
    dut.uio_in.value = 1
    program, data = usb_ls_get_descriptor()
    await host.start(program, data=data)
    await ClockCycles(dut.clk, 20, rising=False)
    await send_descriptor_host_packet(dut, "802d0010", drift_ppm=drift_ppm)
    await ClockCycles(dut.clk, 40, rising=False)
    eop = await send_descriptor_host_packet(dut, "80c380060003000004009754", drift_ppm=drift_ppm)
    await check_usb_control_reply(dut, eop, ReceivedPacket("ACK"))

    eop = await send_descriptor_host_packet(dut, "80690010", drift_ppm=drift_ppm)
    await check_usb_control_reply(dut, eop, ReceivedPacket("DATA1", bytes.fromhex("04030904")))
    await send_descriptor_host_packet(dut, "80d2", drift_ppm=drift_ppm)
    await ClockCycles(dut.clk, 40, rising=False)
    await send_descriptor_host_packet(dut, "80e10010", drift_ppm=drift_ppm)
    await ClockCycles(dut.clk, 40, rising=False)


@cocotb.test()
async def test_usb_low_speed_get_descriptor(dut):
    host = LoaderHost(dut)
    for drift_ppm in (-2000, 0, 2000):
        await descriptor_setup_and_data(dut, host, drift_ppm)
        eop = await send_descriptor_host_packet(dut, "804b0000", drift_ppm=drift_ppm)
        await check_usb_control_reply(dut, eop, ReceivedPacket("ACK"))
        assert int(dut.uio_out.value) >> DESCRIPTOR_COMPLETE & 3 == 1


@cocotb.test()
async def test_usb_low_speed_get_descriptor_bad_status(dut):
    host = LoaderHost(dut)
    await descriptor_setup_and_data(dut, host, 0)
    await send_descriptor_host_packet(dut, "804b0001")  # Corrupt the status packet CRC.
    for _ in range(120):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) & 3 == 0, "Bad status packet received a handshake"
    assert int(dut.uio_out.value) & (1 << DESCRIPTOR_ERROR)
    assert not int(dut.uio_out.value) & (1 << DESCRIPTOR_COMPLETE)


async def device_descriptor_setup(dut, host, drift_ppm):
    await host.reset()
    dut.uio_in.value = 1
    program, data = usb_ls_get_device_descriptor()
    assert len(program) == 128 and len(data) == 31
    await host.start(program, data=data)
    await ClockCycles(dut.clk, 20, rising=False)
    await send_descriptor_host_packet(dut, "802d0010", drift_ppm=drift_ppm)
    await ClockCycles(dut.clk, 15, rising=False)
    eop = await send_descriptor_host_packet(dut, "80c38006000100001200e0f4", drift_ppm=drift_ppm)
    await check_usb_control_reply(dut, eop, ReceivedPacket("ACK"))


@cocotb.test()
async def test_usb_low_speed_device_descriptor(dut):
    host = LoaderHost(dut)
    for drift in (-2000, 0, 2000):
        await device_descriptor_setup(dut, host, drift)
        for pid, payload in (
            ("DATA1", "1201000100000008"),
            ("DATA0", "0601000100000008"),
            ("DATA1", "0601"),
        ):
            eop = await send_descriptor_host_packet(dut, "80690010", drift_ppm=drift)
            await check_usb_control_reply(dut, eop, ReceivedPacket(pid, bytes.fromhex(payload)))
            await send_descriptor_host_packet(dut, "80d2", drift_ppm=drift)
            await ClockCycles(dut.clk, 15, rising=False)
            assert int(dut.uio_out.value) & (1 << DESCRIPTOR_COMPLETE) == 0
        await send_descriptor_host_packet(dut, "80e10010", drift_ppm=drift)
        await ClockCycles(dut.clk, 15, rising=False)
        eop = await send_descriptor_host_packet(dut, "804b0000", drift_ppm=drift)
        await check_usb_control_reply(dut, eop, ReceivedPacket("ACK"))
        assert int(dut.uio_out.value) >> DESCRIPTOR_COMPLETE & 3 == 1


@cocotb.test()
async def test_usb_low_speed_device_descriptor_rejects_non_ack(dut):
    host = LoaderHost(dut)
    await device_descriptor_setup(dut, host, 0)
    eop = await send_descriptor_host_packet(dut, "80690010")
    await check_usb_control_reply(dut, eop, ReceivedPacket("DATA1", bytes.fromhex("1201000100000008")))
    await send_descriptor_host_packet(dut, "805a")  # NAK must not advance the scripted toggle.
    await ClockCycles(dut.clk, 20, rising=False)
    await send_descriptor_host_packet(dut, "80690010")
    for _ in range(120):
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) & 3 == 0
    assert int(dut.uio_out.value) & (1 << DESCRIPTOR_ERROR)
    assert int(dut.uio_out.value) & (1 << DESCRIPTOR_COMPLETE) == 0


@cocotb.test()
async def test_usb_low_speed_set_address(dut):
    host = LoaderHost(dut)
    committed = 1 << DESCRIPTOR_COMPLETE

    async def assert_silent():
        for _ in range(100):
            await FallingEdge(dut.clk)
            assert int(dut.uio_oe.value) & 3 == 0

    # Literal wire packets keep CRC generation independent of the upload generator.
    for address, setup_data, new_in, drift in (
        (5, "80c30005050000000000eaa1", "806905d0", -2000),
        (42, "80c300052a0000000000ed3e", "80692a50", 0),
        (5, "80c30005050000000000eaa1", "806905d0", 2000),
    ):
        await host.reset()
        dut.uio_in.value = 1
        program, data = usb_ls_set_address(address)
        assert len(program) <= 128 and len(data) <= 32
        await host.start(program, data=data)
        await ClockCycles(dut.clk, 20, rising=False)

        async def send(packet, *, pending=True):
            return await send_descriptor_host_packet(
                dut, packet, drift_ppm=drift, inactive_until_eop=committed if pending else 0,
            )

        await send("802d0010")  # SETUP to address zero, endpoint zero.
        await ClockCycles(dut.clk, 15, rising=False)
        eop = await send(setup_data)
        await check_usb_control_reply(dut, eop, ReceivedPacket("ACK"))

        await send(new_in)
        await assert_silent()
        assert not int(dut.uio_out.value) & committed
        eop = await send("80690010")
        await check_usb_control_reply(dut, eop, ReceivedPacket("DATA1", b""))
        assert not int(dut.uio_out.value) & committed

        # A lost ACK leaves the pending address disabled and permits another zero-address status.
        await send(new_in)
        await assert_silent()
        assert not int(dut.uio_out.value) & committed
        eop = await send("80690010")
        await check_usb_control_reply(dut, eop, ReceivedPacket("DATA1", b""))
        await send("80d3")  # Corrupt the ACK PID.
        await assert_silent()
        assert not int(dut.uio_out.value) & committed
        eop = await send("80690010")
        await check_usb_control_reply(dut, eop, ReceivedPacket("DATA1", b""))

        await send("80d2")
        await ClockCycles(dut.clk, 15, rising=False)
        assert int(dut.uio_out.value) & committed
        await send("80690010", pending=False)
        await assert_silent()
        for _ in range(2):
            eop = await send(new_in, pending=False)
            await check_usb_control_reply(dut, eop, ReceivedPacket("NAK"))


@cocotb.test()
async def test_usb_low_speed_address_and_descriptor(dut):
    host = LoaderHost(dut)
    complete = 1 << DESCRIPTOR_COMPLETE
    feedback = 1 << COMBINED_SHIFT_ONE

    for drift, probe in ((0, None), (-2000, None), (2000, None), (0, "old_address"), (0, "bad_ack")):
        await host.reset()
        dut.uio_in.value = 1
        program, preload = usb_ls_address_and_descriptor()
        assert (len(program), len(preload)) == (128, 32)
        await host.start(program, data=preload)
        await ClockCycles(dut.clk, 20, rising=False)

        async def send(packet):
            return await send_descriptor_host_packet(dut, packet, drift_ppm=drift)

        async def reply(packet, expected):
            eop = await send(packet)
            await check_usb_control_reply(dut, eop, expected, extra_feedback=feedback)

        await send("802d0010")  # SETUP at the default address.
        await ClockCycles(dut.clk, 15, rising=False)
        await reply("80c30005710000000000e015", ReceivedPacket("ACK"))
        await reply("80690010", ReceivedPacket("DATA1", b""))
        assert not int(dut.uio_out.value) & complete
        await send("80d3" if probe == "bad_ack" else "80d2")
        # The USB host gives the device a 2 ms recovery interval after SET_ADDRESS.
        await Timer(2, unit="ms")

        if probe is not None:
            await send("802d0010" if probe == "old_address" else "802d71d8")
            await ClockCycles(dut.clk, 15, rising=False)
            await send("80c38006000100001200e0f4")
            for _ in range(120):
                await FallingEdge(dut.clk)
                assert int(dut.uio_oe.value) & 3 == 0
            assert not int(dut.uio_out.value) & complete
            continue

        await send("802d71d8")  # SETUP at address 113, with a different token CRC.
        await ClockCycles(dut.clk, 15, rising=False)
        await reply("80c38006000100001200e0f4", ReceivedPacket("ACK"))
        for pid, payload in (
            ("DATA1", "1201000100000008"),
            ("DATA0", "1201000100000008"),
            ("DATA1", "1201"),
        ):
            await reply("806971d8", ReceivedPacket(pid, bytes.fromhex(payload)))
            await send("80d2")
            await ClockCycles(dut.clk, 15, rising=False)
            assert not int(dut.uio_out.value) & complete
        await send("80e171d8")
        await ClockCycles(dut.clk, 15, rising=False)
        await reply("804b0000", ReceivedPacket("ACK"))
        assert int(dut.uio_out.value) & complete
        assert int(dut.uio_oe.value) & 3 == 0


async def run_usb_descriptor_sequence(dut, *, set_configuration=False, get_configuration=False,
                                      get_status=False, get_interface=False, set_interface=False,
                                      get_interface_status=False, get_endpoint_status=False):
    host = LoaderHost(dut)
    complete = 1 << DESCRIPTOR_COMPLETE
    get_interface_status = get_interface_status or get_endpoint_status
    set_interface = set_interface or get_interface_status
    get_interface = get_interface or set_interface
    get_status = get_status or get_interface
    get_configuration = get_configuration or get_status
    set_configuration = set_configuration or get_configuration
    program, preload = usb_ls_address_and_descriptor(
        include_configuration=True, set_configuration=set_configuration, get_configuration=get_configuration,
        get_status=get_status, get_interface=get_interface, set_interface=set_interface,
        get_interface_status=get_interface_status, get_endpoint_status=get_endpoint_status,
    )
    assert 128 < len(program) <= 256 and len(preload) <= 64

    cases = [(0, True), (-2000, True), (2000, True)]
    if set_configuration:
        cases.append((0, False))
    for drift, valid_status_ack in cases:
        await host.reset()
        dut.uio_in.value = 1
        await host.start(program, data=preload)
        await ClockCycles(dut.clk, 20, rising=False)

        async def send(packet, *, inactive_until_eop=0):
            return await send_descriptor_host_packet(
                dut, packet, drift_ppm=drift, inactive_until_eop=inactive_until_eop,
            )

        async def reply(packet, expected):
            eop = await send(packet)
            await check_usb_control_reply(dut, eop, expected, extra_feedback=1 << COMBINED_SHIFT_ONE)

        async def read_status(request, *, final):
            await send("802d71d8")
            await ClockCycles(dut.clk, 15, rising=False)
            await reply(request, ReceivedPacket("ACK"))
            await reply("806971d8", ReceivedPacket("DATA1", b"\x00\x00"))
            assert not int(dut.uio_out.value) & complete
            await send("80d2")
            await ClockCycles(dut.clk, 15, rising=False)
            await send("80e171d8")
            await ClockCycles(dut.clk, 15, rising=False)
            await reply("804b0000", ReceivedPacket("ACK"))
            assert bool(int(dut.uio_out.value) & complete) == final
            assert int(dut.uio_oe.value) & 3 == 0

        await send("802d0010")
        await ClockCycles(dut.clk, 15, rising=False)
        await reply("80c30005710000000000e015", ReceivedPacket("ACK"))
        await reply("80690010", ReceivedPacket("DATA1"))
        assert not int(dut.uio_out.value) & complete
        await send("80d2")
        await Timer(2, unit="ms")

        descriptors = (
            ("80c38006000100001200e0f4", ("1201000100000008", "1201000100000008", "1201")),
            ("80c38006000200001200a4f4", ("0902120001010080", "010904000000ff02",
                                          "0000" if get_interface_status else "1000")),
        )
        for index, (request, chunks) in enumerate(descriptors):
            await send("802d71d8")
            await ClockCycles(dut.clk, 15, rising=False)
            await reply(request, ReceivedPacket("ACK"))
            for pid, chunk in zip(("DATA1", "DATA0", "DATA1"), chunks):
                await reply("806971d8", ReceivedPacket(pid, bytes.fromhex(chunk)))
                await send("80d2")
                # Packed writes trade more cycles between IN tokens for
                # instruction space in the interface-status profile.
                await ClockCycles(dut.clk, 56 if get_interface_status else 40, rising=False)
                assert not int(dut.uio_out.value) & complete
            await send("80e171d8")
            await ClockCycles(dut.clk, 15, rising=False)
            await reply("804b0000", ReceivedPacket("ACK"))
            assert int(dut.uio_oe.value) & 3 == 0
            done = index == len(descriptors) - 1 and not set_configuration
            assert bool(int(dut.uio_out.value) & complete) == done
            await ClockCycles(dut.clk, 40, rising=False)

        if set_configuration:
            await send("802d71d8")
            await ClockCycles(dut.clk, 15, rising=False)
            await reply("80c300090100000000002725", ReceivedPacket("ACK"))
            assert not int(dut.uio_out.value) & complete
            await reply("806971d8", ReceivedPacket("DATA1", b""))
            assert not int(dut.uio_out.value) & complete
            await send("80d2" if valid_status_ack else "80d3", inactive_until_eop=complete)
            await ClockCycles(dut.clk, 15, rising=False)
            assert bool(int(dut.uio_out.value) & complete) == (valid_status_ack and not get_configuration)
            assert int(dut.uio_oe.value) & 3 == 0

        if get_configuration:
            await send("802d71d8")
            await ClockCycles(dut.clk, 15, rising=False)
            if not valid_status_ack:
                await send("80c380080000000001003fc4")
                for _ in range(120):
                    await FallingEdge(dut.clk)
                    assert int(dut.uio_oe.value) & 3 == 0
                assert not int(dut.uio_out.value) & complete
                continue
            await reply("80c380080000000001003fc4", ReceivedPacket("ACK"))
            await reply("806971d8", ReceivedPacket("DATA1", b"\x01"))
            assert not int(dut.uio_out.value) & complete
            await send("80d2")
            await ClockCycles(dut.clk, 15, rising=False)
            await send("80e171d8")
            await ClockCycles(dut.clk, 15, rising=False)
            await reply("804b0000", ReceivedPacket("ACK"))
            assert bool(int(dut.uio_out.value) & complete) == (not get_status)
            assert int(dut.uio_oe.value) & 3 == 0

        if get_status:
            await read_status("80c38000000000000200b6f4", final=not get_interface)

        if get_interface:
            async def read_interface(*, final):
                await send("802d71d8")
                await ClockCycles(dut.clk, 15, rising=False)
                await reply("80c3810a000000000100ddc8", ReceivedPacket("ACK"))
                await reply("806971d8", ReceivedPacket("DATA1", b"\x00"))
                assert not int(dut.uio_out.value) & complete
                await send("80d2")
                await ClockCycles(dut.clk, 15, rising=False)
                await send("80e171d8")
                await ClockCycles(dut.clk, 15, rising=False)
                await reply("804b0000", ReceivedPacket("ACK"))
                assert bool(int(dut.uio_out.value) & complete) == final
                assert int(dut.uio_oe.value) & 3 == 0

            await read_interface(final=not set_interface)
        if set_interface:
            # Give the sequencer time to replace the spent SETUP template
            # between independent control transfers.
            await ClockCycles(dut.clk, 8, rising=False)
            await send("802d71d8")
            await ClockCycles(dut.clk, 15, rising=False)
            await reply("80c3010b000000000000c4f8", ReceivedPacket("ACK"))
            await reply("806971d8", ReceivedPacket("DATA1", b""))
            await send("80d2", inactive_until_eop=complete)
            await ClockCycles(dut.clk, 15, rising=False)
            assert not int(dut.uio_out.value) & complete
            assert int(dut.uio_oe.value) & 3 == 0
            await read_interface(final=not get_interface_status)

        if get_interface_status:
            await ClockCycles(dut.clk, 8, rising=False)
            await read_status("80c381000000000002007738", final=not get_endpoint_status)

        if get_endpoint_status:
            await read_status("80c38200000000000200372d", final=True)


@cocotb.test()
async def test_usb_low_speed_address_and_both_descriptors(dut):
    await run_usb_descriptor_sequence(dut)


@cocotb.test()
async def test_usb_low_speed_set_configuration(dut):
    await run_usb_descriptor_sequence(dut, set_configuration=True)


@cocotb.test()
async def test_usb_low_speed_get_configuration(dut):
    await run_usb_descriptor_sequence(dut, get_configuration=True)


@cocotb.test()
async def test_usb_low_speed_get_status(dut):
    await run_usb_descriptor_sequence(dut, get_status=True)


@cocotb.test()
async def test_usb_low_speed_get_interface(dut):
    await run_usb_descriptor_sequence(dut, get_interface=True)


@cocotb.test()
async def test_usb_low_speed_set_interface(dut):
    await run_usb_descriptor_sequence(dut, set_interface=True)


@cocotb.test()
async def test_usb_low_speed_get_interface_status(dut):
    await run_usb_descriptor_sequence(dut, get_interface_status=True)


@cocotb.test()
async def test_usb_low_speed_get_endpoint_status(dut):
    await run_usb_descriptor_sequence(dut, get_endpoint_status=True)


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
    for header in ((0, 0, 6), (1, 8)):  # Unsupported version and oversized legacy frame.
        await host.reset()
        for nibble in [*header, *upload_nibbles([drive(1, 4)])]:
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
async def test_extended_loader_and_high_addresses(dut):
    host = LoaderHost(dut)
    await host.reset()
    program = [HALT] * 256
    program[0] = call(128)
    program[1] = jump(255)
    program[128:137] = [
        data_seek(63), data_read(), branch_eq(0xA5, 132), HALT,
        branch_data_end(134), HALT, data_read(), branch_eq(0, 137), HALT,
    ]
    program[137] = 0xA40000
    program[255] = drive(1, 1)
    await host.start(program, data=bytes(63) + b"\xA5")
    await ClockCycles(dut.clk, 24, rising=False)
    assert int(dut.uio_out.value) == 1
    assert int(dut.uio_oe.value) == 1

    await host.reset()
    for nibble in [0, 0, 1, 0, 0, 1, 4, *upload_nibbles([drive(1, 1)])]:
        await host.send(nibble)
    await ClockCycles(dut.clk, 5, rising=False)
    assert int(dut.uio_oe.value) == 0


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


async def run_spi_peripheral(dut, mode, reply, *, half_bit=HALF_BIT_CLOCKS, half_period_ps=None,
                             continuous=False, lsb_first=False, drive_miso=None):
    """Drive MISO on the shift edge and capture MOSI on the sample edge."""
    idle, sample_level = [(0, 1), (0, 0), (1, 0), (1, 1)][mode]
    bit_order = range(8) if lsb_first else range(7, -1, -1)
    bits = [(byte >> bit) & 1 for byte in reply for bit in bit_order]
    received = []
    previous_sck = idle
    selected_at = last_edge = None
    last_edge_ps = None
    deselected = False
    edge_count = 0
    if drive_miso is None:
        def drive_miso(bit):
            dut.uio_in.value = bit << MISO

    for tick in range(20 * half_bit * len(reply) + 3 * half_bit):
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
                    drive_miso(bits[0])
            if sck != previous_sck:
                edge_ps = int(get_sim_time(unit="ps"))
                edge_count += 1
                if last_edge is None:
                    assert tick - selected_at >= half_bit
                elif not continuous and sck != idle and len(received) and len(received) % 8 == 0:
                    assert tick - last_edge >= half_bit  # Byte bookkeeping can extend idle.
                else:
                    assert tick - last_edge == half_bit
                    if half_period_ps is not None:
                        assert abs(edge_ps - last_edge_ps - half_period_ps) <= half_period_ps // 10_000
                last_edge = tick
                last_edge_ps = edge_ps
                if sck == sample_level:
                    assert enables & (1 << MOSI)
                    received.append((levels >> MOSI) & 1)
                elif len(received) < len(bits):
                    drive_miso(bits[len(received)])
        elif selected_at is not None and not deselected:
            assert sck == idle
            assert edge_count == 2 * len(bits)
            assert len(received) == len(bits)
            deselected = True

        previous_sck = sck
        if enables & (1 << MATCH):
            assert deselected and not active
            sent = bytes(sum(bit << shift for bit, shift in zip(received[start:start + 8], bit_order))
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
async def test_spi_buffered_60mhz(dut):
    # The testbench has 1 ps resolution and a clock uses equal half cycles.
    host = LoaderHost(dut, clock_ps=16_666)
    tx, reply = b"\x96\x00\xA7", b"\x35\xFF\xC2"
    half_bit = 60_000_000 // (2 * SPI_HZ)
    for mode in range(4):
        await host.reset()
        program, data = spi_packet(tx, reply, mode=mode, core_mhz=60)
        await host.start(program, data=data)
        assert await run_spi_peripheral(
            dut, mode, reply, half_bit=half_bit, half_period_ps=1_000_000_000_000 // (2 * SPI_HZ),
        ) == (tx, True)


@cocotb.test()
async def test_hardware_spi_burst_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    tx, expected = b"\x96\x00\xA7", b"\x35\xFF\xC2"
    cases = [(mode, lsb_first, expected) for mode in range(4) for lsb_first in (False, True)]
    cases.append((3, True, expected[:-1] + b"\xC3"))
    for mode, lsb_first, reply in cases:
        await host.reset()
        program, data = spi_burst_packet(tx, expected, mode=mode, bus_hz=2_500_000,
                                         start=61, lsb_first=lsb_first)
        await host.start(program, data=data, extended=True)
        assert await run_spi_peripheral(
            dut, mode, reply, half_bit=12, half_period_ps=200_000,
            continuous=True, lsb_first=lsb_first,
        ) == (tx, reply == expected)


@cocotb.test()
async def test_hardware_external_clock_burst(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    clock, tx_pin, rx_pin, done = (1 << pin for pin in (6, 2, 4, 7))
    tx, reply = b"\x96\x01", b"\x35\xA2"

    for mode in range(4):
        for lsb_first in (False, True):
            idle, phase = mode >> 1, mode & 1
            order = range(8) if lsb_first else range(7, -1, -1)
            sent_bits = [(byte >> bit) & 1 for byte in tx for bit in order]
            reply_bits = [(byte >> bit) & 1 for byte in reply for bit in order]
            program = Assembler()
            program.emit(data_seek(62), *configure_burst(
                None, clock=6, tx=2, rx=4, idle_high=bool(idle),
                sample_trailing=bool(phase), lsb_first=lsb_first),
                burst_transfer(2, external_clock=True))
            program.target(branch_eq, "readback", 0)
            program.emit(HALT)
            program.label("readback")
            for index, byte in enumerate(reply):
                program.emit(data_read())
                program.target(branch_eq, f"received_{index}", byte)
                program.emit(HALT)
                program.label(f"received_{index}")
            program.emit(drive(1, 1, pin=7), HALT)

            await host.reset()
            dut.uio_in.value = idle * clock
            await host.start(program.assemble(), data=bytes(62) + tx, extended=True)
            await ClockCycles(dut.clk, 12, rising=False)
            assert int(dut.uio_oe.value) == tx_pin

            for index, (sent, received) in enumerate(zip(sent_bits, reply_bits)):
                dut.uio_in.value = idle * clock | received * rx_pin
                await ClockCycles(dut.clk, 3, rising=False)
                for half in (0, 1):
                    if half == phase:
                        assert bool(int(dut.uio_out.value) & tx_pin) == sent
                    # Offset the external edge from the core clock with RX stable.
                    await Timer(3, unit="ns")
                    dut.uio_in.value = (idle ^ (half == 0)) * clock | received * rx_pin
                    await ClockCycles(dut.clk, 6 + index % 5, rising=False)
                    if index != len(sent_bits) - 1 or half == 0:
                        assert int(dut.uio_oe.value) == tx_pin
                if index == 7:
                    held = int(dut.uio_out.value)
                    await ClockCycles(dut.clk, 100, rising=False)
                    assert int(dut.uio_oe.value) == tx_pin
                    assert int(dut.uio_out.value) == held

            await ClockCycles(dut.clk, 20, rising=False)
            assert int(dut.uio_oe.value) == done
            assert int(dut.uio_out.value) == done, "External burst RX data did not match"

    await host.reset()
    dut.uio_in.value = clock
    await host.start([
        *configure_burst(None, clock=6, tx=2, rx=4, idle_high=True),
        burst_transfer(1, external_clock=True), drive(1, 1, pin=7), HALT,
    ], data=b"\x80", extended=True)
    await ClockCycles(dut.clk, 10, rising=False)
    dut.uio_in.value = 0
    await ClockCycles(dut.clk, 6, rising=False)
    await host.reset()
    dut.uio_in.value = clock
    await ClockCycles(dut.clk, 12, rising=False)
    assert int(dut.uio_oe.value) == 0


@cocotb.test()
async def test_hardware_timed_serial_burst_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    pin = 6
    mask = 1 << pin
    data = b"\x52\xA6"
    period = 40
    program = [drive(1, 8, pin), *configure_burst(period, tx=pin),
               burst_transfer(len(data), timed_tx=True), HALT]

    async def start_burst():
        await host.reset()
        await host.start(program, data=data, extended=True)
        seen_idle = False
        for _ in range(32):
            await FallingEdge(dut.clk)
            enables = int(dut.uio_oe.value)
            assert enables in (0, mask)
            if enables:
                if int(dut.uio_out.value) & mask:
                    seen_idle = True
                elif seen_idle:
                    return
        raise AssertionError("Timed serial burst never started")

    await start_burst()
    for byte in data:
        for index in range(7, -1, -1):
            started_ps = int(get_sim_time(unit="ps"))
            expected = (byte >> index) & 1
            for _ in range(period):
                assert int(dut.uio_oe.value) == mask
                assert int(bool(int(dut.uio_out.value) & mask)) == expected
                await FallingEdge(dut.clk)
            assert abs(int(get_sim_time(unit="ps")) - started_ps - 666_667) < 40
    assert int(dut.uio_out.value) & mask, "Timed output did not restore the software idle"

    await start_burst()
    await ClockCycles(dut.clk, period + 4, rising=False)
    await host.reset()
    await ClockCycles(dut.clk, 2 * period, rising=False)
    assert int(dut.uio_oe.value) == 0, "Burst resumed after reset"


def decode_can_frame(wire, *, ack=1):
    """Decode wire bits independently of the upload generator, including the CRC."""
    position = 0
    previous, run = None, 0
    decoded = []
    protected_length = 19  # Decode the header before determining the DLC.
    while len(decoded) < protected_length:
        bit = wire[position]
        position += 1
        decoded.append(bit)
        run = run + 1 if bit == previous else 1
        previous = bit
        if run == 5:
            previous = wire[position]
            position += 1
            assert previous != bit, "Missing complementary stuff bit"
            run = 1
        if len(decoded) == 19:
            dlc = int("".join(map(str, decoded[15:19])), 2)
            assert dlc <= 8
            protected_length = 19 + 8 * dlc + 15

    # Polynomial long division checks the transmitted CRC and data together.
    # Include the implicit x^15 coefficient in the divisor.
    remainder = int("".join(map(str, decoded)), 2)
    while remainder.bit_length() > 15:
        remainder ^= 0xC599 << (remainder.bit_length() - 16)
    assert remainder == 0, "CAN CRC-15 remainder is nonzero"
    assert decoded[0] == 0 and decoded[12:15] == [0, 0, 0]
    identifier = int("".join(map(str, decoded[1:12])), 2)
    payload = bytes(int("".join(map(str, decoded[index:index + 8])), 2)
                    for index in range(19, protected_length - 15, 8))
    # TXD has a recessive ACK slot. A bus capture can contain a dominant ACK.
    # The other trailing bits plus intermission and padding are recessive.
    frame_length = position + 13
    assert len(wire) == (frame_length + 7) // 8 * 8
    assert wire[position:position + 2] == [1, ack]
    assert all(wire[position + 2:]), "Dominant bit in the fixed-form trailer"
    return identifier, payload, frame_length, position - protected_length


async def check_can_tx(dut, host, identifier, payload, bitrate, bit_clocks, *, encoded=False):
    tx_mask = 1 << CAN_TX
    done_mask = 1 << CAN_DONE
    transmit = can_transmit_encoded if encoded else can_transmit
    words, data = transmit(identifier, payload, bitrate=bitrate)
    assert len(words) <= 256 and len(data) <= 64
    await host.reset()
    dut.uio_in.value = (1 << CAN_RX) | ((1 << CAN_ONE) if encoded else 0)
    await host.start(words, data=data, extended=True)

    # Observe a complete recessive idle before the first dominant SOF.
    idle_clocks = 0
    feedback_seen = False
    for _ in range(12 * bit_clocks + (25_000 if encoded else 0)):
        pins = int(dut.uio_oe.value)
        if encoded and pins == tx_mask | CAN_CRC_FEEDBACK:
            feedback_seen = True
            assert int(dut.uio_out.value) & CAN_CRC_FEEDBACK == 1 << CAN_ONE
        else:
            assert pins in (0, tx_mask)
        if pins:
            if not (int(dut.uio_out.value) & tx_mask):
                break
            idle_clocks += 1
        await FallingEdge(dut.clk)
    else:
        raise AssertionError("CAN SOF did not start")
    assert idle_clocks >= 11 * bit_clocks
    assert feedback_seen == encoded

    start_ps = int(get_sim_time(unit="ps"))
    wire = []
    for _ in range((CAPTURE_BYTES if encoded else len(data)) * 8):
        bit = int(bool(int(dut.uio_out.value) & tx_mask))
        wire.append(bit)
        for _ in range(bit_clocks):
            assert int(dut.uio_oe.value) == tx_mask
            assert int(bool(int(dut.uio_out.value) & tx_mask)) == bit, "TXD changed inside a CAN bit"
            await FallingEdge(dut.clk)
    duration_ps = int(get_sim_time(unit="ps")) - start_ps
    assert duration_ps == len(wire) * bit_clocks * 16_666
    if encoded:
        expected = standard_frame_bits(identifier, payload)
        assert wire == expected + [1] * (len(wire) - len(expected))
        wire = wire[:(len(expected) + 7) // 8 * 8]
    received_id, received_payload, frame_bits, stuff_count = decode_can_frame(wire)
    assert (received_id, received_payload) == (identifier, payload)

    # DONE follows the whole-byte timed burst and TXD holds recessive.
    for _ in range(4):
        assert int(dut.uio_out.value) & tx_mask
        assert int(dut.uio_oe.value) in (tx_mask, tx_mask | done_mask)
        if int(dut.uio_out.value) & done_mask:
            assert int(dut.uio_oe.value) == tx_mask | done_mask
            break
        await FallingEdge(dut.clk)
    else:
        raise AssertionError("CAN TX did not complete")
    await ClockCycles(dut.clk, bit_clocks * 3, rising=False)
    assert int(dut.uio_out.value) & (tx_mask | done_mask) == tx_mask | done_mask
    assert int(dut.uio_oe.value) == tx_mask | done_mask
    dut._log.info(
        "CAN %d bps ID %#05x DLC %d: %d bits incl. intermission, %d stuff bits, "
        "%d buffer bytes, %d clocks/bit", bitrate, identifier, len(payload),
        frame_bits, stuff_count, len(data), bit_clocks,
    )


async def can_tx_fixtures(dut, bitrate, bit_clocks):
    host = LoaderHost(dut, clock_ps=16_666)
    rng = Random(0xCA11)
    fixtures = [
        (0, b""),
        (0x009, b""),  # CRC ending in five zeros, requiring a final stuff bit.
        (0x7FF, bytes([0xFF]) * 8),
        (0, bytes(8)),
        (0x078, bytes([0x3C]) * 8),  # 17-byte packed buffer boundary.
        (0x123, b"\x55\xAA"),
    ]
    fixtures.extend((rng.randrange(0x800), rng.randbytes(length)) for length in range(1, 9))
    for identifier, payload in fixtures:
        await check_can_tx(dut, host, identifier, payload, bitrate, bit_clocks)


@cocotb.test()
async def test_can_standard_tx_500kbps(dut):
    await can_tx_fixtures(dut, 500_000, 120)


@cocotb.test()
async def test_can_standard_tx_1mbps(dut):
    await can_tx_fixtures(dut, 1_000_000, 60)


async def can_wait_ready(dut, bit_clocks):
    ready = 1 << CAN_READY
    done = 1 << CAN_DONE
    for _ in range(12 * bit_clocks):
        assert not int(dut.uio_out.value) & done
        if int(dut.uio_out.value) & ready:
            assert int(dut.uio_oe.value) & ready
            return
        await FallingEdge(dut.clk)
    raise AssertionError("CAN receiver did not qualify idle")


async def can_send_wire(dut, wire, bit_ps, phase_ps, ppm, jitter_ps, *, feedback=0):
    """Drive an asynchronous RXD stream with deterministic edge jitter."""
    rng = Random(0xCA12)
    period_ps = bit_ps * (1_000_000 + ppm) // 1_000_000
    await Timer(phase_ps, unit="ps")
    previous_offset = 0
    for bit in wire:
        dut.uio_in.value = (bit << CAN_RX) | feedback
        offset = rng.randint(-jitter_ps, jitter_ps)
        await Timer(period_ps + offset - previous_offset, unit="ps")
        previous_offset = offset
    dut.uio_in.value = (1 << CAN_RX) | feedback


async def can_read_capture(dut, bit_clocks, *, checked=False):
    tx = 1 << CAN_TX
    ready = 1 << CAN_READY
    done = 1 << CAN_DONE
    readback = 1 << CAN_READBACK
    enables = tx | ready | done | readback
    if checked:
        enables |= 1 << CAN_VALID
    active_enables = enables | CAN_CRC_FEEDBACK if checked else enables
    timeout_clocks = 140 * bit_clocks + (25_000 if checked else 0)
    while not int(dut.uio_out.value) & done:
        await with_timeout(dut.uio_out.value_change, timeout_clocks * 16_666, "ps")
        await FallingEdge(dut.clk)
        assert int(dut.uio_oe.value) in (enables, active_enables), "CAN RX drove an input or unused pin"
        assert int(dut.uio_out.value) & tx, "Passive receiver drove dominant TXD"
        if checked and int(dut.uio_oe.value) == active_enables:
            assert int(dut.uio_out.value) & CAN_CRC_FEEDBACK == 1 << CAN_ONE
    done_ps = int(get_sim_time(unit="ps"))
    assert not int(dut.uio_out.value) & ready
    # The first readback bit begins at the next core clock after DONE.
    if checked:
        await ClockCycles(dut.clk, 2, rising=False)
    else:
        await FallingEdge(dut.clk)
    bits = []
    for _ in range((RX_RESULT_BYTES if checked else CAPTURE_BYTES) * 8):
        bit = int(bool(int(dut.uio_out.value) & readback))
        bits.append(bit)
        for _ in range(READBACK_CLOCKS):
            assert int(dut.uio_oe.value) == enables
            assert int(dut.uio_out.value) & (tx | done) == tx | done
            assert int(bool(int(dut.uio_out.value) & readback)) == bit
            await FallingEdge(dut.clk)
    assert int(dut.uio_out.value) & readback
    return bits, done_ps


async def can_rx_fixtures(dut, bitrate, bit_clocks):
    host = LoaderHost(dut, clock_ps=16_666)
    bit_ps = bit_clocks * 16_666
    rx = 1 << CAN_RX
    ready = 1 << CAN_READY
    done = 1 << CAN_DONE
    words, data = can_receive(bitrate=bitrate)
    assert len(words) <= 256 and not data

    rng = Random(0xCA13)
    fixtures = [
        (0, b"", 0, 0, 1),
        (0x009, b"", 0, 0, 0),  # Final stuff bit, acknowledged on the bus.
        (0x123, b"\x55\xAA", 0, 0, 0),
        (0x078, bytes([0x3C]) * 8, -2000, 20_000, 0),
        (0x7FF, bytes([0xFF]) * 8, 2000, 20_000, 1),
        (0, bytes(8), 0, 20_000, 0),
    ]
    fixtures.extend((rng.randrange(0x800), rng.randbytes(length), 0, 0, length & 1)
                    for length in range(1, 9))
    for index, (identifier, payload, ppm, jitter, ack) in enumerate(fixtures):
        dut.uio_in.value = 0
        await host.reset()
        await host.start(words, data=data, extended=True)
        if index == 0:
            # Neither a stuck-dominant bus nor a short recessive gap arms RX.
            await Timer(13 * bit_ps, unit="ps")
            assert not int(dut.uio_out.value) & (ready | done)
            dut.uio_in.value = rx
            await Timer(8 * bit_ps, unit="ps")
            assert not int(dut.uio_out.value) & (ready | done)
            dut.uio_in.value = 0
            await Timer(bit_ps, unit="ps")
        dut.uio_in.value = rx
        await Timer(10 * bit_ps, unit="ps")
        assert not int(dut.uio_out.value) & (ready | done)
        await can_wait_ready(dut, bit_clocks)

        if index == 0:
            # A narrow dominant spike after READY must rearm without capturing.
            dut.uio_in.value = 0
            await Timer(2 * 16_666, unit="ps")
            dut.uio_in.value = rx
            await Timer(bit_ps, unit="ps")
            assert not int(dut.uio_out.value) & (ready | done)
            await can_wait_ready(dut, bit_clocks)

        wire = standard_frame_bits(identifier, payload)
        wire[-12] = ack
        # A short first frame can be followed immediately after intermission
        # by another SOF. The raw window contains its prefix as well.
        incoming = wire
        if index == 0:
            incoming = wire + standard_frame_bits(0x321, bytes(range(8)))
            incoming = incoming[:CAPTURE_BYTES * 8]
        expected = incoming + [1] * (CAPTURE_BYTES * 8 - len(incoming))
        phase = (1, 4_167, 8_331, 12_499)[index % 4]
        sof_ps = int(get_sim_time(unit="ps")) + phase
        sender = cocotb.start_soon(can_send_wire(dut, incoming, bit_ps, phase, ppm, jitter))
        captured, done_ps = await can_read_capture(dut, bit_clocks)
        await sender
        assert captured == expected, f"Wrong raw CAN capture for ID {identifier:#x}"
        first_frame = captured[:len(wire)] + [1] * (-len(wire) % 8)
        assert decode_can_frame(first_frame, ack=ack)[:2] == (identifier, payload)
        packed = bytes(int("".join(map(str, captured[i:i + 8])), 2)
                       for i in range(0, len(captured), 8))
        assert decode_capture(packed) == (identifier, payload, ack == 0)
        assert 135 * bit_ps < done_ps - sof_ps < 137 * bit_ps
        dut._log.info(
            "CAN RX %d bps ID %#05x DLC %d, %d ppm, jitter +/- %d ps, ACK %d: "
            "%d bits captured in %.3f bit periods", bitrate, identifier,
            len(payload), ppm, jitter, ack, len(captured), (done_ps - sof_ps) / bit_ps,
        )

    # An artificial bit stream places the correct levels only within a
    # 55–72% sampling aperture, proving the fixed cadence across 136 bits.
    await host.reset()
    dut.uio_in.value = rx
    await host.start(words, data=data, extended=True)
    await can_wait_ready(dut, bit_clocks)
    pattern = [0] + [rng.getrandbits(1) for _ in range(CAPTURE_BYTES * 8 - 1)]

    async def drive_aperture():
        await Timer(4_167, unit="ps")
        dut.uio_in.value = 0
        await Timer(bit_ps, unit="ps")
        for bit in pattern[1:]:
            dut.uio_in.value = (bit ^ 1) << CAN_RX
            await Timer(bit_ps * 55 // 100, unit="ps")
            dut.uio_in.value = bit << CAN_RX
            await Timer(bit_ps * 72 // 100 - bit_ps * 55 // 100, unit="ps")
            dut.uio_in.value = (bit ^ 1) << CAN_RX
            await Timer(bit_ps - bit_ps * 72 // 100, unit="ps")
        dut.uio_in.value = rx

    sender = cocotb.start_soon(drive_aperture())
    captured, _ = await can_read_capture(dut, bit_clocks)
    await sender
    assert captured == pattern, "CAN sampling point escaped the aperture"


@cocotb.test()
async def test_can_standard_rx_500kbps(dut):
    await can_rx_fixtures(dut, 500_000, 120)


@cocotb.test()
async def test_can_standard_rx_1mbps(dut):
    await can_rx_fixtures(dut, 1_000_000, 60)


def can_protected_fixture(identifier, payload):
    """Build the unstuffed fixture using polynomial division for its CRC."""
    body = f"0{identifier:011b}000{len(payload):04b}" + "".join(f"{byte:08b}" for byte in payload)
    remainder = int(body, 2) << 15
    while remainder.bit_length() > 15:
        remainder ^= 0xC599 << (remainder.bit_length() - 16)
    return [int(bit) for bit in body + f"{remainder:015b}"]


async def check_can_checked_rx(dut, host, bitrate, bit_clocks, wire, expected_status,
                               *, protected=None, ppm=0, jitter_ps=0):
    feedback = 1 << CAN_ONE
    bit_ps = bit_clocks * 16_666
    words, data = can_receive_checked(bitrate=bitrate)
    assert len(words) <= 256 and len(data) <= 64
    await host.reset()
    dut.uio_in.value = (1 << CAN_RX) | feedback
    await host.start(words, data=data, extended=True)
    await can_wait_ready(dut, bit_clocks)
    sof_ps = int(get_sim_time(unit="ps")) + 4_167
    sender = cocotb.start_soon(can_send_wire(dut, wire, bit_ps, 4_167, ppm, jitter_ps,
                                              feedback=feedback))
    bits, done_ps = await can_read_capture(dut, bit_clocks, checked=True)
    await sender
    result = bytes(int("".join(map(str, bits[index:index + 8])), 2)
                   for index in range(0, len(bits), 8))
    assert result[0] == expected_status, f"CAN on-chip result {result.hex()} expected status {expected_status}"
    assert bool(int(dut.uio_out.value) & (1 << CAN_VALID)) == (expected_status == 0)
    assert not int(dut.uio_oe.value) & CAN_CRC_FEEDBACK
    if protected is not None:
        packed = [0] * 5 + protected + [0]
        expected = bytes(int("".join(map(str, packed[index:index + 8])), 2)
                         for index in range(0, len(packed), 8))
        assert result[1:1 + len(expected)] == expected
        assert not any(result[1 + len(expected):]), "Unused decoded bytes must remain zero"
    dut._log.info("CAN checked RX %d bps status %d, %d wire bits, DONE %.2f us after SOF",
                  bitrate, expected_status, len(wire), (done_ps - sof_ps) / 1_000_000)


async def can_encoded_fixtures(dut, bitrate, bit_clocks):
    host = LoaderHost(dut, clock_ps=16_666)
    rng = Random(0xCA15)
    valid = [(0, b""), (0x009, b""), (0x078, b"\x3C" * 8),
             (0x7FF, b"\xFF" * 8), (0, bytes(8))]
    valid.extend((rng.randrange(0x800), rng.randbytes(length)) for length in range(1, 9))
    for index, (identifier, payload) in enumerate(valid):
        await check_can_tx(dut, host, identifier, payload, bitrate, bit_clocks, encoded=True)
        protected = can_protected_fixture(identifier, payload)
        wire = can_stuff_bits(protected) + [1] * 13
        wire[-12] = index & 1
        ppm = (-2000, 2000)[index % 2] if len(payload) == 8 else 0
        await check_can_checked_rx(dut, host, bitrate, bit_clocks, wire, 0,
                                   protected=protected, ppm=ppm, jitter_ps=20_000 if ppm else 0)

    # Each corruption preserves the other protocol fields where applicable.
    protected = can_protected_fixture(0x123, b"\x55\xAA")
    bad_crc = protected.copy()
    bad_crc[-1] ^= 1
    bad_data = protected.copy()
    bad_data[19] ^= 1
    bad_stuff = standard_frame_bits(0, b"")
    assert bad_stuff[5] == 1
    bad_stuff[5] = 0
    final_stuff = standard_frame_bits(0x009, b"")
    assert final_stuff[-14] == 1
    final_stuff[-14] = 0
    bad_delimiter = standard_frame_bits(0x123, b"\x55\xAA")
    bad_delimiter[-13] = 0
    bad_eof = standard_frame_bits(0x123, b"\x55\xAA")
    bad_eof[-4] = 0
    invalid_dlc = protected.copy()
    invalid_dlc[15:19] = [1, 0, 0, 1]
    for wire, status in (
        (can_stuff_bits(bad_crc) + [1] * 13, 2),
        (can_stuff_bits(bad_data) + [1] * 13, 2),
        (bad_stuff, 1),
        (final_stuff, 1),
        (bad_delimiter, 3),
        (bad_eof, 3),
        (can_stuff_bits(invalid_dlc) + [1] * 13, 3),
    ):
        await check_can_checked_rx(dut, host, bitrate, bit_clocks, wire, status)


@cocotb.test()
async def test_can_encoded_500kbps(dut):
    await can_encoded_fixtures(dut, 500_000, 120)


@cocotb.test()
async def test_can_encoded_1mbps(dut):
    await can_encoded_fixtures(dut, 1_000_000, 60)


async def can_active_tx_cases(dut, bitrate, period):
    host = LoaderHost(dut, clock_ps=16_666)
    tx, done, lost, error, valid = (1 << pin for pin in
                                   (CAN_TX, CAN_DONE, CAN_ARB_LOST, CAN_ERROR, CAN_VALID))
    identifier, payload = 0x523, b"\x55\xAA"
    wire = standard_frame_bits(identifier, payload)
    ack_index = len(wire) - 12
    first_data_one = next(index for index in range(20, ack_index - 1) if wire[index])
    for case, forced_index in (("success", ack_index), ("lost", 1),
                               ("bit_error", first_data_one), ("ack_error", None)):
        words, data = can_transmit_active(identifier, payload, bitrate=bitrate)
        await host.reset()
        dut.uio_in.value = 1 << CAN_RX
        await host.start(words, data=data, extended=True)
        for _ in range(12 * period):
            if int(dut.uio_oe.value) & tx and not int(dut.uio_out.value) & tx:
                break
            await FallingEdge(dut.clk)
        else:
            raise AssertionError("Active CAN transmitter did not start")
        stop = forced_index if case in ("lost", "bit_error") else ack_index if case == "ack_error" else len(wire) - 1
        for index in range(stop + 1):
            bit = wire[index]
            external = 0 if index == forced_index else 1
            for _ in range(period):
                assert bool(int(dut.uio_out.value) & tx) == bool(bit)
                dut.uio_in.value = (bit & external) << CAN_RX
                await FallingEdge(dut.clk)
        if case == "lost":
            assert int(dut.uio_out.value) & (done | lost | error | valid) == done | lost
            # A lower-ID peer wins arbitration and finishes its own frame.
            winner = standard_frame_bits(0x123, b"\x12")
            for bit in winner[stop + 1:]:
                dut.uio_in.value = bit << CAN_RX
                for _ in range(period):
                    assert int(dut.uio_out.value) & tx
                    await FallingEdge(dut.clk)
        elif case in ("bit_error", "ack_error"):
            for expected, clocks in ((0, 6 * period), (1, 11 * period)):
                for _ in range(clocks):
                    assert bool(int(dut.uio_out.value) & tx) == bool(expected)
                    dut.uio_in.value = expected << CAN_RX
                    await FallingEdge(dut.clk)
            await ClockCycles(dut.clk, 2, rising=False)
            assert int(dut.uio_out.value) & (done | lost | error | valid) == done | error
        else:
            await ClockCycles(dut.clk, 2, rising=False)
            assert int(dut.uio_out.value) & (done | lost | error | valid) == done | valid
        dut._log.info("CAN active TX %d bps %s passed", bitrate, case)


@cocotb.test()
async def test_can_active_tx_500kbps(dut):
    await can_active_tx_cases(dut, 500_000, 120)


@cocotb.test()
async def test_can_active_tx_1mbps(dut):
    await can_active_tx_cases(dut, 1_000_000, 60)


async def can_live_rx_case(dut, host, wire, *, bitrate, period, expected, edge_index=None,
                           phase_ps=4_167, ppm=0, jitter_ps=0, late_error_index=None):
    bit_ps = period * 16_666
    feedback = 1 << CAN_ONE
    tx, done, error, valid = (1 << pin for pin in (CAN_TX, CAN_DONE, CAN_ERROR, CAN_VALID))
    words, data = can_receive_active(bitrate=bitrate)
    await host.reset()
    dut.uio_in.value = (1 << CAN_RX) | feedback
    await host.start(words, data=data, extended=True)
    await can_wait_ready(dut, period)
    start_ps = int(get_sim_time(unit="ps")) + phase_ps
    sender = cocotb.start_soon(can_send_wire(dut, wire, bit_ps, phase_ps, ppm, jitter_ps,
                                            feedback=feedback))
    last = 1
    edges = []
    for _ in range((len(wire) + 35) * period):
        assert not int(dut.uio_oe.value) & (1 << CAN_RX)
        level = int(bool(int(dut.uio_out.value) & tx))
        if level != last:
            edges.append((int(get_sim_time(unit="ps")) - start_ps, level))
            last = level
        if int(dut.uio_out.value) & done:
            break
        await FallingEdge(dut.clk)
    else:
        raise AssertionError(f"Live CAN receiver did not finish, TX edges {edges}")
    await sender
    status = int(dut.uio_out.value)
    assert status & (valid | error) == (valid if expected == "ack" else error), (expected, edges, status)
    if expected == "reject":
        assert not edges, edges
        dut._log.info("CAN live RX %d bps unsupported header rejected", bitrate)
        return
    pulses = [(edge_index, 1 if expected in ("ack", "ack_then_error") else 6)]
    if late_error_index is not None:
        pulses.append((late_error_index, 6))
    assert len(edges) == 2 * len(pulses), (expected, edges)
    host_bit_ps = bit_ps * (1_000_000 + ppm) // 1_000_000
    for index, (wire_index, width) in enumerate(pulses):
        fall, rise = edges[2 * index:2 * index + 2]
        assert (fall[1], rise[1]) == (0, 1)
        start_error = fall[0] - wire_index * host_bit_ps
        tolerance = bit_ps // 10 if ppm or jitter_ps else 4 * 16_666
        assert abs(start_error) <= tolerance, (expected, wire_index, edges, start_error)
        assert rise[0] - fall[0] == width * bit_ps
        dut._log.info("CAN live RX %d bps %s at bit %d, width %d bits, "
                      "start offset %.2f ns, %d ppm, jitter +/- %d ps", bitrate,
                      expected, wire_index, width, start_error / 1000, ppm, jitter_ps)


async def can_live_rx_cases(dut, bitrate, period):
    host = LoaderHost(dut, clock_ps=16_666)
    rng = Random(0xCA16)
    frames = [(0, b""), (0x009, b""), (0x078, b"\x3c" * 8),
              (0x7FF, b"\xFF" * 8), (0, bytes(8))]
    frames.extend((rng.randrange(0x800), rng.randbytes(length)) for length in range(1, 9))
    for index, (identifier, payload) in enumerate(frames):
        wire = standard_frame_bits(identifier, payload)
        await can_live_rx_case(dut, host, wire, bitrate=bitrate, period=period,
                               expected="ack", edge_index=len(wire) - 12,
                               phase_ps=(1, 4_167, 8_331, 12_499)[index % 4],
                               ppm=(-200 if index % 2 else 200) if len(payload) == 8 else 0,
                               jitter_ps=10_000 if len(payload) == 8 else 0)
    corrupt = can_protected_fixture(0x123, b"\x55\xAA")
    corrupt[-1] ^= 1
    wire = can_stuff_bits(corrupt) + [1] * 13
    await can_live_rx_case(dut, host, wire, bitrate=bitrate, period=period,
                           expected="error", edge_index=len(wire) - 10)
    wire = standard_frame_bits(0, b"")
    wire[5] = 0
    await can_live_rx_case(dut, host, wire, bitrate=bitrate, period=period,
                           expected="error", edge_index=6)
    wire = standard_frame_bits(0x009, b"")
    wire[-14] ^= 1
    await can_live_rx_case(dut, host, wire, bitrate=bitrate, period=period,
                           expected="error", edge_index=len(wire) - 13)
    wire = standard_frame_bits(0x123, b"\x55\xAA")
    wire[-13] = 0
    await can_live_rx_case(dut, host, wire, bitrate=bitrate, period=period,
                           expected="error", edge_index=len(wire) - 12)
    wire = standard_frame_bits(0x123, b"\x55\xAA")
    wire[-4] = 0
    await can_live_rx_case(dut, host, wire, bitrate=bitrate, period=period,
                           expected="ack_then_error", edge_index=len(wire) - 12,
                           late_error_index=len(wire) - 3)
    invalid = can_protected_fixture(0x123, b"")
    invalid[15:19] = [1, 0, 0, 1]
    await can_live_rx_case(dut, host, can_stuff_bits(invalid) + [1] * 13,
                           bitrate=bitrate, period=period, expected="reject")


@cocotb.test()
async def test_can_live_rx_500kbps(dut):
    await can_live_rx_cases(dut, 500_000, 120)


@cocotb.test()
async def test_can_live_rx_1mbps(dut):
    await can_live_rx_cases(dut, 1_000_000, 60)


async def check_manchester_tx(dut, payload, *, held_mask=0, final_mask=0, release_clocks=0):
    mask = 1 << ETHERNET_TX
    started_ps = int(get_sim_time(unit="ps"))
    decoded = bytearray()
    for expected_byte in payload:
        byte = 0
        for bit in range(8):
            bit_start_ps = int(get_sim_time(unit="ps"))
            levels = []
            for _ in range(2):
                half_start_ps = int(get_sim_time(unit="ps"))
                level = int(bool(int(dut.uio_out.value) & mask))
                levels.append(level)
                for _ in range(3):
                    assert int(dut.uio_oe.value) == mask | held_mask
                    assert int(bool(int(dut.uio_out.value) & mask)) == level
                    await FallingEdge(dut.clk)
                assert abs(int(get_sim_time(unit="ps")) - half_start_ps - 50_000) <= 2
            expected_bit = (expected_byte >> bit) & 1
            assert levels == [1 - expected_bit, expected_bit], (
                f"Invalid Manchester transition at byte {len(decoded)}, bit {bit}")
            byte |= levels[1] << bit
            assert abs(int(get_sim_time(unit="ps")) - bit_start_ps - 100_000) <= 4
        decoded.append(byte)
    assert bytes(decoded) == payload
    elapsed_ps = int(get_sim_time(unit="ps")) - started_ps
    assert elapsed_ps == len(payload) * 8 * 6 * 16_666
    # A buffered tail can retain its final software output level while the
    # engine advances past the burst. It must not add a transition.
    for _ in range(release_clocks):
        if int(dut.uio_oe.value) == final_mask:
            break
        assert int(dut.uio_oe.value) == mask | held_mask
        assert int(bool(int(dut.uio_out.value) & mask)) == levels[-1]
        await FallingEdge(dut.clk)
    assert int(dut.uio_oe.value) == final_mask, "Manchester output did not release after the final bit"
    return bytes(decoded), elapsed_ps


@cocotb.test()
async def test_ethernet_manchester_tx_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    mask = 1 << ETHERNET_TX

    # Exercise every possible input byte, full-buffer overlap, partial and
    # single-byte uploads. All payloads enter the chip as raw Ethernet bytes.
    payloads = [b"\x00", b"\xff", b"\x55\x55\x55\x55\x55\x55\x55\xd5"]
    payloads.extend(bytes(range(start, start + 32)) for start in range(0, 256, 32))
    for payload in payloads:
        words, data = manchester_upload(payload)
        assert len(words) <= 256 and len(data) == 2 * len(payload) <= 64
        await host.reset()
        await host.start(words, data=data, extended=True)
        for _ in range(32 * len(payload) + 32):
            await FallingEdge(dut.clk)
            enables = int(dut.uio_oe.value)
            assert enables in (0, mask)
            if enables:
                break
        else:
            raise AssertionError("Manchester burst did not start")

        await check_manchester_tx(dut, payload)
        await ClockCycles(dut.clk, 12, rising=False)
        assert int(dut.uio_oe.value) == 0


async def read_manchester_capture(dut, payload, *, detect_sfd=False, prefix_bits=0):
    rx_mask = 1 << ETHERNET_RX
    ready_mask = 1 << ETHERNET_READY
    done_mask = 1 << ETHERNET_DONE
    readback_mask = 1 << ETHERNET_READBACK
    sfd_mask = 1 << ETHERNET_SFD if detect_sfd else 0
    complete_mask = ready_mask | done_mask | sfd_mask
    sfd_ps = None
    for _ in range((len(payload) * 8 + prefix_bits) * 8 + 128):
        await FallingEdge(dut.clk)
        enables = int(dut.uio_oe.value)
        assert not enables & rx_mask, "Manchester RX must release the input"
        if sfd_mask and enables & sfd_mask and sfd_ps is None:
            assert int(dut.uio_out.value) & sfd_mask
            sfd_ps = int(get_sim_time(unit="ps"))
        if enables & readback_mask:
            assert enables == complete_mask | readback_mask
            assert int(dut.uio_out.value) & done_mask
            break
    else:
        raise AssertionError("Manchester receiver did not finish")

    decoded = bytearray()
    for _ in payload:
        byte = 0
        for bit in range(8):
            level = int(bool(int(dut.uio_out.value) & readback_mask))
            byte |= level << bit
            for _ in range(ETHERNET_READBACK_CLOCKS):
                assert int(dut.uio_oe.value) == complete_mask | readback_mask
                assert int(bool(int(dut.uio_out.value) & readback_mask)) == level
                await FallingEdge(dut.clk)
        decoded.append(byte)
    assert bytes(decoded) == payload, f"Manchester data mismatch: {decoded.hex()} != {payload.hex()}"
    assert int(dut.uio_oe.value) == complete_mask
    return sfd_ps


def ethernet_wire_bits(payload):
    return [(byte >> bit) & 1 for byte in payload for bit in range(8)]


def manchester_edge_ps(index, drift_ppm, jitter):
    return round(index * 50_000 * (1 + drift_ppm / 1_000_000)) + jitter[index % len(jitter)]


async def drive_manchester_bits(dut, bits, drift_ppm, jitter):
    levels = [level for bit in bits for level in (1 - bit, bit)]
    for index, level in enumerate(levels):
        dut.uio_in.value = (1 << ETHERNET_RX) if level else 0
        current = manchester_edge_ps(index, drift_ppm, jitter)
        following = manchester_edge_ps(index + 1, drift_ppm, jitter)
        await Timer(following - current, unit="ps")
    dut.uio_in.value = 0


@cocotb.test()
async def test_ethernet_manchester_rx_recovery_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    ready_mask = 1 << ETHERNET_READY
    jitter = (0, 6_000, -5_000, 3_000, -6_000, 4_000, -2_000)
    cases = [
        (b"\x01", 0, 1_000, (0,)),
        (b"\x55" * 7 + b"\xd5", 0, 8_000, (0,)),
        (b"\x55" + b"\x00\xff\x55\xaa" * 15 + b"\x80\x01\xff", 0, 12_000, jitter),
    ]
    # All 256 byte values, with a known rising preamble midpoint to acquire
    # the initial phase. At ±1.5%, an uncorrected 64-byte sampling clock
    # accumulates more than seven whole bits of phase error.
    for index, start in enumerate(range(0, 256, 63)):
        payload = b"\x55" + bytes(range(start, min(start + 63, 256)))
        cases.append((payload, 15_000 if index % 2 == 0 else -15_000,
                      2_000 + 3_000 * index, jitter))

    for payload, drift_ppm, phase_ps, edge_jitter in cases:
        words, preload = manchester_receive_upload(len(payload))
        assert len(words) <= 256 and len(preload) == len(payload) - 1
        dut.uio_in.value = 0
        await host.reset()
        await host.start(words, data=preload, extended=True)
        for _ in range(16):
            await FallingEdge(dut.clk)
            if int(dut.uio_out.value) & ready_mask:
                break
        else:
            raise AssertionError("Manchester receiver did not arm")
        assert int(dut.uio_oe.value) == ready_mask

        captured = cocotb.start_soon(read_manchester_capture(dut, payload))
        await Timer(10 * 16_666 + phase_ps, unit="ps")
        await drive_manchester_bits(dut, ethernet_wire_bits(payload), drift_ppm, edge_jitter)
        await captured
        dut._log.info("Manchester recovered %d bytes at %+d ppm, jitter up to %d ps",
                      len(payload), drift_ppm, max(map(abs, edge_jitter)))


@cocotb.test()
async def test_ethernet_manchester_preamble_sfd_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    ready_mask = 1 << ETHERNET_READY
    jitter = (0, 6_000, -5_000, 3_000, -6_000, 4_000, -2_000)
    normal_prefix = ethernet_wire_bits(b"\x55" * 7 + b"\xd5")
    short_prefix = ethernet_wire_bits(b"\x55" * 2 + b"\xd5")
    cases = [
        (normal_prefix, b"\x00", 0, 1_000, (0,)),
        (short_prefix, bytes(range(64)), 15_000, 4_000, jitter),
        (normal_prefix[1:], bytes(range(255, 191, -1)), -15_000, 9_000, jitter),
        (normal_prefix, b"\x55\xd5\x00\xff\x96\x3c", 0, 13_000, jitter),
    ]
    invalid_candidates = (
        b"\xd5",                     # Delimiter without a qualified preamble.
        b"\x55" + b"\xd5",            # Too few alternating midpoints.
        b"\x55" * 7,                 # Missing delimiter; transition timeout.
        b"\x55" * 7 + b"\x54",        # Wrong delimiter (repeated zero).
        b"\x55\x54" + b"\x55" * 5 + b"\xd5",  # Corrupt qualification.
    )

    for index, (prefix, payload, drift, phase, edge_jitter) in enumerate(cases):
        words, preload = manchester_receive_upload(len(payload), detect_sfd=True)
        assert len(words) <= 256 and len(preload) == len(payload) - 1
        dut.uio_in.value = 0
        await host.reset()
        await host.start(words, data=preload, extended=True)
        await ClockCycles(dut.clk, 24, rising=False)
        assert int(dut.uio_oe.value) == ready_mask

        if index == 3:
            # All rejected candidates and the subsequent valid frame use the
            # same upload. SFD and DONE are latched, so any false lock fails.
            for candidate in invalid_candidates:
                await drive_manchester_bits(dut, ethernet_wire_bits(candidate), drift, edge_jitter)
                await ClockCycles(dut.clk, 24, rising=False)
                assert int(dut.uio_oe.value) == ready_mask, f"False SFD for {candidate.hex()}"

        captured = cocotb.start_soon(read_manchester_capture(
            dut, payload, detect_sfd=True, prefix_bits=len(prefix)))
        await Timer(20 * 16_666 + phase, unit="ps")
        start_ps = int(get_sim_time(unit="ps"))
        delimiter_mid_ps = start_ps + manchester_edge_ps(2 * len(prefix) - 1, drift, edge_jitter)
        await drive_manchester_bits(dut, prefix + ethernet_wire_bits(payload), drift, edge_jitter)
        detected_ps = await captured
        assert detected_ps is not None
        assert 0 < detected_ps - delimiter_mid_ps <= 5 * 16_666, "SFD marker missed delimiter midpoint"
        dut._log.info("SFD recognized after %d prefix bits, captured %d bytes at %+d ppm",
                      len(prefix), len(payload), drift)


async def enable_ethernet_crc_feedback(dut):
    """Model the synchronized input path of two driven bidirectional pads."""
    for _ in range(32):
        if int(dut.uio_oe.value) & ETHERNET_CRC_FEEDBACK == ETHERNET_CRC_FEEDBACK:
            levels = int(dut.uio_out.value) & ETHERNET_CRC_FEEDBACK
            assert levels == 1 << ETHERNET_CRC_ONE
            dut.uio_in.value = (int(dut.uio_in.value) & ~ETHERNET_CRC_FEEDBACK) | levels
            return
        await FallingEdge(dut.clk)
    raise AssertionError("CRC feedback pins did not enable")


@cocotb.test()
async def test_ethernet_crc32_generate_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    done_mask = 1 << ETHERNET_DONE
    readback_mask = 1 << ETHERNET_READBACK
    bodies = (b"", b"123456789", b"\x00", b"\xff" * 60,
              bytes.fromhex("ffffffffffff0200000000010800") + bytes(range(46)))
    for body in bodies:
        words, preload = crc32_generate_upload(body)
        assert len(words) <= 256 and len(preload) == len(body)
        dut.uio_in.value = 0
        await host.reset()
        await host.start(words, data=preload, extended=True)
        await enable_ethernet_crc_feedback(dut)
        for _ in range(len(body) * 8 * 220 + 128):
            await FallingEdge(dut.clk)
            if int(dut.uio_oe.value) & readback_mask:
                assert int(dut.uio_oe.value) == done_mask | readback_mask
                assert int(dut.uio_out.value) & done_mask
                break
        else:
            raise AssertionError("CRC generator did not transmit the FCS")

        generated = bytearray()
        for _ in range(4):
            byte = 0
            for bit in range(8):
                level = int(bool(int(dut.uio_out.value) & readback_mask))
                byte |= level << bit
                for _ in range(ETHERNET_READBACK_CLOCKS):
                    assert int(dut.uio_oe.value) == done_mask | readback_mask
                    assert int(bool(int(dut.uio_out.value) & readback_mask)) == level
                    await FallingEdge(dut.clk)
            generated.append(byte)
        assert int(dut.uio_oe.value) == done_mask
        expected = crc32(body).to_bytes(4, "little")
        assert bytes(generated) == expected, f"CRC FCS {generated.hex()} != {expected.hex()}"
        if body == b"123456789":
            assert generated == bytes.fromhex("26 39 f4 cb")
        dut._log.info("Generated CRC32 FCS %s for %d bytes", generated.hex(), len(body))


@cocotb.test()
async def test_ethernet_full_frame_tx_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    tx_mask = 1 << ETHERNET_TX
    prefix = b"\x55" * 7 + b"\xd5"
    bodies = (
        bytes.fromhex("ffffffffffff02000000000188b5") + bytes(46),
        bytes.fromhex("02000000000202000000000188b5") + bytes(range(46)),
        bytes.fromhex("01005e0000010200000000fe88b5") + b"\xff\x00\x55\xaa" * 11 + b"\x96\x69",
    )
    for body in bodies:
        words, preload = ethernet_frame_upload(body)
        assert len(words) <= 256 and len(preload) == 60
        dut.uio_in.value = 0
        await host.reset()
        await host.start(words, data=preload, extended=True)
        await enable_ethernet_crc_feedback(dut)
        for _ in range(len(body) * 8 * 220 + 128):
            await FallingEdge(dut.clk)
            if int(dut.uio_oe.value) & tx_mask:
                assert int(dut.uio_oe.value) == tx_mask
                break
        else:
            raise AssertionError("Full Ethernet frame did not start")

        expected_fcs = crc32(body).to_bytes(4, "little")
        wire, elapsed_ps = await check_manchester_tx(dut, prefix + body + expected_fcs)
        assert len(wire) == 72 and len(wire[8:]) == 64
        assert wire[:8] == prefix and wire[8:-4] == body
        assert crc32(wire[8:]) == 0x2144DF1C
        await ClockCycles(dut.clk, 12, rising=False)
        assert int(dut.uio_oe.value) == 0
        dut._log.info("Continuous 72-byte Ethernet wire frame, FCS %s, duration %.2f us",
                      wire[-4:].hex(), elapsed_ps / 1_000_000)


@cocotb.test()
async def test_ethernet_crc32_fcs_validation_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    ready_mask = 1 << ETHERNET_READY
    sfd_mask = 1 << ETHERNET_SFD
    done_mask = 1 << ETHERNET_DONE
    crc_ok_mask = 1 << ETHERNET_CRC_OK
    prefix = ethernet_wire_bits(b"\x55" * 7 + b"\xd5")
    jitter = (0, 6_000, -5_000, 3_000, -6_000, 4_000, -2_000)
    body = bytes.fromhex("ffffffffffff0200000000010800") + bytes(range(46))
    frame = body + crc32(body).to_bytes(4, "little")
    assert len(frame) == 64
    cases = [(frame, True, 0), (frame, True, 15_000), (frame, True, -15_000)]
    for offset, bit in ((0, 0), (14, 7), (59, 3), (60, 0), (63, 7)):
        corrupted = bytearray(frame)
        corrupted[offset] ^= 1 << bit
        cases.append((bytes(corrupted), False, 15_000 if offset % 2 else -15_000))

    for received, expected_ok, drift in cases:
        words, preload = manchester_receive_upload(len(received), validate_fcs=True)
        assert len(words) <= 256 and len(preload) == len(received) - 1
        dut.uio_in.value = 0
        await host.reset()
        await host.start(words, data=preload, extended=True)
        await ClockCycles(dut.clk, 24, rising=False)
        assert int(dut.uio_oe.value) == ready_mask
        await Timer(3_000, unit="ps")
        await drive_manchester_bits(dut, prefix + ethernet_wire_bits(received), drift, jitter)
        received_ps = int(get_sim_time(unit="ps"))
        assert int(dut.uio_out.value) & sfd_mask
        await enable_ethernet_crc_feedback(dut)
        for _ in range(len(received) * 8 * 220 + 128):
            await FallingEdge(dut.clk)
            if int(dut.uio_out.value) & done_mask:
                break
        else:
            raise AssertionError("CRC validation did not complete")
        assert int(dut.uio_oe.value) == ready_mask | sfd_mask | done_mask | crc_ok_mask
        assert bool(int(dut.uio_out.value) & crc_ok_mask) == expected_ok
        assert (crc32(received) == 0x2144DF1C) == expected_ok
        elapsed_us = (int(get_sim_time(unit="ps")) - received_ps) / 1_000_000
        dut._log.info("FCS %s at %+d ppm after %.2f us", "accepted" if expected_ok else "rejected",
                      drift, elapsed_us)


@cocotb.test()
async def test_ethernet_frame_responder_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    tx_mask = 1 << ETHERNET_TX
    ready_mask = 1 << ETHERNET_READY
    sfd_mask = 1 << ETHERNET_SFD
    done_mask = 1 << ETHERNET_DONE
    crc_ok_mask = 1 << ETHERNET_CRC_OK
    status_mask = ready_mask | sfd_mask | crc_ok_mask
    prefix = b"\x55" * 7 + b"\xd5"
    response = ETHERNET_RESPONDER_FRAME
    assert len(response) == 64 and crc32(response) == 0x2144DF1C
    header = response[6:12] + response[:6] + response[12:14]
    body = header + bytes(range(46))
    other_body = header + b"\xaa\x55\xff\x00" * 11 + b"\x69\x96"
    request = body + crc32(body).to_bytes(4, "little")
    other_request = other_body + crc32(other_body).to_bytes(4, "little")
    corrupt_body = bytearray(request)
    corrupt_body[14] ^= 0x80
    corrupt_fcs = bytearray(other_request)
    corrupt_fcs[-1] ^= 1
    jitter = (0, 6_000, -5_000, 3_000, -6_000, 4_000, -2_000)
    words, preload = manchester_receive_upload(64, respond=True)
    assert len(words) <= 256 and len(preload) == 63

    cases = ((request, True, 0), (other_request, True, 15_000),
             (request, True, -15_000), (bytes(corrupt_body), False, 0),
             (bytes(corrupt_fcs), False, -15_000))
    for index, (incoming, valid, drift) in enumerate(cases):
        dut.uio_in.value = 0
        await host.reset()
        await host.start(words, data=preload, extended=True)
        await ClockCycles(dut.clk, 24, rising=False)
        assert int(dut.uio_oe.value) == ready_mask
        if index == 0:
            await drive_manchester_bits(dut, ethernet_wire_bits(b"\x55" * 7), 0, jitter)
            await ClockCycles(dut.clk, 24, rising=False)
            assert int(dut.uio_oe.value) == ready_mask, "Missing SFD triggered a response"
        await Timer(3_000, unit="ps")
        await drive_manchester_bits(dut, ethernet_wire_bits(prefix + incoming), drift, jitter)
        incoming_end = int(get_sim_time(unit="ps"))
        assert int(dut.uio_out.value) & sfd_mask
        await enable_ethernet_crc_feedback(dut)
        for _ in range(len(incoming) * 8 * 220 + 128):
            await FallingEdge(dut.clk)
            enables = int(dut.uio_oe.value)
            if enables & tx_mask:
                assert valid, "Corrupted frame triggered an Ethernet reply"
                assert enables == status_mask | tx_mask
                assert int(dut.uio_out.value) & crc_ok_mask
                assert not int(dut.uio_out.value) & done_mask
                break
            if int(dut.uio_out.value) & done_mask:
                assert not valid, "Valid frame completed without a reply"
                assert enables == status_mask | done_mask
                assert not int(dut.uio_out.value) & crc_ok_mask
                break
        else:
            raise AssertionError("Responder did not finish CRC validation")

        latency_us = (int(get_sim_time(unit="ps")) - incoming_end) / 1_000_000
        if valid:
            wire, duration = await check_manchester_tx(
                dut, prefix + response, held_mask=status_mask, final_mask=status_mask | done_mask)
            assert crc32(wire[8:]) == 0x2144DF1C
            assert duration == 72 * 8 * 6 * 16_666
            assert int(dut.uio_out.value) & done_mask
        else:
            await ClockCycles(dut.clk, 128, rising=False)
            assert int(dut.uio_oe.value) == status_mask | done_mask
        dut._log.info("Responder %s at %+d ppm after %.2f us", "replied" if valid else "rejected",
                      drift, latency_us)


@cocotb.test()
async def test_ethernet_repeated_dynamic_responder_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    tx_mask = 1 << ETHERNET_TX
    ready_mask = 1 << ETHERNET_READY
    sfd_mask = 1 << ETHERNET_SFD
    done_mask = 1 << ETHERNET_DONE
    crc_ok_mask = 1 << ETHERNET_CRC_OK
    status_mask = ready_mask | sfd_mask | done_mask | crc_ok_mask
    prefix = b"\x55" * 7 + b"\xd5"
    jitter = (0, 6_000, -5_000, 3_000, -6_000, 4_000, -2_000)

    def request(command, *, destination=ETHERNET_REPEAT_LOCAL, source=ETHERNET_REPEAT_PEER):
        body = destination + source + b"\xaa\xaa" + bytes([command]) + bytes(range(45))
        return body + crc32(body).to_bytes(4, "little")

    invalid_body = bytearray(request(1))
    invalid_body[23] ^= 0x80
    invalid_fcs = bytearray(request(0))
    invalid_fcs[-1] ^= 1
    # A change in either MAC has a newly computed, valid FCS. Filtering
    # must reject it independently of the checksum result.
    cases = (
        (request(0x24), 0, 0, "command zero"),
        (request(1, destination=b"\xab" + ETHERNET_REPEAT_LOCAL[1:]), None, 15_000, "wrong destination"),
        (request(0xA7), 1, 15_000, "command one"),
        (bytes(invalid_body), None, -15_000, "corrupt body"),
        (request(1, source=ETHERNET_REPEAT_PEER[:-1] + b"\xaa"), None, 0, "wrong source"),
        (bytes(invalid_fcs), None, 0, "corrupt FCS"),
        (request(0x24), 0, -15_000, "command zero again"),
    )
    words, preload = manchester_receive_upload(64, repeat=True)
    assert len(words) == 256 and len(preload) == 64
    dut.uio_in.value = 0
    await host.reset()
    await host.start(words, data=preload, extended=True)
    await ClockCycles(dut.clk, 24, rising=False)
    assert int(dut.uio_oe.value) == ready_mask
    await drive_manchester_bits(dut, ethernet_wire_bits(b"\x55" * 7), 0, jitter)
    await ClockCycles(dut.clk, 24, rising=False)
    assert int(dut.uio_oe.value) == ready_mask and not int(dut.uio_out.value) & done_mask

    for incoming, expected, drift, name in cases:
        await Timer(3_000, unit="ps")
        await drive_manchester_bits(dut, ethernet_wire_bits(prefix + incoming), drift, jitter)
        received_ps = int(get_sim_time(unit="ps"))
        assert int(dut.uio_out.value) & sfd_mask
        assert not int(dut.uio_out.value) & done_mask
        feedback_seen = False
        for _ in range(64 * 8 * 450 + 256):
            await FallingEdge(dut.clk)
            enables, levels = int(dut.uio_oe.value), int(dut.uio_out.value)
            if enables & ETHERNET_CRC_FEEDBACK == ETHERNET_CRC_FEEDBACK and not feedback_seen:
                assert levels & ETHERNET_CRC_FEEDBACK == 1 << ETHERNET_CRC_ONE
                dut.uio_in.value = levels & ETHERNET_CRC_FEEDBACK
                feedback_seen = True
            if enables & tx_mask:
                assert expected is not None, f"{name} unexpectedly triggered a reply"
                assert enables == status_mask | tx_mask and levels & crc_ok_mask
                assert feedback_seen and not levels & done_mask
                break
            if levels & done_mask:
                assert expected is None, f"{name} completed without a reply"
                assert enables == status_mask and not levels & crc_ok_mask
                break
        else:
            raise AssertionError(f"Responder timed out on {name}")

        latency_us = (int(get_sim_time(unit="ps")) - received_ps) / 1_000_000
        if expected is not None:
            reply = repeated_reply(expected)
            wire, elapsed = await check_manchester_tx(dut, prefix + reply, held_mask=status_mask,
                                                      final_mask=status_mask, release_clocks=3)
            assert crc32(wire[8:]) == 0x2144DF1C
            assert wire[-5] & 1 == expected and elapsed == 72 * 8 * 6 * 16_666
            assert int(dut.uio_out.value) & done_mask
        else:
            assert feedback_seen == (name.startswith("corrupt"))
        dut.uio_in.value = 0
        await ClockCycles(dut.clk, 32, rising=False)
        assert int(dut.uio_oe.value) == status_mask
        assert int(dut.uio_out.value) & done_mask and not int(dut.uio_out.value) & sfd_mask
        dut._log.info("Repeated responder %s after %.2f us", name, latency_us)


@cocotb.test()
async def test_ethernet_arbitrary_fcs_responder_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    tx_mask = 1 << ETHERNET_TX
    ready_mask = 1 << ETHERNET_READY
    sfd_mask = 1 << ETHERNET_SFD
    done_mask = 1 << ETHERNET_DONE
    crc_ok_mask = 1 << ETHERNET_CRC_OK
    status_mask = ready_mask | sfd_mask | done_mask | crc_ok_mask
    prefix = b"\x55" * 7 + b"\xd5"
    jitter = (0, 6_000, -5_000, 3_000, -6_000, 4_000, -2_000)
    patches = ((14, 0x42), (59, 0xA7))

    def request(type_payload, *, destination=ETHERNET_REPEAT_LOCAL, source=ETHERNET_REPEAT_PEER):
        body = destination + source + type_payload
        assert len(body) == 60
        return body + crc32(body).to_bytes(4, "little")

    def expected_reply(incoming, selected_patches):
        body = bytearray(incoming[6:12] + incoming[:6] + incoming[12:60])
        for offset, byte in selected_patches:
            body[offset] = byte
        return bytes(body) + crc32(body).to_bytes(4, "little")

    patterns = (
        b"\x88\xb5" + bytes(range(46)),
        b"\x08\x00" + b"\xff\x00\x55\xaa" * 11 + b"\x96\x69",
        b"\x86\xdd" + bytes((index * 73 + 19) & 0xff for index in range(46)),
    )
    corrupt_body = bytearray(request(patterns[0]))
    corrupt_body[22] ^= 0x80
    corrupt_fcs = bytearray(request(patterns[1]))
    corrupt_fcs[-1] ^= 1
    cases = (
        (request(patterns[0]), True, 0, "incrementing data"),
        (request(patterns[1], destination=b"\xab" + ETHERNET_REPEAT_LOCAL[1:]), False, 0, "wrong destination"),
        (request(patterns[1]), True, 15_000, "alternating data"),
        (bytes(corrupt_body), False, -15_000, "corrupt body"),
        (request(patterns[2], source=ETHERNET_REPEAT_PEER[:-1] + b"\xaa"), False, 0, "wrong source"),
        (bytes(corrupt_fcs), False, 0, "corrupt FCS"),
        (request(patterns[2]), True, -15_000, "arbitrary data after errors"),
    )

    # Verify both a pure arbitrary-payload echo and the full 256-word
    # configurable patch upload. Transactions in the latter do not reload.
    for selected_patches, selected_cases in (((), cases[:1]), (patches, cases)):
        words, preload = manchester_receive_upload(64, arbitrary=True, patches=selected_patches)
        assert len(words) <= 256 and len(preload) == 64
        assert len(words) == 250 + 3 * len(selected_patches)
        dut.uio_in.value = 0
        await host.reset()
        await host.start(words, data=preload, extended=True)
        await ClockCycles(dut.clk, 24, rising=False)
        assert int(dut.uio_oe.value) == ready_mask

        for incoming, valid, drift, name in selected_cases:
            await Timer(3_000, unit="ps")
            await drive_manchester_bits(dut, ethernet_wire_bits(prefix + incoming), drift, jitter)
            received_ps = int(get_sim_time(unit="ps"))
            assert int(dut.uio_out.value) & sfd_mask
            assert not int(dut.uio_out.value) & done_mask
            feedback_seen = False
            for _ in range(64 * 8 * 900 + 256):
                await FallingEdge(dut.clk)
                enables, levels = int(dut.uio_oe.value), int(dut.uio_out.value)
                if enables & ETHERNET_CRC_FEEDBACK == ETHERNET_CRC_FEEDBACK and not feedback_seen:
                    assert levels & ETHERNET_CRC_FEEDBACK == 1 << ETHERNET_CRC_ONE
                    dut.uio_in.value = levels & ETHERNET_CRC_FEEDBACK
                    feedback_seen = True
                if enables & tx_mask:
                    assert valid, f"{name} unexpectedly triggered a reply"
                    assert enables == status_mask | ETHERNET_CRC_FEEDBACK | tx_mask
                    assert feedback_seen and levels & crc_ok_mask and not levels & done_mask
                    break
                if levels & done_mask:
                    assert not valid, f"{name} completed without a reply"
                    assert enables == status_mask and not levels & crc_ok_mask
                    break
            else:
                raise AssertionError(f"Arbitrary responder timed out on {name}")

            latency_us = (int(get_sim_time(unit="ps")) - received_ps) / 1_000_000
            if valid:
                reply = expected_reply(incoming, selected_patches)
                wire, elapsed = await check_manchester_tx(
                    dut, prefix + reply, held_mask=status_mask | ETHERNET_CRC_FEEDBACK,
                    final_mask=status_mask)
                assert wire[8:14] == incoming[6:12] and wire[14:20] == incoming[:6]
                assert crc32(wire[8:]) == 0x2144DF1C
                assert wire[-4:] != incoming[-4:], "Reply incorrectly reused the request FCS"
                assert elapsed == 72 * 8 * 6 * 16_666
                assert int(dut.uio_out.value) & done_mask
            else:
                assert feedback_seen == name.startswith("corrupt")
            dut.uio_in.value = 0
            await ClockCycles(dut.clk, 32, rising=False)
            assert int(dut.uio_oe.value) == status_mask
            assert int(dut.uio_out.value) & done_mask and not int(dut.uio_out.value) & sfd_mask
            dut._log.info("Arbitrary responder %s (%d patches): %s after %.2f us", name,
                          len(selected_patches), "replied" if valid else "rejected", latency_us)


@cocotb.test()
async def test_ethernet_configurable_mac_responder_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    tx_mask = 1 << ETHERNET_TX
    ready_mask = 1 << ETHERNET_READY
    sfd_mask = 1 << ETHERNET_SFD
    done_mask = 1 << ETHERNET_DONE
    crc_ok_mask = 1 << ETHERNET_CRC_OK
    status_mask = ready_mask | sfd_mask | done_mask | crc_ok_mask
    prefix = b"\x55" * 7 + b"\xd5"
    jitter = (0, 6_000, -5_000, 3_000, -6_000, 4_000, -2_000)
    locals_ = (bytes.fromhex("0213579bdf24"), bytes.fromhex("a0b1c2d3e4f5"))
    sources = tuple(bytes.fromhex(value) for value in
                    ("021122334455", "a000ff4e7b40", "04ff00538081", "d26edfa001fe"))
    patterns = (b"\x88\xb5" + bytes(range(46)),
                b"\x08\x00" + b"\xff\x00\x55\xaa" * 11 + b"\x96\x69",
                b"\x86\xdd" + bytes((index * 73 + 19) & 0xff for index in range(46)))

    def request(destination, source, type_payload):
        body = destination + source + type_payload
        assert len(body) == 60
        return body + crc32(body).to_bytes(4, "little")

    for config_index, local in enumerate(locals_):
        wrong_first = bytes([local[0] ^ 2]) + local[1:]
        wrong_last = local[:-1] + bytes([local[-1] ^ 1])
        corrupt = bytearray(request(local, sources[2], patterns[2]))
        corrupt[24] ^= 0x40
        corrupt_fcs = bytearray(request(local, sources[3], patterns[0]))
        corrupt_fcs[-1] ^= 1
        if config_index == 0:
            cases = (
                (request(local, sources[0], patterns[0]), True, 0, "source one"),
                (request(wrong_first, sources[1], patterns[1]), False, 15_000, "wrong first MAC byte"),
                (request(local, sources[1], patterns[1]), True, 15_000, "source two"),
                (bytes(corrupt), False, -15_000, "corrupt body"),
                (request(wrong_last, sources[2], patterns[2]), False, 0, "wrong last MAC byte"),
                (bytes(corrupt_fcs), False, 0, "corrupt FCS"),
                (request(local, sources[2], patterns[2]), True, -15_000, "source three after errors"),
            )
        else:
            cases = (
                (request(locals_[0], sources[0], patterns[0]), False, 0, "old local MAC"),
                (request(local, sources[3], patterns[0]), True, 0, "new local MAC, source four"),
                (request(local, sources[0], patterns[2]), True, -15_000, "new local MAC, source one"),
            )
        words, preload = manchester_receive_upload(64, local_mac=local)
        assert len(words) == 256 and len(preload) == 64
        dut.uio_in.value = 0
        await host.reset()
        await host.start(words, data=preload, extended=True)
        await ClockCycles(dut.clk, 24, rising=False)
        assert int(dut.uio_oe.value) == ready_mask

        for incoming, valid, drift, name in cases:
            await Timer(3_000, unit="ps")
            await drive_manchester_bits(dut, ethernet_wire_bits(prefix + incoming), drift, jitter)
            received_ps = int(get_sim_time(unit="ps"))
            assert int(dut.uio_out.value) & sfd_mask
            assert not int(dut.uio_out.value) & done_mask
            feedback_seen = False
            for _ in range(64 * 8 * 1000 + 256):
                await FallingEdge(dut.clk)
                enables, levels = int(dut.uio_oe.value), int(dut.uio_out.value)
                if enables & ETHERNET_CRC_FEEDBACK == ETHERNET_CRC_FEEDBACK and not feedback_seen:
                    assert levels & ETHERNET_CRC_FEEDBACK == 1 << ETHERNET_CRC_ONE
                    dut.uio_in.value = levels & ETHERNET_CRC_FEEDBACK
                    feedback_seen = True
                if enables & tx_mask:
                    assert valid, f"{name} unexpectedly triggered a reply"
                    assert enables == status_mask | ETHERNET_CRC_FEEDBACK | tx_mask
                    assert feedback_seen and levels & crc_ok_mask and not levels & done_mask
                    break
                if levels & done_mask:
                    assert not valid, f"{name} completed without a reply"
                    assert enables == status_mask and not levels & crc_ok_mask
                    break
            else:
                raise AssertionError(f"Configurable MAC responder timed out on {name}")

            latency_us = (int(get_sim_time(unit="ps")) - received_ps) / 1_000_000
            if valid:
                body = incoming[6:12] + local + incoming[12:60]
                reply = body + crc32(body).to_bytes(4, "little")
                wire, elapsed = await check_manchester_tx(
                    dut, prefix + reply, held_mask=status_mask | ETHERNET_CRC_FEEDBACK,
                    final_mask=status_mask)
                assert wire[8:14] == incoming[6:12] and wire[14:20] == local
                assert crc32(wire[8:]) == 0x2144DF1C
                assert elapsed == 72 * 8 * 6 * 16_666
                assert int(dut.uio_out.value) & done_mask
            else:
                assert feedback_seen == name.startswith("corrupt")
            dut.uio_in.value = 0
            await ClockCycles(dut.clk, 32, rising=False)
            assert int(dut.uio_oe.value) == status_mask
            assert int(dut.uio_out.value) & done_mask and not int(dut.uio_out.value) & sfd_mask
            dut._log.info("MAC %s: %s %s after %.2f us", local.hex(":"), name,
                          "replied" if valid else "rejected", latency_us)


@cocotb.test()
async def test_hardware_timed_receive_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    rx, ready, done = 3, 6, 7
    reply = b"\x96\x2D"
    for period, lsb_first in ((40, False), (39, True)):
        program = Assembler()
        program.emit(data_seek(62), *configure_burst(period, rx=rx, lsb_first=lsb_first),
                     drive(1, 1, ready), burst_transfer(len(reply), timed_rx=True))
        program.target(branch_eq, "readback", 0)
        program.emit(HALT)
        program.label("readback")
        for index, byte in enumerate(reply):
            program.emit(data_read())
            program.target(branch_eq, f"received_{index}", byte)
            program.emit(HALT)
            program.label(f"received_{index}")
        program.emit(drive(1, 1, done), HALT)

        await host.reset()
        await host.start(program.assemble(), extended=True)
        for _ in range(12):
            await FallingEdge(dut.clk)
            if int(dut.uio_oe.value) & (1 << ready):
                break
        else:
            raise AssertionError("Timed RX program did not arm")

        order = range(8) if lsb_first else range(7, -1, -1)
        bits = [(byte >> bit) & 1 for byte in reply for bit in order]
        # The burst arms one clock after READY and samples at ceil(period/2).
        # At that edge the engine sees the pad value from two core edges earlier.
        first_pad_tick = 1 + (period + 1) // 2 - 2
        last_sample = first_pad_tick + (len(bits) - 1) * period + 2
        for tick in range(1, last_sample + 1):
            index, offset = divmod(tick - first_pad_tick, period)
            bit = bits[min(max(index, 0), len(bits) - 1)]
            # Present the inverse on the edges on either side of the expected sample.
            dut.uio_in.value = (bit if offset == 0 and index >= 0 else 1 - bit) << rx
            await FallingEdge(dut.clk)
            assert int(dut.uio_oe.value) == 1 << ready

        await ClockCycles(dut.clk, 20, rising=False)
        assert int(dut.uio_out.value) == (1 << ready) | (1 << done), "Timed RX byte mismatch"
        assert int(dut.uio_oe.value) == (1 << ready) | (1 << done)


@cocotb.test()
async def test_hardware_usb_nrzi_tx_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    dm, dp = 0, 1
    mask = (1 << dm) | (1 << dp)
    period = 40
    data = b"\x80\xD2"  # Low-speed SYNC followed by the ACK PID.
    for idle_high in (True, False):
        idle = 1 << (dm if idle_high else dp)
        await host.reset()
        program = [
            set_pins(mask, enables=mask, levels=idle),
            *configure_burst(period, clock=dp, tx=dm, idle_high=idle_high, lsb_first=True),
            burst_transfer(len(data), timed_tx=True, nrzi=True), HALT,
        ]
        await host.start(program, data=data, extended=True)
        for _ in range(20):
            await FallingEdge(dut.clk)
            if int(dut.uio_oe.value) == mask and int(dut.uio_out.value) == (mask ^ idle):
                break
        else:
            raise AssertionError("The first NRZI zero did not launch")

        level = idle_high
        for byte in data:
            for bit in range(8):
                if ((byte >> bit) & 1) == 0:
                    level = not level
                expected = 1 << (dm if level else dp)
                symbol_start = int(get_sim_time(unit="ps"))
                for _ in range(period):
                    assert int(dut.uio_oe.value) == mask
                    assert int(dut.uio_out.value) == expected, "Wrong NRZI level or bit timing"
                    await FallingEdge(dut.clk)
                assert abs(int(get_sim_time(unit="ps")) - symbol_start - 666_667) < 40
        assert int(dut.uio_out.value) == idle


@cocotb.test()
async def test_hardware_usb_nrzi_rx_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    dm, dp, ready, done = 0, 1, 6, 7
    period = 40
    # Host-authored low-speed SYNC and ACK on the wire, with D- high at J.
    symbols = "KJKJKJKK" "JJKJJKKK"
    for idle_high in (True, False):
        program = Assembler()
        program.emit(data_seek(62), *configure_burst(period, rx=dm, idle_high=idle_high, lsb_first=True),
                     drive(1, 1, ready), burst_transfer(2, timed_rx=True, nrzi=True))
        program.target(branch_eq, "readback", 0)
        program.emit(HALT)
        program.label("readback")
        for index, expected in enumerate((0x80, 0xD2)):
            program.emit(data_read())
            program.target(branch_eq, f"received_{index}", expected)
            program.emit(HALT)
            program.label(f"received_{index}")
        program.emit(drive(1, 1, done), HALT)

        await host.reset()
        dut.uio_in.value = 1 << (dm if idle_high else dp)
        await host.start(program.assemble(), extended=True)
        for _ in range(12):
            await FallingEdge(dut.clk)
            if int(dut.uio_oe.value) & (1 << ready):
                break
        else:
            raise AssertionError("NRZI RX program did not arm")

        for symbol in symbols:
            dut.uio_in.value = 1 << (dm if (symbol == "J") == idle_high else dp)
            # The final byte can be committed during the final symbol.
            for _ in range(period):
                assert not int(dut.uio_oe.value) & ((1 << dm) | (1 << dp))
                await FallingEdge(dut.clk)
        await ClockCycles(dut.clk, 16, rising=False)
        assert int(dut.uio_out.value) == (1 << ready) | (1 << done), "Wrong NRZI bytes"


@cocotb.test()
async def test_hardware_usb_nrzi_stuffed_tx_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    dm, dp = 0, 1
    mask = (1 << dm) | (1 << dp)
    period = 40
    data = bytes.fromhex("80 FF E0 07 FC")
    # Includes a run from SYNC into the next byte, a second cross-byte run,
    # and a mandatory stuffed zero after the last payload bit.
    symbols = "KJKJKJKK" "KKKKKJJJJ" "KJKJKKKK" "KKKJKJKJK" "JKKKKKKKJ"
    await host.reset()
    await host.start([
        *configure_burst(period, clock=dp, tx=dm, idle_high=True, lsb_first=True),
        burst_transfer(len(data), timed_tx=True, nrzi=True, usb_stuff=True), HALT,
    ], data=data, extended=True)
    for _ in range(20):
        await FallingEdge(dut.clk)
        if int(dut.uio_oe.value) == mask:
            break
    else:
        raise AssertionError("Stuffed TX did not start")

    for index, symbol in enumerate(symbols):
        expected = 1 << (dm if symbol == "J" else dp)
        for _ in range(period):
            assert int(dut.uio_oe.value) == mask, f"TX stopped during symbol {index}"
            assert int(dut.uio_out.value) == expected, f"Wrong J/K level at symbol {index}"
            await FallingEdge(dut.clk)
    assert int(dut.uio_oe.value) == 0, "TX ran beyond the trailing stuff bit"


@cocotb.test()
async def test_hardware_usb_nrzi_unstuffed_rx_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    dm, dp, ready, done = 0, 1, 6, 7
    period = 40
    data = bytes.fromhex("80 FF E0 07 FC")
    symbols = "KJKJKJKK" "KKKKKJJJJ" "KJKJKKKK" "KKKJKJKJK" "JKKKKKKKJ"
    base = 64 - len(data)
    sentinel = 0xA5
    for bad_symbol, expected_bytes in (
        (None, data),
        (13, data[:1] + bytes([sentinel]) * 4),   # Missing transition within a byte.
        (42, data[:-1] + bytes([sentinel])),       # Missing transition after the final bit.
    ):
        program = Assembler()
        program.emit(data_seek(base), *configure_burst(period, rx=dm, idle_high=True, lsb_first=True),
                     drive(1, 1, ready), burst_transfer(len(data), timed_rx=True, nrzi=True, usb_stuff=True))
        program.target(branch_eq, "readback", 0 if bad_symbol is None else 2)
        program.emit(HALT)
        program.label("readback")
        for index, expected in enumerate(expected_bytes):
            program.emit(data_read())
            program.target(branch_eq, f"received_{index}", expected)
            program.emit(HALT)
            program.label(f"received_{index}")
        program.emit(drive(1, 1, done), HALT)

        await host.reset()
        dut.uio_in.value = 1 << dm
        await host.start(program.assemble(), data=bytes([sentinel]) * 64, extended=True)
        for _ in range(12):
            await FallingEdge(dut.clk)
            if int(dut.uio_oe.value) & (1 << ready):
                break
        else:
            raise AssertionError("Stuffed RX did not arm")

        wire = symbols if bad_symbol is None else symbols[:bad_symbol] + symbols[bad_symbol - 1]
        for symbol in wire:
            dut.uio_in.value = 1 << (dm if symbol == "J" else dp)
            for _ in range(period):
                assert not int(dut.uio_oe.value) & ((1 << dm) | (1 << dp))
                await FallingEdge(dut.clk)
        await ClockCycles(dut.clk, 32, rising=False)
        assert int(dut.uio_out.value) == (1 << ready) | (1 << done), f"Wrong RX result for {bad_symbol=}"


# CRC5 uses the USB spec's worked token 0x715, with reversed checksum bits in wire order.
# The second token needs stuffing before its CRC. The CRC16 data vector needs it after its CRC.
USB_CRC_VECTORS = (
    (5, bytes.fromhex("80 69 15 07"), bytes.fromhex("80 69 15 EF")),
    (5, bytes.fromhex("80 E1 E0 07"), bytes.fromhex("80 E1 E0 AF")),
    (16, bytes.fromhex("80 C3 FF 00 12 34 56 78 FF 25"),
         bytes.fromhex("80 C3 FF 00 12 34 56 78 FF 25 53 FC")),
    (16, bytes.fromhex("80 4B"), bytes.fromhex("80 4B 00 00")),
)


@cocotb.test()
async def test_hardware_usb_nrzi_crc_tx_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    period = 40
    for framed in (False, True):
        for width, buffer_data, wire_packet in USB_CRC_VECTORS:
            await host.reset()
            base = 64 - len(buffer_data)
            # Deliberately set the unused upper bits in the final token buffer byte.
            preload = buffer_data[:-1] + bytes([buffer_data[-1] | 0xF8]) if width == 5 else buffer_data
            await host.start([
                data_seek(base), *configure_burst(period, clock=1, tx=0, idle_high=True, lsb_first=True),
                burst_transfer(len(buffer_data), timed_tx=True, nrzi=True, usb_stuff=True,
                               usb_crc=width, usb_frame=framed), HALT,
            ], data=bytes(base) + preload, extended=True)
            for _ in range(20):
                await FallingEdge(dut.clk)
                if int(dut.uio_oe.value) == 3:
                    break
            else:
                raise AssertionError(f"CRC{width} TX did not start")

            symbols = _line_symbols(wire_packet)
            if framed:
                symbols.extend((0, 0, 1))
            for index, level in enumerate(symbols):
                for _ in range(period):
                    assert int(dut.uio_oe.value) == 3, f"CRC{width} TX ended at symbol {index}"
                    assert int(dut.uio_out.value) == level, f"CRC{width} line mismatch at symbol {index}"
                    await FallingEdge(dut.clk)
            assert int(dut.uio_oe.value) == 0, f"CRC{width} TX sent extra symbols"


@cocotb.test()
async def test_hardware_usb_nrzi_crc_rx_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    period, ready, done = 40, 6, 7
    for width, buffer_data, wire_packet in USB_CRC_VECTORS:
        base = 64 - len(buffer_data)
        good_symbols = _line_symbols(wire_packet)
        # Flip a checksum bit in the unstuffed packet, then regenerate legal USB symbols.
        bad_crc = wire_packet[:-1] + bytes([wire_packet[-1] ^ 0x80])
        cases = [(0, good_symbols), (4, _line_symbols(bad_crc))]
        if wire_packet[-1] == 0xFC:
            cases.append((2, good_symbols[:-1] + [good_symbols[-2]]))
        for status, symbols in cases:
            program = Assembler()
            program.emit(data_seek(base), *configure_burst(period, rx=0, idle_high=True, lsb_first=True),
                         drive(1, 1, ready), burst_transfer(
                             len(buffer_data), timed_rx=True, nrzi=True, usb_stuff=True, usb_crc=width))
            program.target(branch_eq, "readback", status)
            program.emit(HALT)
            program.label("readback")
            for index, expected in enumerate(buffer_data):
                program.emit(data_read())
                program.target(branch_eq, f"received_{index}", expected)
                program.emit(HALT)
                program.label(f"received_{index}")
            program.emit(drive(1, 1, done), HALT)

            await host.reset()
            dut.uio_in.value = 1
            await host.start(program.assemble(), data=bytes([0xA5]) * 64, extended=True)
            for _ in range(12):
                await FallingEdge(dut.clk)
                if int(dut.uio_oe.value) & (1 << ready):
                    break
            else:
                raise AssertionError(f"CRC{width} RX did not arm")

            for level in symbols:
                dut.uio_in.value = level
                for _ in range(period):
                    assert int(dut.uio_oe.value) & 3 == 0
                    await FallingEdge(dut.clk)
            await ClockCycles(dut.clk, 40, rising=False)
            assert int(dut.uio_out.value) == (1 << ready) | (1 << done), (
                f"CRC{width} RX status or buffer data failed for expected status {status}")


@cocotb.test()
async def test_hardware_usb_nrzi_clock_recovery_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    period, ready, done, error = 40, 5, 6, 7
    data = bytes.fromhex("80 4B FF FF FF FF FF FF FF FF")
    _, levels = usb_host_waveform(data + bytes.fromhex("FE 70"))
    base = 64 - len(data)
    fast_jitter = (0, -40, 30, 20, -35, 40, -20)
    slow_jitter = (0, 40, -30, -20, 35, -40, 20)
    for recover, drift, jitter, phase_ns, idle_ns, expect_ok in (
        (False, 0, (0,), 3, 0, True),
        (False, 15_000, fast_jitter, 3, 0, False),
        (False, -15_000, slow_jitter, 11, 0, False),
        (True, 15_000, fast_jitter, 3, 0, True),
        (True, -15_000, slow_jitter, 11, 0, True),
        (True, 0, (0, 60, -65, 55, -55, 33, -35), 11, 80_000, True),
    ):
        if drift:
            nominal_end = usb_bit_boundary_ns(len(levels), 0, (0,))
            assert abs(usb_bit_boundary_ns(len(levels), drift, (0,)) - nominal_end) > 667
        program = Assembler()
        program.emit(data_seek(base), *configure_burst(period, rx=0, idle_high=True, lsb_first=True),
                     drive(1, 1, ready), burst_transfer(
                         len(data), timed_rx=True, nrzi=True, usb_stuff=True, usb_crc=16, rx_recover=recover))
        program.target(branch_eq, "readback", 0)
        program.target(jump, "reject")
        program.label("readback")
        for index, expected in enumerate(data):
            program.emit(data_read())
            program.target(branch_eq, f"received_{index}", expected)
            program.target(jump, "reject")
            program.label(f"received_{index}")
        program.emit(drive(1, 1, done), HALT)
        program.label("reject")
        program.emit(drive(1, 1, error), HALT)

        await host.reset()
        dut.uio_in.value = 1
        await host.start(program.assemble(), extended=True)
        for _ in range(12):
            await FallingEdge(dut.clk)
            if int(dut.uio_oe.value) == 1 << ready:
                break
        else:
            raise AssertionError("Buffered USB receiver did not arm")
        await Timer(idle_ns + phase_ns, unit="ns")
        assert int(dut.uio_out.value) == 1 << ready, "RX completed before start of packet"

        boundary = 0
        for index, level in enumerate(levels):
            dut.uio_in.value = level
            assert int(dut.uio_oe.value) & 3 == 0, "RX drove the USB lines"
            next_boundary = usb_bit_boundary_ns(index + 1, drift, jitter)
            await Timer(next_boundary - boundary, unit="ns")
            boundary = next_boundary
        await ClockCycles(dut.clk, 128, rising=False)
        expected = (1 << ready) | (1 << (done if expect_ok else error))
        assert int(dut.uio_out.value) == expected, f"USB RX outcome for {recover=}, {drift=}, {phase_ns=}"


async def send_buffered_usb_symbols(dut, levels, drift_ppm, *, inactive_until_eop=0):
    jitter = (0, 20, -25, 10, -15) if drift_ppm else (0,)
    start_ps = int(get_sim_time(unit="ps"))
    boundary_ns = 0
    for index, level in enumerate(levels):
        assert int(dut.uio_oe.value) & 3 == 0, "Device drove during the host packet"
        assert int(dut.uio_out.value) & inactive_until_eop == 0, "Address changed before status ACK EOP J"
        dut.uio_in.value = level
        next_boundary = usb_bit_boundary_ns(index + 1, drift_ppm, jitter)
        await Timer(next_boundary - boundary_ns, unit="ns")
        boundary_ns = next_boundary
    assert int(dut.uio_oe.value) & 3 == 0, "Device drove before the host released the bus"
    dut.uio_in.value = 1  # Idle pull-up after the host releases its drivers.
    eop_j_ps = start_ps + 1000 * usb_bit_boundary_ns(len(levels) - 1, drift_ppm, jitter)
    return eop_j_ps, int(get_sim_time(unit="ps"))


@cocotb.test()
async def test_hardware_usb_nrzi_framed_setup_ack_60mhz(dut):
    clock_ps, bit_clocks = 16_666, 40
    host = LoaderHost(dut, clock_ps=clock_ps)
    program, preload = usb_ls_buffered_setup(5, bytes.fromhex("8008000000000100"))
    token = _line_symbols(bytes.fromhex("802d05d0"))
    data = _line_symbols(bytes.fromhex("80c380080000000001003fc4"))
    bad_sync = _line_symbols(bytes.fromhex("002d05d0"))
    bad_pid = _line_symbols(bytes.fromhex("803d05d0"))
    bad_crc = _line_symbols(bytes.fromhex("80c380080000000001003f44"))
    ack = _line_symbols(bytes.fromhex("80d2")) + [0, 0, 1]
    eop = [0, 0, 1]

    for name, drift, token_wire, data_wire, error in (
        ("nominal", 0, token + eop, data + eop, None),
        ("fast", 15_000, token + eop, data + eop, None),
        ("slow", -15_000, token + eop, data + eop, None),
        ("bad SYNC", 0, bad_sync + eop, None, BUFFERED_SETUP_FRAME_ERROR),
        ("bad PID complement", 0, bad_pid + eop, None, BUFFERED_SETUP_FRAME_ERROR),
        ("short token EOP", 0, token + [0, 1, 1], None, BUFFERED_SETUP_FRAME_ERROR),
        ("premature SE0", 0, token + eop, data[:30] + eop, BUFFERED_SETUP_FRAME_ERROR),
        ("missing data EOP", 0, token + eop, data + [1, 1, 1], BUFFERED_SETUP_FRAME_ERROR),
        ("wrong EOP return", 0, token + eop, data + [0, 0, 2], BUFFERED_SETUP_FRAME_ERROR),
        ("long data EOP", 0, token + eop, data + [0, 0, 0, 1], BUFFERED_SETUP_FRAME_ERROR),
        ("bad data CRC", 0, token + eop, bad_crc + eop, BUFFERED_SETUP_ERROR),
    ):
        await host.reset()
        dut.uio_in.value = 1
        await host.start(program, data=preload, extended=True)
        for _ in range(16):
            await FallingEdge(dut.clk)
            if int(dut.uio_oe.value) & (1 << BUFFERED_SETUP_READY):
                break
        else:
            raise AssertionError("Framed SETUP program did not arm")

        response = []

        async def sample_device():
            while True:
                await FallingEdge(dut.clk)
                enables = int(dut.uio_oe.value) & 3
                levels = int(dut.uio_out.value) & 3
                if enables:
                    response.append((int(get_sim_time(unit="ps")) - clock_ps // 2, enables, levels))

        sampler = cocotb.start_soon(sample_device())
        try:
            await Timer(503, unit="ns")
            await send_buffered_usb_symbols(dut, token_wire, drift)
            await Timer(2100, unit="ns")
            assert not response, f"{name}: device drove before DATA0"
            if data_wire is not None:
                assert int(dut.uio_out.value) & (1 << BUFFERED_SETUP_TOKEN_OK), name
                eop_j, host_release = await send_buffered_usb_symbols(dut, data_wire, drift)
            await ClockCycles(dut.clk, 1100, rising=False)
        finally:
            sampler.cancel()

        flags = int(dut.uio_out.value)
        if error is not None:
            assert not response, f"{name}: invalid transaction elicited an ACK"
            assert flags & (1 << BUFFERED_SETUP_ERROR), name
            assert bool(flags & (1 << BUFFERED_SETUP_FRAME_ERROR)) == (error == BUFFERED_SETUP_FRAME_ERROR), name
            continue

        assert not flags & (1 << BUFFERED_SETUP_ERROR), name
        assert response, f"{name}: no ACK"
        start_ps = response[0][0]
        turnaround_ps = start_ps - eop_j
        assert start_ps >= host_release, f"{name}: host and device drove together"
        assert 2 * 2_000_000 / 3 <= turnaround_ps <= 6.5 * 2_000_000 / 3, (name, turnaround_ps)
        assert [levels for _, _, levels in response] == [level for level in ack for _ in range(bit_clocks)], name
        assert all(enables == 3 and at == start_ps + index * clock_ps
                   for index, (at, enables, _) in enumerate(response)), name
        assert int(dut.uio_oe.value) & 3 == 0, f"{name}: ACK driver did not release after J"
        dut._log.info("Buffered SETUP (%s): ACK turnaround %.1f ns", name, turnaround_ps / 1000)


async def check_buffered_descriptor_reply(dut, timing, expected, *, completion_mask=1 << BUFFERED_DESCRIPTOR_COMPLETE):
    clock_ps, bit_clocks = 16_666, 40
    complete = completion_mask
    for _ in range(260):
        await FallingEdge(dut.clk)
        if int(dut.uio_oe.value) & 3:
            break
    else:
        raise AssertionError(f"No device {expected.pid} response")
    start_ps = int(get_sim_time(unit="ps")) - clock_ps // 2
    host_eop_j, host_release = timing
    turnaround_ps = start_ps - host_eop_j
    assert start_ps >= host_release
    assert 2 * 2_000_000 / 3 <= turnaround_ps <= 6.5 * 2_000_000 / 3, (expected.pid, turnaround_ps)

    samples = []
    for _ in range(120 * bit_clocks):
        enables = int(dut.uio_oe.value) & 3
        if enables == 0:
            break
        assert enables == 3
        assert int(dut.uio_out.value) & complete == 0, "Transfer completed before status ACK release"
        samples.append(int(dut.uio_out.value) & 3)
        await FallingEdge(dut.clk)
    else:
        raise AssertionError("Device did not release the bus after EOP")

    assert len(samples) % bit_clocks == 0, "Partial response symbol"
    symbols = samples[::bit_clocks]
    assert samples == [level for level in symbols for _ in range(bit_clocks)], "J/K or EOP timing"
    assert symbols[-3:] == [0, 0, 1]
    previous, bits = 1, []
    for symbol in symbols[:-3]:
        assert symbol in (1, 2)
        bits.append(int(symbol == previous))
        previous = symbol
    assert decode_usb_bits(bits) == expected
    dut._log.info("Buffered GET_DESCRIPTOR %s (%d data bytes): turnaround %.1f ns",
                  expected.pid, len(expected.payload), turnaround_ps / 1000)


async def run_buffered_get_descriptor(dut, host, address, length, drift, *, fault=None,
                                      set_address_first=False, descriptor_types=(1,)):
    complete = 1 << BUFFERED_DESCRIPTOR_COMPLETE
    error = 1 << BUFFERED_SETUP_ERROR
    expected_descriptors = {
        1: bytes.fromhex("1201000100000008 0601000100000008 0601"),
        2: bytes.fromhex("0902120001010080 010904000000ff02 1000"),
    }
    ack_packet = bytes.fromhex("80d2")
    program, preload = usb_ls_buffered_get_device_descriptor(
        address, length, set_address_first=set_address_first, include_configuration=2 in descriptor_types)
    await host.reset()
    dut.uio_in.value = 1
    await host.start(program, data=preload, extended=True)
    for _ in range(16):
        await FallingEdge(dut.clk)
        if int(dut.uio_oe.value) & (1 << BUFFERED_SETUP_READY):
            break
    else:
        raise AssertionError("Buffered GET_DESCRIPTOR upload did not arm")

    async def send(packet, eop=(0, 0, 1), *, inactive_until_eop=0):
        # Include a J gap after the previous packet and start off the core-clock grid.
        await Timer(803, unit="ns")
        _, levels = usb_host_waveform(packet)
        return await send_buffered_usb_symbols(dut, levels + list(eop), drift,
                                               inactive_until_eop=inactive_until_eop)

    async def expect_silence():
        for _ in range(300):
            await FallingEdge(dut.clk)
            assert int(dut.uio_oe.value) & 3 == 0, "Invalid transfer elicited a reply"
        assert int(dut.uio_out.value) & (complete | error) == error

    if set_address_first:
        active = 1 << BUFFERED_ADDRESS_ACTIVE

        async def probe(target, address_active):
            await send(endpoint_zero_token(0x69, target))
            for _ in range(300):
                await FallingEdge(dut.clk)
                assert int(dut.uio_oe.value) & 3 == 0, f"Unexpected reply to IN at address {target}"
                assert bool(int(dut.uio_out.value) & active) == address_active

        await send(endpoint_zero_token(0x2D, 0))
        address_request = bytes((0, 5, address, 0, 0, 0, 0, 0))
        end = await send(bytes.fromhex("80c3") + address_request + _crc16(address_request))
        await check_buffered_descriptor_reply(dut, end, ReceivedPacket("ACK"))
        await probe(address, False)
        end = await send(endpoint_zero_token(0x69, 0))
        await check_buffered_descriptor_reply(dut, end, ReceivedPacket("DATA1"))
        assert int(dut.uio_out.value) & active == 0

        # A short EOP on ACK leaves the old address in use and permits status retry.
        await send(ack_packet, (0, 1, 1), inactive_until_eop=active)
        await probe(address, False)
        end = await send(endpoint_zero_token(0x69, 0))
        await check_buffered_descriptor_reply(dut, end, ReceivedPacket("DATA1"))
        assert int(dut.uio_out.value) & active == 0
        await send(ack_packet, inactive_until_eop=active)
        assert int(dut.uio_out.value) & active, "Address did not change after the valid status ACK"
        await probe(0, True)

    for transfer, descriptor_type in enumerate(descriptor_types, start=1):
        request = bytes((0x80, 0x06, 0, descriptor_type, 0, 0)) + length.to_bytes(2, "little")
        await send(endpoint_zero_token(0x2D, address))
        setup_end = await send(bytes.fromhex("80c3") + request + _crc16(request))
        await check_buffered_descriptor_reply(dut, setup_end, ReceivedPacket("ACK"))

        expected = expected_descriptors[descriptor_type][:length]
        for start in range(0, len(expected), 8):
            in_end = await send(endpoint_zero_token(0x69, address))
            pid = "DATA0" if start == 8 else "DATA1"
            await check_buffered_descriptor_reply(dut, in_end, ReceivedPacket(pid, expected[start:start + 8]))
            if fault == "bad host ACK":
                # A NAK where a host ACK is expected must not advance to the next data packet.
                await send(bytes.fromhex("805a"))
                await send(endpoint_zero_token(0x69, address))
                await expect_silence()
                return
            await send(ack_packet)

        await send(endpoint_zero_token(0xE1, address))
        status_pid = 0xC3 if fault == "status DATA0" else 0x4B
        status_crc = bytes.fromhex("0001") if fault == "bad status CRC" else _crc16(b"")
        status_eop = (0, 1, 1) if fault == "short status EOP" else (0, 0, 1)
        status_end = await send(bytes((0x80, status_pid)) + status_crc, status_eop)
        if fault is not None:
            await expect_silence()
            return
        await check_buffered_descriptor_reply(dut, status_end, ReceivedPacket("ACK"))
        await ClockCycles(dut.clk, 12, rising=False)
        flags = complete if transfer == len(descriptor_types) else 0
        assert int(dut.uio_out.value) & (complete | error) == flags
        assert int(dut.uio_oe.value) & 3 == 0


@cocotb.test()
async def test_hardware_usb_nrzi_framed_get_descriptor_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    for address, length, drift in ((0, 18, 0), (5, 18, -15_000), (5, 18, 15_000), (0, 8, 0), (5, 64, 0)):
        await run_buffered_get_descriptor(dut, host, address, length, drift)


@cocotb.test()
async def test_hardware_usb_nrzi_framed_get_descriptor_errors_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    for fault in ("bad host ACK", "status DATA0", "bad status CRC", "short status EOP"):
        await run_buffered_get_descriptor(dut, host, 0, 18, 0, fault=fault)


@cocotb.test()
async def test_hardware_usb_nrzi_framed_set_address_and_get_descriptor_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    for address, drift in ((5, 0), (42, -15_000), (113, 15_000)):
        await run_buffered_get_descriptor(dut, host, address, 18, drift, set_address_first=True)


@cocotb.test()
async def test_hardware_usb_nrzi_framed_set_address_and_both_descriptors_60mhz(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    for address, drift, order in ((5, 0, (1, 2)), (42, -15_000, (2, 1)), (113, 15_000, (1, 1, 2))):
        await run_buffered_get_descriptor(dut, host, address, 18, drift, set_address_first=True,
                                          descriptor_types=order)



class BufferedControlHost:
    """Drive the compact control responder through uploaded firmware and USB pins."""

    def __init__(self, dut, drift=0):
        self.dut = dut
        self.host = LoaderHost(dut, clock_ps=16_666)
        self.drift = drift
        self.address = 0

    async def start(self):
        await self.host.reset()
        self.dut.uio_in.value = 1
        program, data = buffered_control_program()
        assert len(program) <= 256 and len(data) + 10 <= 64
        await self.host.start(program, data=data, extended=True)
        await ClockCycles(self.dut.clk, 12, rising=False)
        assert int(self.dut.uio_out.value) & 16

    async def send(self, packet, *, corrupt=False):
        await Timer(803, unit="ns")
        if corrupt:
            packet = packet[:-1] + bytes([packet[-1] ^ 0x40])
        _, levels = usb_host_waveform(packet)
        return await send_buffered_usb_symbols(self.dut, levels + [0, 0, 1], self.drift)

    async def token(self, pid, address=None):
        return await self.send(endpoint_zero_token(pid, self.address if address is None else address))

    async def reply(self, end, pid, payload=b""):
        await check_buffered_descriptor_reply(self.dut, end, ReceivedPacket(pid,payload), completion_mask=0)

    async def setup(self, request):
        await self.token(0x2D)
        end = await self.send(bytes.fromhex("80c3") + request + _crc16(request))
        await self.reply(end, "ACK")

    async def status_in(self, *, ack=True):
        end = await self.token(0x69)
        await self.reply(end, "DATA1")
        if ack:
            await self.send(bytes.fromhex("80d2"))

    async def write(self, request):
        await self.setup(request)
        await self.status_in()

    async def status_out(self):
        await self.token(0xE1)
        end = await self.send(bytes.fromhex("804b0000"))
        await self.reply(end, "ACK")

    async def read(self, request, expected):
        await self.setup(request)
        for i in range(0,len(expected),8):
            end = await self.token(0x69)
            await self.reply(end, "DATA0" if i % 16 else "DATA1", expected[i:i+8])
            await self.send(bytes.fromhex("80d2"))
        await self.status_out()

    async def assign(self, address=5):
        await self.write(bytes((0,5,address,0,0,0,0,0)))
        self.address = address
        assert int(self.dut.uio_out.value) & 32

    async def configure(self, value=1):
        await self.write(bytes((0,9,value,0,0,0,0,0)))
        assert bool(int(self.dut.uio_out.value) & 64) == bool(value)

    async def silence(self, clocks=320):
        for _ in range(clocks):
            await FallingEdge(self.dut.clk)
            assert int(self.dut.uio_oe.value) & 3 == 0


@cocotb.test()
async def test_usb_buffered_final_01_set_configuration(dut):
    host = BufferedControlHost(dut)
    await host.start()
    await host.assign()
    await host.setup(bytes.fromhex("0009010000000000"))
    await host.status_in(ack=False)
    assert not int(dut.uio_out.value) & 64
    await host.silence(700)
    await host.status_in()
    assert int(dut.uio_out.value) & 64


@cocotb.test()
async def test_usb_buffered_final_02_get_configuration(dut):
    host = BufferedControlHost(dut)
    await host.start(); await host.assign()
    await host.read(bytes.fromhex("8008000000000100"), b"\0")
    await host.configure()
    await host.read(bytes.fromhex("8008000000000100"), b"\1")
    await host.configure(0)
    await host.read(bytes.fromhex("8008000000000100"), b"\0")


@cocotb.test()
async def test_usb_buffered_final_03_device_status(dut):
    host = BufferedControlHost(dut)
    await host.start(); await host.assign(); await host.configure()
    await host.read(bytes.fromhex("8000000000000200"), b"\0\0")


@cocotb.test()
async def test_usb_buffered_final_04_get_interface(dut):
    host = BufferedControlHost(dut)
    await host.start(); await host.assign(); await host.configure()
    await host.read(bytes.fromhex("810a000000000100"), b"\0")


@cocotb.test()
async def test_usb_buffered_final_05_set_interface(dut):
    host = BufferedControlHost(dut)
    await host.start(); await host.assign(); await host.configure()
    await host.write(bytes.fromhex("010b000000000000"))
    await host.read(bytes.fromhex("810a000000000100"), b"\0")


@cocotb.test()
async def test_usb_buffered_final_06_interface_status(dut):
    host = BufferedControlHost(dut)
    await host.start(); await host.assign(); await host.configure()
    await host.read(bytes.fromhex("8100000000000200"), b"\0\0")


@cocotb.test()
async def test_usb_buffered_final_07_endpoint_status(dut):
    host = BufferedControlHost(dut)
    await host.start(); await host.assign(); await host.configure()
    await host.read(bytes.fromhex("8200000000000200"), b"\0\0")


BUFFERED_DESCRIPTOR_FIXTURES = {
    1: bytes.fromhex("1201000100000008 0601000100000008 0601"),
    2: bytes.fromhex("0902120001010080 010904000000ff02 1000"),
}


async def buffered_descriptor_read(host, kind, length):
    request = bytes((0x80,6,0,kind,0,0)) + length.to_bytes(2,"little")
    await host.read(request, BUFFERED_DESCRIPTOR_FIXTURES[kind][:length])


@cocotb.test()
async def test_usb_buffered_final_08_variable_descriptor_lengths(dut):
    host = BufferedControlHost(dut)
    await host.start()
    await buffered_descriptor_read(host,1,8)
    await host.assign()
    for kind,length in ((2,9),(1,18),(2,64),(1,1),(2,256)):
        await buffered_descriptor_read(host,kind,length)


@cocotb.test()
async def test_usb_buffered_final_09_invalid_requests(dut):
    host = BufferedControlHost(dut)
    await host.start(); await host.assign(); await host.configure()
    await host.token(0x69,address=42)
    await host.silence()
    for unsupported in ("8006000300000400", "8006010100000800", "810a000001000100",
                        "8108000000000100", "010b010000000000", "0009010100000000"):
        # Unknown descriptor type/index, interface, recipient, alternate setting and config value.
        await host.setup(bytes.fromhex(unsupported))
        end = await host.token(0x69)
        await host.reply(end,"STALL")
    await host.token(0x2D)
    request = bytes.fromhex("0009000000000000")
    await host.send(bytes.fromhex("80c3") + request + _crc16(request),corrupt=True)
    await host.silence()
    assert int(dut.uio_out.value) & 64
    await host.read(bytes.fromhex("8008000000000100"), b"\1")


@cocotb.test()
async def test_usb_buffered_final_10_retransmissions(dut):
    host = BufferedControlHost(dut)
    await host.start(); await host.assign()
    await host.setup(bytes.fromhex("8006000100001200"))
    expected = BUFFERED_DESCRIPTOR_FIXTURES[1]
    end = await host.token(0x69); await host.reply(end,"DATA1",expected[:8])
    await host.silence(700)
    end = await host.token(0x69); await host.reply(end,"DATA1",expected[:8])
    await host.send(bytes.fromhex("80d2"))
    for start,pid in ((8,"DATA0"),(16,"DATA1")):
        end = await host.token(0x69); await host.reply(end,pid,expected[start:start+8])
        await host.send(bytes.fromhex("80d2"))
    await host.status_out()
    await host.status_out()  # Duplicate zero-length OUT after the device ACK is lost.
    await host.configure()


@cocotb.test()
async def test_usb_buffered_final_11_bus_reset(dut):
    host = BufferedControlHost(dut)
    await host.start(); await host.assign(); await host.configure()
    await Timer(1000,unit="ns")
    dut.uio_in.value = 0
    await Timer(10,unit="ms")
    assert int(dut.uio_out.value) & 96 == 0
    dut.uio_in.value = 1
    host.address = 0
    await Timer(1000,unit="ns")
    await buffered_descriptor_read(host,1,8)
    await host.assign(42); await host.configure()
    await host.read(bytes.fromhex("8008000000000100"),b"\1")


@cocotb.test()
async def test_usb_buffered_final_12_end_to_end_stress(dut):
    host = BufferedControlHost(dut)
    await host.start()
    await buffered_descriptor_read(host,1,8)
    await host.assign(113)
    host.drift = -15_000
    await buffered_descriptor_read(host,2,9)
    await buffered_descriptor_read(host,2,18)
    host.drift = 15_000
    await buffered_descriptor_read(host,1,18)
    await host.configure()
    for request,expected in (("8200000000000200",b"\0\0"),("8008000000000100",b"\1"),
                             ("810a000000000100",b"\0"),("8000000000000200",b"\0\0"),
                             ("8100000000000200",b"\0\0")):
        await host.read(bytes.fromhex(request),expected)
    await host.write(bytes.fromhex("010b000000000000"))
    await host.read(bytes.fromhex("810a000000000100"),b"\0")


@cocotb.test()
async def test_hardware_burst_rejects_invalid_request(dut):
    host = LoaderHost(dut)
    for address, period, config in (
        (63, 8, {"clock": 1, "tx": 2, "rx": 3}),  # Two bytes would wrap.
        (0, 8, {"clock": 1, "tx": 2, "rx": 2}),   # Conflicting pin assignments.
        (0, 3, {"clock": 1, "tx": 2, "rx": 3}),   # Too short for synchronized RX.
    ):
        program = Assembler()
        program.emit(data_seek(address), *configure_burst(period, **config), burst_transfer(2))
        program.target(branch_eq, "reported_fault", 1)
        program.emit(HALT)
        program.label("reported_fault")
        program.emit(drive(1, 1, pin=5), HALT)
        await host.reset()
        await host.start(program.assemble(), data=b"\xFF\x00", extended=True)
        for _ in range(24):
            await FallingEdge(dut.clk)
            assert int(dut.uio_oe.value) in (0, 1 << 5)
        assert int(dut.uio_out.value) == 1 << 5, "Burst did not report the fault"


class DhtHost:
    """Drive the host start pulse and decode the resolved single-wire response."""

    def __init__(self, dut, *, loader=None, pin=DHT_DATA, drive_input=None):
        self.dut = dut
        self.loader = loader if loader is not None else LoaderHost(dut, clock_ps=16_666)
        self.mask = 1 << pin
        self.drive_input = drive_input
        self.master_low = False
        self.device_low = False
        self.edges = []

    def resolve(self):
        mask = self.mask
        enables = int(self.dut.uio_oe.value)
        outputs = int(self.dut.uio_out.value)
        if self.drive_input is None:
            assert enables & ~mask == 0, "DHT enabled an unrelated pin"
        assert not (enables & outputs & mask), "DHT drove the bus high"
        low = bool(enables & mask)
        assert not (low and self.master_low), "DHT started driving before host release"
        if low != self.device_low:
            self.edges.append((int(get_sim_time(unit="ps")), low))
            self.device_low = low
        level = int(not (self.master_low or low))
        if self.drive_input is None:
            self.dut.uio_in.value = level * mask
        else:
            self.drive_input(level)

    async def watch(self, signal):
        while True:
            await signal.value_change
            await Timer(1, unit="ps")
            self.resolve()

    def master(self, low):
        self.master_low = low
        self.resolve()

    async def upload(self, image):
        words, data = image
        assert len(words) <= 256 and len(data) <= 64
        await self.loader.reset()
        self.master(False)
        await self.loader.start(words, data=data, extended=True)
        await Timer(20, unit="us")
        assert int(self.dut.uio_oe.value) == 0

    async def start(self, low_us, phase_ps=4_167):
        await FallingEdge(self.dut.clk)
        await Timer(phase_ps, unit="ps")
        self.master(True)
        self.started_ps = int(get_sim_time(unit="ps"))
        await Timer(low_us, unit="us")
        self.master(False)
        return int(get_sim_time(unit="ps"))

    async def reject(self, low_us):
        before = len(self.edges)
        await self.start(low_us)
        await Timer(200, unit="us")
        assert len(self.edges) == before, "DHT responded to a short start pulse"

    async def interrupt_turnaround(self, low_us):
        before = len(self.edges)
        await self.start(low_us)
        await Timer(8, unit="us")
        self.master(True)
        await Timer(60, unit="us")
        self.master(False)
        await Timer(200, unit="us")
        assert len(self.edges) == before, "DHT responded after the host reasserted low during turnaround"

    async def read(self, low_us, *, phase_ps=4_167, capture=None):
        before = len(self.edges)
        released = await self.start(low_us, phase_ps)
        await Timer(5_500, unit="us")
        edges = self.edges[before:]
        assert len(edges) == 84, f"Expected response, 40 data pulses and trailing low; got {len(edges)} edges"
        assert [level for _, level in edges] == [True, False] * 42
        times = [time for time, _ in edges]
        delay = (times[0] - released) / 1_000_000
        response_low = (times[1] - times[0]) / 1_000_000
        response_high = (times[2] - times[1]) / 1_000_000
        assert abs(delay - 30) < 0.5, delay
        assert abs(response_low - 80) < 0.1, response_low
        assert abs(response_high - 80) < 0.5, response_high

        bits = []
        lows, highs = [], []
        for bit in range(40):
            index = 2 + 2 * bit
            low = (times[index + 1] - times[index]) / 1_000_000
            high = (times[index + 2] - times[index + 1]) / 1_000_000
            assert abs(low - 50) < 0.1, f"Data bit {bit} low {low:.3f} us"
            value = int(high > 50)
            assert abs(high - (70 if value else 26)) < 0.5, f"Data bit {bit} high {high:.3f} us"
            bits.append(value)
            lows.append(low)
            highs.append(high)
        assert abs((times[-1] - times[-2]) / 1_000_000 - 50) < 0.1
        assert not self.device_low and (int(self.dut.uio_oe.value) & self.mask) == 0
        frame = bytes(int("".join(str(bit) for bit in bits[index:index + 8]), 2)
                      for index in range(0, 40, 8))
        assert frame[4] == sum(frame[:4]) & 255, f"Invalid DHT checksum: {frame.hex()}"
        self.dut._log.info(
            "DHT %d us host pulse: %s, response %.3f/%.3f us, delay %.3f us, "
            "data lows %.3f..%.3f us, highs %.3f..%.3f us",
            low_us, frame.hex(" "), response_low, response_high, delay,
            min(lows), max(lows), min(highs), max(highs),
        )
        if capture is not None:
            # Save the sparse measured pin transitions for plotting; the FST
            # waveform also contains the core clock and actual RTL signals.
            rows = [(self.started_ps - 1, 0, 0, 1), (self.started_ps, 1, 0, 0),
                    (released, 0, 0, 1)]
            rows.extend((time, 0, int(level), int(not level)) for time, level in edges)
            capture.parent.mkdir(parents=True, exist_ok=True)
            capture.write_text("time_ps,host_low,sensor_low,bus\n" + "\n".join(
                ",".join(str(value) for value in row) for row in rows
            ) + "\n", encoding="ascii")
        return frame


@cocotb.test()
async def test_dht11_60mhz(dut):
    host = DhtHost(dut)
    monitors = [cocotb.start_soon(host.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    try:
        await host.upload(dht_sensor(model="dht11", humidity_tenths=552, temperature_tenths=247))
        await host.reject(1_000)
        assert await host.read(18_000) == bytes.fromhex("3702180758")
    finally:
        for monitor in monitors:
            monitor.cancel()


@cocotb.test()
async def test_dht22_60mhz(dut):
    host = DhtHost(dut)
    monitors = [cocotb.start_soon(host.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    try:
        await host.upload(dht_sensor(model="dht22", humidity_tenths=658, temperature_tenths=-123))
        await host.reject(200)
        assert await host.read(800, phase_ps=12_499) == bytes.fromhex("0292807b8f")
        # Exercise every nibble addition and repeated checksum overflow using
        # arbitrary payload bytes, independent of realistic sensor ranges.
        await host.upload(dht_response(b"\xff" * 4, model="dht22"))
        assert await host.read(1_000) == bytes.fromhex("fffffffffc")
    finally:
        for monitor in monitors:
            monitor.cancel()


@cocotb.test()
async def test_dht11_repeated_boundary_60mhz(dut):
    host = DhtHost(dut)
    monitors = [cocotb.start_soon(host.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    try:
        # Encoding boundaries supplied by the generator, independent of a
        # particular physical DHT11 sensor's calibrated humidity range.
        await host.upload(dht_sensor(model="dht11", humidity_tenths=1000, temperature_tenths=500))
        await host.reject(17_990)
        expected = bytes.fromhex("6400320096")
        assert await host.read(18_000, phase_ps=1, capture=Path("output/dht11_waveform.csv")) == expected
        await host.reject(500)
        assert await host.read(20_000, phase_ps=12_499) == expected
    finally:
        for monitor in monitors:
            monitor.cancel()


@cocotb.test()
async def test_dht22_repeated_timing_60mhz(dut):
    host = DhtHost(dut)
    monitors = [cocotb.start_soon(host.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    try:
        await host.upload(dht_sensor(model="dht22", humidity_tenths=0, temperature_tenths=-400))
        await host.reject(790)
        await host.reject(400)
        await host.reject(400)
        await host.interrupt_turnaround(1_000)
        expected = bytes.fromhex("0000819011")
        for width, phase in ((800, 1), (900, 4_167), (1_200, 8_333), (2_000, 12_499)):
            capture = Path("output/dht22_waveform.csv") if width == 800 else None
            assert await host.read(width, phase_ps=phase, capture=capture) == expected
    finally:
        for monitor in monitors:
            monitor.cancel()


@cocotb.test()
async def test_dht_payload_boundaries_60mhz(dut):
    host = DhtHost(dut)
    monitors = [cocotb.start_soon(host.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    try:
        await host.upload(dht_sensor(model="dht22", humidity_tenths=1000, temperature_tenths=800))
        assert await host.read(1_000) == bytes.fromhex("03e803200e")
        rng = Random(0xD4722)
        vectors = [bytes(4), bytes.fromhex("01fe807f"), bytes(rng.randrange(256) for _ in range(4))]
        for payload in vectors:
            await host.upload(dht_response(payload, model="dht22"))
            assert await host.read(1_000) == payload + bytes([sum(payload) & 255])
    finally:
        for monitor in monitors:
            monitor.cancel()


class OneWireHost:
    """Resolve a pulled-up open-drain bus and record every device pull-low pulse."""

    def __init__(self, dut):
        self.dut = dut
        self.loader = LoaderHost(dut, clock_ps=16_666)
        self.master_low = False
        self.device_low = False
        self.edges = []

    def resolve(self):
        dq = 1 << ONEWIRE_DQ
        selected = 1 << ONEWIRE_SELECTED
        enables = int(self.dut.uio_oe.value)
        outputs = int(self.dut.uio_out.value)
        assert enables & ~(dq | selected | ONEWIRE_CRC_FEEDBACK) == 0
        assert not (enables & outputs & dq), "1-Wire target drove the bus high"
        low = bool(enables & dq)
        if low != self.device_low:
            self.edges.append((int(get_sim_time(unit="ps")), low))
            self.device_low = low
        self.dut.uio_in.value = (0 if self.master_low or low else dq) | (outputs & enables & ONEWIRE_CRC_FEEDBACK)

    async def watch(self, signal):
        while True:
            await signal.value_change
            await Timer(1, unit="ps")
            self.resolve()

    def master(self, low):
        self.master_low = low
        self.resolve()

    @property
    def selected(self):
        return bool(int(self.dut.uio_out.value) & (1 << ONEWIRE_SELECTED))

    async def upload(self, serial, *, alarm=False, sensor=False, **options):
        await self.loader.reset()
        self.master(False)
        words, data = ds18b20_sensor(serial, alarm=alarm, **options) if sensor else ds18b20_rom(serial, alarm=alarm)
        assert len(words) <= 256 and len(data) == (36 if sensor else 8)
        await self.loader.start(words, data=data, extended=True)
        await Timer(10, unit="us")
        assert not self.device_low and not self.selected

    async def reset_bus(self, duration=480, phase_ps=4_167):
        await Timer(phase_ps, unit="ps")
        self.master(True)
        await Timer(duration, unit="us")
        self.master(False)
        released_ps = int(get_sim_time(unit="ps"))
        index = len(self.edges)
        await Timer(15, unit="us")
        assert not self.device_low, "Presence started before 15 us"
        await Timer(45, unit="us")
        assert self.device_low, "Presence missing by 60 us"
        await Timer(180, unit="us")
        assert not self.device_low
        await Timer(240, unit="us")
        pulses = self.edges[index:]
        assert len(pulses) == 2 and pulses[0][1] and not pulses[1][1], pulses
        delay = (pulses[0][0] - released_ps) / 1_000_000
        width = (pulses[1][0] - pulses[0][0]) / 1_000_000
        assert 15 <= delay <= 60 and 60 <= width <= 240
        assert abs(delay - 30) < 0.20 and abs(width - 120) < 0.02
        assert not self.selected
        self.dut._log.info("1-Wire reset %d us: presence delay %.4f us, width %.4f us",
                           duration, delay, width)

    async def write_bit(self, bit, *, low_us=None, recovery_us=2):
        low_us = (6 if bit else 60) if low_us is None else low_us
        start = len(self.edges)
        self.master(True)
        await Timer(low_us, unit="us")
        self.master(False)
        await Timer(max(60 - low_us, 0) + recovery_us, unit="us")
        assert len(self.edges) == start, "Target drove during a master write slot"

    async def write_byte(self, byte, *, alternate=False):
        for index in range(8):
            bit = (byte >> index) & 1
            low = ((1, 15)[index % 2] if bit else (60, 110)[index % 2]) if alternate else None
            await self.write_bit(bit, low_us=low)

    async def read_bit(self, *, init_us=6, slot_us=62):
        start = len(self.edges)
        started_ps = int(get_sim_time(unit="ps"))
        self.master(True)
        await Timer(init_us, unit="us")
        self.master(False)
        await Timer(15 - init_us, unit="us")
        value = int(not self.device_low)
        await Timer(slot_us - 15, unit="us")
        assert not self.device_low, "Device extended a read slot"
        pulses = self.edges[start:]
        if value == 0:
            assert len(pulses) == 2 and pulses[0][1] and not pulses[1][1]
            delay = (pulses[0][0] - started_ps) / 1_000_000
            width = (pulses[1][0] - pulses[0][0]) / 1_000_000
            assert 0 <= delay < 15
            assert abs(width - 45) < 0.02
        else:
            assert not pulses, "Unexpected pull-low pulse in a read-one slot"
        return value

    async def read_bytes(self, count):
        result = bytearray()
        for byte in range(count):
            value = 0
            for bit in range(8):
                value |= (await self.read_bit(init_us=(1, 6)[bit % 2])) << bit
            result.append(value)
        return bytes(result)

    async def read_rom(self):
        return await self.read_bytes(8)

    async def search(self, command, expected):
        await self.write_byte(command, alternate=True)
        for byte in expected:
            for index in range(8):
                bit = (byte >> index) & 1
                assert await self.read_bit(init_us=1) == bit
                assert await self.read_bit(init_us=6) == 1 - bit
                await self.write_bit(bit, low_us=15 if bit else 60)
        assert not self.selected


def check_onewire_rom_crc(rom):
    # Independent MSB-oriented long division over the LSB-first wire stream.
    remainder = int("".join(f"{byte:08b}"[::-1] for byte in rom), 2)
    while remainder.bit_length() > 8:
        remainder ^= 0x131 << (remainder.bit_length() - 9)
    assert remainder == 0


@cocotb.test()
async def test_onewire_reset_read_rom_60mhz(dut):
    host = OneWireHost(dut)
    monitors = [cocotb.start_soon(host.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    serial = bytes.fromhex("0123456789ab")
    expected = bytes.fromhex("280123456789ab33")
    try:
        await host.upload(serial, sensor=True)
        for low in (120, 400):
            start = len(host.edges)
            host.master(True)
            await Timer(low, unit="us")
            host.master(False)
            await Timer(500, unit="us")
            assert len(host.edges) == start, "A short low pulse triggered presence"
        await host.reset_bus(480)
        await host.write_byte(0x33, alternate=True)
        actual = await host.read_rom()
        assert actual == expected
        check_onewire_rom_crc(actual)
        assert host.selected
        await host.reset_bus(960, phase_ps=12_499)
        await host.write_byte(0x33)
        assert await host.read_bit() == 0
        # A new reset can interrupt the ROM transmission, even in a zero slot.
        await host.reset_bus(500, phase_ps=8_331)
        await host.write_byte(0x33)
        assert await host.read_rom() == expected
    finally:
        for monitor in monitors:
            monitor.cancel()


@cocotb.test()
async def test_onewire_match_skip_60mhz(dut):
    host = OneWireHost(dut)
    monitors = [cocotb.start_soon(host.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    expected = bytes.fromhex("28001122334455a6")
    try:
        await host.upload(expected[1:7])
        await host.reset_bus()
        await host.write_byte(0xCC)
        assert host.selected
        for candidate in (expected, bytes([expected[0] ^ 1]) + expected[1:],
                          expected[:-1] + bytes([expected[-1] ^ 1])):
            await host.reset_bus(500)
            await host.write_byte(0x55, alternate=True)
            for byte in candidate:
                await host.write_byte(byte)
            assert host.selected == (candidate == expected)
            assert await host.read_bit() == 1  # No function response in this checkpoint.
        await host.reset_bus()
        await host.write_byte(0x55)
        await host.write_byte(expected[0])
        await host.reset_bus()  # Interrupt Match ROM.
        await host.write_byte(0x99)
        assert not host.selected and await host.read_bit() == 1
        await host.reset_bus()
        await host.write_byte(0xCC)
        assert host.selected
    finally:
        for monitor in monitors:
            monitor.cancel()


@cocotb.test()
async def test_onewire_search_rom_60mhz(dut):
    host = OneWireHost(dut)
    monitors = [cocotb.start_soon(host.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    expected = bytes.fromhex("28fedcba98765421")
    try:
        await host.upload(expected[1:7], sensor=True)
        await host.reset_bus()
        await host.search(0xF0, expected)
        assert await host.read_bit() == 1
        # A discovered address must be usable for function commands without a new upload.
        await host.reset_bus()
        await host.write_byte(0x55)
        for byte in expected:
            await host.write_byte(byte)
        assert host.selected
        await host.write_byte(0xBE)
        packet = await host.read_bytes(9)
        assert packet[:8] == bytes.fromhex("50054b467fff0c10")
        check_onewire_rom_crc(packet)
        await host.reset_bus()
        await host.write_byte(0xF0)
        assert await host.read_bit() == 0
        assert await host.read_bit() == 1
        await host.write_bit(1)  # Choose the wrong branch at the first ROM bit.
        assert await host.read_bit() == 1
        assert await host.read_bit() == 1
        await host.reset_bus()
        await host.write_byte(0xEC)
        assert await host.read_bit() == 1
        assert await host.read_bit() == 1
        await host.upload(expected[1:7], sensor=True, alarm=True)
        await host.reset_bus()
        await host.search(0xEC, expected)
        await host.reset_bus()
        await host.write_byte(0xF0)
        assert await host.read_bit() == 0
        await host.reset_bus()  # Interrupt the search before the complement.
        await host.write_byte(0xCC)
        assert host.selected
    finally:
        for monitor in monitors:
            monitor.cancel()


@cocotb.test()
async def test_onewire_scratchpad_60mhz(dut):
    host = OneWireHost(dut)
    monitors = [cocotb.start_soon(host.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    serial = bytes.fromhex("0123456789ab")

    async def command(code, data=()):
        await host.reset_bus()
        await host.write_byte(0xCC)
        assert host.selected
        await host.write_byte(code)
        for byte in data:
            await host.write_byte(byte)

    async def scratch(expected):
        await command(0xBE)
        packet = await host.read_bytes(9)
        assert packet[:8] == expected, packet.hex()
        check_onewire_rom_crc(packet)
        assert await host.read_bit() == 1

    try:
        await host.upload(serial, sensor=True)
        await host.reset_bus()
        await host.write_byte(0x33)
        rom = await host.read_rom()
        assert rom == bytes.fromhex("280123456789ab33")
        await scratch(bytes.fromhex("50054b467fff0c10"))
        await command(0x4E, (0x12, 0xE0, 0x20))
        await scratch(bytes.fromhex("500512e03fff0c10"))
        await command(0x48)
        await command(0x4E, (0x71, 0x06, 0x60))
        await scratch(bytes.fromhex("500571067fff0c10"))
        await command(0xB8)
        assert await host.read_bit() == 1
        await scratch(bytes.fromhex("500512e03fff0c10"))
        await command(0xB4)
        assert await host.read_bit() == 1
        await host.reset_bus()
        await host.write_byte(0x55)
        for byte in rom:
            await host.write_byte(byte)
        assert host.selected
        await host.write_byte(0xBE)
        packet = await host.read_bytes(9)
        assert packet[:8] == bytes.fromhex("500512e03fff0c10")
        check_onewire_rom_crc(packet)
        await host.reset_bus()
        await host.write_byte(0x55)
        for byte in bytes([rom[0] ^ 1]) + rom[1:]:
            await host.write_byte(byte)
        assert not host.selected
        await host.write_byte(0xBE)
        assert await host.read_bytes(1) == b"\xff"
    finally:
        for monitor in monitors:
            monitor.cancel()


@cocotb.test()
async def test_onewire_conversion_60mhz(dut):
    host = OneWireHost(dut)
    monitors = [cocotb.start_soon(host.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    conversion_us = 8000
    raw = -161

    async def command(code, data=()):
        await host.reset_bus()
        await host.write_byte(0xCC)
        await host.write_byte(code)
        for byte in data:
            await host.write_byte(byte)

    try:
        await host.upload(bytes.fromhex("0123456789ab"), sensor=True,
                          temperature_raw=raw, conversion_us=conversion_us)
        for resolution in range(9, 13):
            config = 0x1F | ((resolution - 9) << 5)
            await command(0x4E, (0x4B, 0x46, config))
            await command(0x44)
            started = int(get_sim_time(unit="ps"))
            assert await host.read_bit(init_us=1) == 0
            expected_us = conversion_us // (1 << (12 - resolution))
            # Probe before and after the resolution-dependent deadline.
            await Timer(expected_us - 200, unit="us")
            assert await host.read_bit(init_us=6) == 0
            await Timer(250, unit="us")
            assert await host.read_bit(init_us=1) == 1
            elapsed = (int(get_sim_time(unit="ps")) - started) / 1_000_000
            dut._log.info("1-Wire %d-bit conversion ready by %.1f us (nominal %d us)",
                          resolution, elapsed, expected_us)
            await command(0xBE)
            packet = await host.read_bytes(9)
            expected_raw = (raw & 0xFFFF) & ~((1 << (12 - resolution)) - 1)
            assert packet[:2] == expected_raw.to_bytes(2, "little"), packet.hex()
            assert packet[2:8] == bytes([0x4B, 0x46, config, 0xFF, 0x0C, 0x10])
            check_onewire_rom_crc(packet)
        # Reset while the conversion is active; the deadline still advances.
        await command(0x44)
        assert await host.read_bit() == 0
        await host.reset_bus()
        await Timer(conversion_us, unit="us")
        await command(0xBE)
        packet = await host.read_bytes(9)
        assert packet[:2] == (raw & 0xFFFF).to_bytes(2, "little")
        check_onewire_rom_crc(packet)
    finally:
        for monitor in monitors:
            monitor.cancel()


@cocotb.test()
async def test_onewire_conversion_interrupted_60mhz(dut):
    host = OneWireHost(dut)
    monitors = [cocotb.start_soon(host.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]

    async def read_scratchpad():
        await host.reset_bus()
        await host.write_byte(0xCC)
        await host.write_byte(0xBE)
        packet = await host.read_bytes(9)
        check_onewire_rom_crc(packet)
        return packet

    try:
        await host.upload(bytes.fromhex("0123456789ab"), sensor=True,
                          temperature_raw=401, conversion_us=8000)
        await host.reset_bus()
        await host.write_byte(0xCC)
        await host.write_byte(0x44)
        assert await host.read_bit() == 0
        # Reset while busy and read the previous value before the deadline.
        packet = await read_scratchpad()
        assert packet[:2] == b"\x50\x05"
        await Timer(8000, unit="us")
        # The distinct new value proves reset did not cancel the conversion.
        packet = await read_scratchpad()
        assert packet[:2] == b"\x91\x01"
        assert packet[2:8] == bytes.fromhex("4b467fff0c10")
    finally:
        for monitor in monitors:
            monitor.cancel()


class JtagHost:
    """Drive an external TCK and check the target against the TAP state diagram."""

    # Successors for TMS=0 and TMS=1, independent of the assembled branches.
    successors = {
        "reset": ("idle", "reset"),
        "idle": ("idle", "select_dr"),
        "select_dr": ("capture_dr", "select_ir"),
        "capture_dr": ("shift_dr", "exit1_dr"),
        "shift_dr": ("shift_dr", "exit1_dr"),
        "exit1_dr": ("pause_dr", "update_dr"),
        "pause_dr": ("pause_dr", "exit2_dr"),
        "exit2_dr": ("shift_dr", "update_dr"),
        "update_dr": ("idle", "select_dr"),
        "select_ir": ("capture_ir", "reset"),
        "capture_ir": ("shift_ir", "exit1_ir"),
        "shift_ir": ("shift_ir", "exit1_ir"),
        "exit1_ir": ("pause_ir", "update_ir"),
        "pause_ir": ("pause_ir", "exit2_ir"),
        "exit2_ir": ("shift_ir", "update_ir"),
        "update_ir": ("idle", "select_dr"),
    }

    def __init__(self, dut):
        self.dut = dut
        self.loader = LoaderHost(dut, clock_ps=16_666)
        self.low_ps = self.high_ps = 500_000
        self.jitter = Random(0x7C4)
        self.jitter_ps = 0
        self.last_tdo_change = None
        self.delays, self.setup, self.hold = [], [], []

    async def watch_tdo(self, signal):
        while True:
            await signal.value_change
            self.last_tdo_change = get_sim_time(unit="ps")

    async def upload(self, idcode):
        await self.loader.reset()
        words, data = jtag_tap(idcode)
        await self.loader.start(words, data=data, extended=True)
        await Timer(500, unit="ns")
        self.state = "reset"
        self.idcode = idcode
        self.instruction = 1
        self.cycles = 0
        assert self.tdo() is None

    def tdo(self):
        enables = int(self.dut.uio_oe.value)
        assert enables in (0, 0x08), f"Unexpected output enables {enables:#x}"
        return (int(self.dut.uio_out.value) >> 3) & 1 if enables else None

    def check_scan_edge(self, tdi, tdo):
        # Model the serial path as an integer shift register, independently of
        # the firmware's byte cursors. The last bit shifts even when TMS is high.
        if self.state == "reset":
            self.instruction = 1
        elif self.state == "capture_ir":
            self.shift_value, self.width = 1, 4
        elif self.state == "update_ir":
            self.instruction = self.shift_value
        elif self.state == "capture_dr":
            if self.instruction == 1:
                self.shift_value, self.width = self.idcode, 32
            else:
                self.shift_value, self.width = 0, 1
        elif self.state in ("shift_ir", "shift_dr"):
            assert tdo == self.shift_value & 1, (
                f"TCK {self.cycles}, {self.state}, IR={self.instruction:#x}, "
                f"register={self.shift_value:#x}, TDO={tdo}"
            )
            self.shift_value = (self.shift_value >> 1) | (tdi << (self.width - 1))

    async def tick(self, tms, tdi=0):
        # TCK, TMS, TDI and TDO are uio[0], [1], [2] and [3] respectively.
        low_ps, high_ps = self.low_ps, self.high_ps
        if self.jitter_ps:
            low_ps += self.jitter.randint(-self.jitter_ps, self.jitter_ps)
            high_ps += self.jitter.randint(-self.jitter_ps, self.jitter_ps)
        previous = self.tdo()
        pins = (tms << 1) | (tdi << 2)
        fall_ps = get_sim_time(unit="ps")
        self.dut.uio_in.value = pins
        await Timer(25, unit="ns")
        assert self.tdo() == previous, "TDO changed before the synchronized fall"
        await Timer(50, unit="ns")
        bit = self.tdo()
        shifting = self.state in ("shift_ir", "shift_dr")
        assert (bit is not None) == shifting, f"TDO ownership in {self.state}"
        await Timer(low_ps - 75_000, unit="ps")
        assert self.tdo() == bit, "TDO changed before the sampling edge"
        if self.last_tdo_change is not None and self.last_tdo_change >= fall_ps:
            delay_ps = self.last_tdo_change - fall_ps
            assert 25_000 <= delay_ps <= 75_000, f"TDO changed {delay_ps} ps after TCK fell"
            self.delays.append(delay_ps)
            self.setup.append(low_ps - delay_ps)
            self.hold.append(self.last_tdo_change - self.rise_ps)
        self.rise_ps = fall_ps + low_ps
        self.dut.uio_in.value = pins | 1
        self.cycles += 1
        self.check_scan_edge(tdi, bit)
        self.state = self.successors[self.state][tms]
        await Timer(high_ps, unit="ps")
        assert self.tdo() == bit, "TDO changed during TCK high"
        return bit

    async def route(self, tms_bits):
        for tms in tms_bits:
            await self.tick(int(tms))

    async def scan(self, register, value, width):
        assert self.state in ("idle", "update_ir", "update_dr")
        await self.route("1100" if register == "ir" else "100")
        result = 0
        for index in range(width):
            bit = await self.tick(int(index == width - 1), (value >> index) & 1)
            result |= bit << index
        await self.route("10")  # Exit1 -> Update -> Idle
        return result

    async def pause(self, rng, *, resume=True):
        """Take Exit1 through Pause and Exit2 while toggling unrelated TDI."""
        assert self.state in ("exit1_ir", "exit1_dr")
        for _ in range(rng.randint(2, 12)):
            await self.tick(0, rng.getrandbits(1))
        await self.tick(1, rng.getrandbits(1))
        await self.tick(int(not resume), rng.getrandbits(1))


@cocotb.test()
async def test_jtag_idcode_60mhz(dut):
    host = JtagHost(dut)
    for idcode in (0x1A2B3C4D, 0xD0E1F203):
        await host.upload(idcode)
        await host.route("111110")
        assert await host.scan("dr", 0, 32) == idcode
        # A longer chain must return TDI after 32 clocks, across two wraps.
        pattern = 0x15A037E214EC958B6D
        assert await host.scan("dr", pattern, 101) == idcode | (pattern << 32)
        assert await host.scan("dr", 0xFFFFFFFF, 32) == idcode

    # Include the output-enable edges at the ends of each scan.
    monitors = [cocotb.start_soon(host.watch_tdo(pin)) for pin in (dut.uio_out, dut.uio_oe)]
    try:
        await check_jtag_clock_variation(host)
    finally:
        for monitor in monitors:
            monitor.cancel()


async def check_jtag_clock_variation(host):
    # Keep the TAP in Idle between profiles. Exercise the longest continuous
    # IDCODE path (cursor wrap) three times per scan, without pause cycles.
    rng = Random(0x7C5)
    for period_ps, duty, jitter_ps in (
        (366_704, 50, 0),  # 2.727 MHz, symmetric TCK
        (374_160, 50, 0),  # Both pulses at the 2.5 MHz profile minimum
        (396_000, 48, 3_000), (396_000, 52, 3_000),
        (400_000, 50, 3_000),
        (404_000, 48, 3_000), (404_000, 52, 3_000),
    ):
        host.high_ps = period_ps * duty // 100
        host.low_ps = period_ps - host.high_ps
        host.jitter_ps = jitter_ps
        host.delays.clear()
        host.setup.clear()
        host.hold.clear()
        for phase_ps in (0, 4_166, 8_333, 12_499):
            # Align the first falling edge relative to the next core clock.
            await FallingEdge(host.dut.clk)
            if phase_ps:
                await Timer(phase_ps, unit="ps")
            await host.route("111110")
            assert await host.scan("ir", 0xF, 4) == 1
            bypass = rng.getrandbits(17)
            assert await host.scan("dr", bypass, 18) == bypass << 1
            assert await host.scan("ir", 1, 4) == 1
            pattern = rng.getrandbits(69)
            assert await host.scan("dr", pattern, 101) == (pattern << 32) | host.idcode
        assert min(host.setup) >= 100_000 and min(host.hold) >= 200_000
        host.dut._log.info(
            "JTAG period %d ps, high %d%%, jitter +/- %d ps: TDO %d..%d ps, "
            "min setup %d ps, min hold %d ps", period_ps, duty, jitter_ps,
            min(host.delays), max(host.delays), min(host.setup), min(host.hold),
        )


@cocotb.test()
async def test_jtag_bypass_60mhz(dut):
    host = JtagHost(dut)
    await host.upload(0x1A2B3C4D)
    await host.route("111110")
    for instruction in (0xF, 0x6):
        assert await host.scan("ir", instruction, 4) == 0b0001
        # End the second scan with a one. Capture-DR must clear it for the third.
        for pattern in (0x96B5, 0x1FFFF, 0x0000):
            assert await host.scan("dr", pattern, 17) == (pattern & 0xFFFF) << 1
    assert await host.scan("ir", 0x1, 4) == 0b0001
    assert await host.scan("dr", 0, 32) == 0x1A2B3C4D


@cocotb.test()
async def test_jtag_tap_reset_60mhz(dut):
    host = JtagHost(dut)
    await host.upload(0x89ABCDEF)
    await host.route("0")
    # Find one route from Idle to each of the 16 states, including both pauses.
    paths = {"idle": ""}
    pending = ["idle"]
    for state in pending:
        for tms, destination in enumerate(host.successors[state]):
            if destination not in paths:
                paths[destination] = paths[state] + str(tms)
                pending.append(destination)
    assert len(paths) == 16
    for state, path in paths.items():
        assert await host.scan("ir", 0xF, 4) == 1
        await host.route(path)
        assert host.state == state
        await host.route("11111")
        assert host.state == "reset"
        await host.tick(0)
        assert await host.scan("dr", 0, 32) == 0x89ABCDEF, f"Reset from {state}"


@cocotb.test()
async def test_jtag_randomized_scans_60mhz(dut):
    rng = Random(0x5CA1)
    host = JtagHost(dut)
    idcode = rng.getrandbits(32) | 1
    await host.upload(idcode)
    await host.route("111110")
    instructions = list(range(16))
    rng.shuffle(instructions)
    for instruction in instructions:
        # Incoming bits ahead of the last four simulate another device in the
        # chain. Only the final four bits may select the next data register.
        prefix_width = rng.randint(1, 19)
        prefix = rng.getrandbits(prefix_width)
        value = (instruction << prefix_width) | prefix
        assert await host.scan("ir", value, prefix_width + 4) == (prefix << 4) | 1
        for width in (1, 32, rng.randint(65, 130)):
            value = rng.getrandbits(width)
            expected = (value << 32) | idcode if instruction == 1 else value << 1
            assert await host.scan("dr", value, width) == expected & ((1 << width) - 1)


@cocotb.test()
async def test_jtag_pause_resume_60mhz(dut):
    rng = Random(0xA115E)
    host = JtagHost(dut)
    idcode = rng.getrandbits(32) | 1
    await host.upload(idcode)
    await host.route("0")
    for instruction in (0xF, 0x1, 0xF, 0x1):
        # Enter Pause-IR directly from Capture-IR, then pause between bits.
        await host.route("1101")
        await host.pause(rng)
        for index in range(4):
            await host.tick(1, (instruction >> index) & 1)
            await host.pause(rng, resume=index < 3)
        assert host.state == "update_ir"

        # From Update-IR go straight to Select-DR. Pause before the first
        # bit and on both sides of the IDCODE history buffer wrap points.
        await host.route("101")
        await host.pause(rng)
        value = rng.getrandbits(97)
        result = 0
        for index in range(97):
            leave = index + 1 in (1, 31, 32, 33, 63, 64, 65, 97)
            bit = await host.tick(int(leave), (value >> index) & 1)
            result |= bit << index
            if leave:
                await host.pause(rng, resume=index < 96)
        assert host.state == "update_dr"
        expected = (value << 32) | idcode if instruction == 1 else value << 1
        assert result == expected & ((1 << 97) - 1)


@cocotb.test()
async def test_jtag_interrupted_scans_60mhz(dut):
    rng = Random(0xAB07)
    host = JtagHost(dut)
    idcode = rng.getrandbits(32) | 1
    await host.upload(idcode)
    await host.route("0")
    for register, instruction in (("ir", 0xF), ("dr", 0x1), ("dr", 0xF)):
        for stop in ("shift", "pause", "exit2"):
            await host.scan("ir", instruction, 4)
            await host.route("1100" if register == "ir" else "100")
            count = rng.randint(1, 3 if register == "ir" else 31)
            for _ in range(count):
                await host.tick(0, rng.getrandbits(1))
            if stop != "shift":
                await host.tick(1, rng.getrandbits(1))
                await host.tick(0, rng.getrandbits(1))
                if stop == "exit2":
                    await host.tick(1, rng.getrandbits(1))
            assert host.state == f"{stop}_{register}"
            for _ in range(5):
                await host.tick(1, rng.getrandbits(1))
            assert host.state == "reset"
            await host.tick(0)
            assert await host.scan("dr", rng.getrandbits(32), 32) == idcode

    # An early Update-IR commits the partial scan. A short DR scan must also
    # leave a fresh capture on the next transaction without a TAP reset.
    for width in (1, 2, 3):
        await host.scan("ir", rng.getrandbits(width), width)
        assert await host.scan("dr", 0x55, 8) == 0xAA
        await host.scan("ir", 1, 4)
        await host.scan("dr", rng.getrandbits(31), rng.randint(1, 31))
        assert await host.scan("dr", 0, 32) == idcode


@cocotb.test()
async def test_swd_idcode_parity_and_turnaround_60mhz(dut):
    loader = LoaderHost(dut, clock_ps=16_666)
    clock_mask, data_mask = 1 << SWCLK, 1 << SWDIO
    half_period = 30  # 1 MHz SWCLK at a 60 MHz core clock.
    # Start, DP, read, address 0, even parity, stop, park.
    request = (1, 0, 1, 0, 0, 1, 0, 1)

    async def half_cycle(clock_level, host_bit=None):
        states = []
        for _ in range(half_period):
            enables = int(dut.uio_oe.value)
            assert enables & ~data_mask == 0, "Target drove SWCLK or an unused pin"
            target_bit = int(bool(int(dut.uio_out.value) & data_mask)) if enables else None
            if host_bit is not None:
                assert target_bit is None, "SWDIO contention"
            line_bit = host_bit if host_bit is not None else (1 if target_bit is None else target_bit)
            dut.uio_in.value = clock_level * clock_mask | line_bit * data_mask
            await FallingEdge(dut.clk)
            enables = int(dut.uio_oe.value)
            assert enables & ~data_mask == 0
            states.append(int(bool(int(dut.uio_out.value) & data_mask)) if enables else None)
            if host_bit is not None:
                assert states[-1] is None, "Target took SWDIO while the host drove it"
        return states

    async def upload(idcode):
        await loader.reset()
        dut.uio_in.value = clock_mask
        words, data = swd_idcode(idcode)
        await loader.start(words, data=data, extended=True)
        await ClockCycles(dut.clk, 12, rising=False)

    async def send_request(bits):
        for bit in bits:
            await half_cycle(0, bit)
            await half_cycle(1, bit)

    async def read_response(idcode):
        # CMSIS-DAP samples target data in the low phase before the next rise.
        # The target may launch ACK[0] only after the turnaround rise.
        assert await half_cycle(0) == [None] * half_period
        launch = await half_cycle(1)
        assert launch[:3] == [None] * 3
        assert launch[5:] == [1] * (half_period - 5)
        previous = 1
        captured = []
        for index in range(36):
            low = await half_cycle(0)
            assert low == [previous] * half_period
            captured.append(low[-1])
            high = await half_cycle(1)
            assert high[:3] == [previous] * 3, "SWDIO changed before the synchronized rise"
            previous = high[-1]
            assert high[5:] == [previous] * (half_period - 5)
            assert (previous is None) == (index == 35), "SWDIO released on the wrong edge"

        assert captured[:3] == [1, 0, 0]
        data_bits = captured[3:35]
        assert sum(bit << index for index, bit in enumerate(data_bits)) == idcode
        assert (sum(data_bits) + captured[35]) % 2 == 0
        for level in (0, 1):
            assert await half_cycle(level) == [None] * half_period

    assert sum(request[1:6]) % 2 == 0
    for idcode in (0x2BA01477, 0x3BA01477):
        await upload(idcode)
        await send_request(request)
        await read_response(idcode)
        # The host can resume immediately after the return turnaround.
        await send_request(request)
        await read_response(idcode)

    bad_parity = request[:5] + (0,) + request[6:]
    assert sum(bad_parity[1:6]) % 2 == 1
    await upload(0x2BA01477)
    await send_request(bad_parity)
    for _ in range(37):
        for level in (0, 1):
            assert await half_cycle(level) == [None] * half_period


@cocotb.test()
async def test_indexed_packet_table_walk(dut):
    host = LoaderHost(dut)
    index = 3
    program = Assembler()
    program.emit(load_byte(0), 0xC00008 | index, data_seek(56))
    program.label("row")
    program.emit(data_read_indexed(index, base=8), data_write_indexed(index, base=40), data_write(),
                 data_read_indexed(index, base=24))
    program.target(branch_eq, "verify", 0xFF)
    program.emit(0xC00008 | index)
    program.target(jump, "row")

    program.label("verify")
    # The links visit rows 0, 2, 1. DATA_WRITE appends their payloads using
    # the ordinary pointer while indexed writes update the corresponding row.
    for address, expected in ((40, b"\xA5\xB6\xC7"), (56, b"\xA5\xC7\xB6")):
        program.emit(data_seek(address))
        for offset, byte in enumerate(expected):
            program.emit(data_read())
            label = f"checked_{address}_{offset}"
            program.target(branch_eq, label, byte)
            program.emit(HALT)
            program.label(label)
    program.emit(drive(1, 1, pin=6), HALT)
    table = bytearray(27)
    table[8:11] = b"\xA5\xB6\xC7"
    table[24:27] = b"\x02\xFF\x01"
    await host.reset()
    await host.start(program.assemble(), data=table, extended=True)
    await ClockCycles(dut.clk, 80, rising=False)
    assert int(dut.uio_oe.value) == int(dut.uio_out.value) == 1 << 6


@cocotb.test()
async def test_indexed_data_bounds_and_advance(dut):
    host = LoaderHost(dut)
    index = 7
    store_index = 0xC00008 | index
    load_index = 0xC00000 | index
    program = Assembler()

    def expect(byte, label):
        program.target(branch_eq, label, byte)
        program.emit(HALT)
        program.label(label)

    program.emit(load_byte(62), store_index, data_read_indexed(index, advance=True))
    expect(0, "unwritten")
    program.emit(load_index)
    expect(63, "advanced_after_read")
    program.emit(load_byte(0xB2), data_write_indexed(index, advance=True), load_index)
    expect(64, "advanced_after_write")
    program.emit(load_byte(0xFE), data_write_indexed(index, advance=True),
                 data_read_indexed(index, advance=True))
    expect(0, "out_of_bounds_read")
    program.emit(load_index)
    expect(64, "index_unchanged")
    # 255 + 1 requires a ninth address bit. A truncated sum would alias byte 0.
    program.emit(load_byte(255), store_index, data_write_indexed(index, base=1),
                 data_read_indexed(index, base=1))
    expect(0, "wide_sum")
    program.emit(data_seek(0), data_read())
    expect(0x5A, "byte_zero_preserved")
    program.emit(data_seek(63))
    program.target(branch_data_end, "fail")
    program.emit(data_read())
    expect(0xB2, "last_byte")
    program.emit(drive(1, 1, pin=6))
    program.label("fail")
    program.emit(HALT)

    await host.reset()
    await host.start(program.assemble(), data=b"\x5A", extended=True)
    await ClockCycles(dut.clk, 70, rising=False)
    assert int(dut.uio_oe.value) == int(dut.uio_out.value) == 1 << 6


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


@cocotb.test()
async def test_h1_marked_words_all_addresses(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    program = [drive(i & 1, 1) for i in range(256)]
    # Compare the complete cycle trace with the extended version 1 image.
    traces = []
    for marked in (False, True):
        await host.reset()
        words = [word | (i << 24) for i, word in enumerate(program)] if marked else program
        await host.start(words, marked=marked)
        trace, tags = [], []
        for _ in range(262):
            trace.append((int(dut.uio_out.value), int(dut.uio_oe.value)))
            tags.append(await host.sample_marker())
            await FallingEdge(dut.clk)
        traces.append(trace)
        assert [tag for tag in tags if tag] == (list(range(1, 256)) if marked else [])
        enabled = next(i for i, (_, oe) in enumerate(trace) if oe)
        assert trace[enabled:enabled + 256] == [(i & 1, 1) for i in range(256)]
        if marked:
            assert tags[enabled:enabled + 256] == list(range(256))
        assert trace[-1] == (1, 1)
    assert traces[0] == traces[1]


@cocotb.test()
async def test_h1_marked_commits_and_stalls(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    await host.reset()
    words = [
        drive(1, 5, pin=0), wait_edge(1, 1), shift_in(2, 1, 2, data_pin=3),
        *configure_burst(4, tx=4, rx=5, clock=6), burst_transfer(1, timed_tx=True),
        jump(6),
    ]
    tags = [1, 2, 4, 8, 16, 32, 128]
    await host.start([word | tag << 24 for word, tag in zip(words, tags)],
                     marked=True, data=b"\xA5")
    seen = []
    async def observe(clocks):
        for _ in range(clocks):
            tag = await host.sample_marker()
            if tag:
                seen.append(tag)
            await FallingEdge(dut.clk)
    await observe(15)
    assert seen == [1]
    dut.uio_in.value = 2
    await observe(8)
    assert seen == [1, 2]
    dut.uio_in.value = 6
    await observe(8)
    assert seen == [1, 2]
    dut.uio_in.value = 2
    await observe(8)
    dut.uio_in.value = 6
    await observe(12)
    assert seen == [1, 2, 4, 8, 16]
    await observe(64)
    assert seen[:6] == [1, 2, 4, 8, 16, 32]
    assert len(seen) > 7 and all(value == 128 for value in seen[6:])
    await host.reset()
    assert await host.sample_marker() == 0


@cocotb.test()
async def test_h1_marked_loader_reject_and_reset(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    word = drive(1, 1) | 0xFF000000
    frame = upload_nibbles([word], marked=True, data=bytes(range(64)))
    # Stop in the header, word, preload and immediately before RUN.
    for cutoff in (3, 8, 13, 16, len(frame) - 1):
        await host.reset()
        for nibble in frame[:cutoff]:
            await host.send(nibble)
        await ClockCycles(dut.clk, 12, rising=False)
        assert int(dut.uio_oe.value) == 0
        assert await host.sample_marker() == 0
    await host.reset()
    for bad in ([0, 0, 6], [0, 0, 2, 0, 0, 1, 4], frame[:-1] + [0xB]):
        for nibble in bad + [0xA]:
            await host.send(nibble)
        await ClockCycles(dut.clk, 8, rising=False)
        assert int(dut.uio_oe.value) == 0
        assert await host.sample_marker() == 0
        await host.reset()
    # HALT, invalid instruction, rejected burst and out-of-range jump.
    for invalid in (HALT, 1, jump(255)):
        await host.reset()
        await host.start([invalid | 0xFF000000], marked=True)
        for _ in range(10):
            assert await host.sample_marker() == 0
            await FallingEdge(dut.clk)
    await host.reset()
    await host.start([burst_transfer(1, timed_tx=True) | 0xFF000000, HALT], marked=True)
    for _ in range(10):
        assert await host.sample_marker() == 0
        await FallingEdge(dut.clk)


@cocotb.test()
async def test_h1_marked_branch_and_full_preload(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    program = [HALT] * 256
    program[0] = 0x01000000 | call(128)
    program[1] = 0x02000000 | jump(255)
    program[128:133] = [
        0x04000000 | data_seek(63), 0x08000000 | data_read(),
        0x10000000 | branch_eq(0xAB, 132), HALT, 0x20A40000,
    ]
    program[255] = 0x40110001
    await host.reset()
    await host.start(program, data=bytes(range(63)) + b"\xAB", marked=True)
    tags = []
    for _ in range(24):
        value = await host.sample_marker()
        if value:
            tags.append(value)
        await FallingEdge(dut.clk)
    assert tags == [1, 4, 8, 16, 32, 2, 64]
    assert int(dut.uio_oe.value) == int(dut.uio_out.value) == 1
    # Re-upload old instructions over previously marked locations.
    await host.reset()
    await host.start([drive(1, 1), drive(0, 1)])
    for _ in range(10):
        assert await host.sample_marker() == 0
        await FallingEdge(dut.clk)


@cocotb.test()
async def test_h2_atomic_launch_and_pin_modes(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    for mode, a_mask, b_mask in ((1, 0x3F, 0xC0), (2, 0x0F, 0xF0)):
        await host.reset()
        # Both programs deliberately attempt to drive every local pin.
        a = [0x11000000 | set_pins(255, enables=255, levels=255), HALT]
        b = [0xA2000000 | set_pins(255, enables=255, levels=0),
             wait_edge(0, 1), set_pins(1, enables=0, levels=0), HALT]
        frame = dual_upload_nibbles(a, b, mode=mode)
        await host.start_frame(frame)
        first = None
        for _ in range(12):
            oe = int(dut.uio_oe.value)
            if oe:
                first = oe
                assert int(dut.uio_out.value) == a_mask
                assert await host.sample_marker() == 0x11
                assert await host.sample_marker(bank_b=True) == 0xA2
                break
            await FallingEdge(dut.clk)
        assert first == a_mask | b_mask
        await ClockCycles(dut.clk, 8, rising=False)
        assert int(dut.uio_oe.value) == 255
        # The input on physical 6 reaches B local 0. A has halted.
        dut.uio_in.value = 0x40
        await ClockCycles(dut.clk, 10, rising=False)
        assert int(dut.uio_oe.value) == 0xBF
        assert int(dut.uio_out.value) == a_mask
        # The locked loader cannot change ownership or relaunch either engine.
        for nibble in (0, 0, 3, 2 if mode == 1 else 1, 0xA):
            await host.send(nibble)
        assert int(dut.uio_oe.value) == 0xBF
        await host.reset()
        assert int(dut.uio_oe.value) == 0
        dut.uio_in.value = 0
    # Legacy mode gets all eight physical pins back.
    await host.start([set_pins(255, enables=255, levels=0xA5), HALT])
    await ClockCycles(dut.clk, 5, rising=False)
    assert int(dut.uio_oe.value) == 255 and int(dut.uio_out.value) == 0xA5


@cocotb.test()
async def test_h2_private_storage_and_masked_inputs(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    def image(value, denied_pin, output_pin):
        words = [HALT] * 256
        words[0:14] = [data_seek(63), data_read(), branch_eq(value, 4), HALT,
                       branch_pin(denied_pin, 0, 6), HALT,
                       data_seek(63), load_byte(value ^ 0xFF), data_write(),
                       data_seek(63), data_read(), branch_eq(value ^ 0xFF, 13),
                       HALT, jump(255)]
        words[255] = drive(1, 1, pin=output_pin)
        return words
    for mode, a_denied, b_denied, b_output, expected in (
        (1, 6, 2, 1, 0x81), (2, 4, 4, 3, 0x21),
    ):
        await host.reset()
        dut.uio_in.value = 255
        await host.start_frame(dual_upload_nibbles(
            image(0xA5, a_denied, 0), image(0x5A, b_denied, b_output),
            mode=mode, data_a=bytes(63) + b"\xA5", data_b=bytes(63) + b"\x5A"))
        await ClockCycles(dut.clk, 20, rising=False)
        assert int(dut.uio_oe.value) == int(dut.uio_out.value) == expected
        await host.reset()
    # Unassigned local inputs read zero even if other pins are externally high.


@cocotb.test()
async def test_h2_incomplete_invalid_and_reset(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    a = [drive(1, 1)]
    b = [drive(1, 1), HALT]
    frame = dual_upload_nibbles(a, b, mode=1, data_b=b"\xFF")
    arm = 4 + 4 + 8 + 1
    for partial in (frame[:4], frame[:arm], frame[:-1],
                    [0, 0, 3, 0, 0xA], frame[:arm-1] + [0xB, 0xA],
                    frame[:arm] + [0, 0, 1, 4, 0xA], frame[:-1] + [0xB, 0xA]):
        await host.reset()
        for nibble in partial:
            await host.send(nibble)
            assert int(dut.uio_oe.value) == 0
        await ClockCycles(dut.clk, 8, rising=False)
        assert int(dut.uio_oe.value) == 0
        assert await host.sample_marker() == 0
        assert await host.sample_marker(bank_b=True) == 0
    await host.reset()
    await host.start_frame(frame)
    await ClockCycles(dut.clk, 8, rising=False)
    assert int(dut.uio_oe.value) == 0x41
    await host.reset()
    # Reset both engines during long active holds, then return to legacy mode.
    await host.start_frame(dual_upload_nibbles([drive(1, 1000)], [drive(0, 1000)], mode=1))
    await ClockCycles(dut.clk, 8, rising=False)
    assert int(dut.uio_oe.value) == 0x41
    await host.reset()
    await host.start([drive(1, 1, pin=7)])
    await ClockCycles(dut.clk, 5, rising=False)
    assert int(dut.uio_oe.value) == 0x80


@cocotb.test()
async def test_h2_simultaneous_spi_dht22_60mhz(dut):
    loader = LoaderHost(dut, clock_ps=16_666)
    inputs = 0
    def drive_input(pin, level):
        nonlocal inputs
        inputs = (inputs & ~(1 << pin)) | (level << pin)
        dut.uio_in.value = inputs

    sensor = DhtHost(dut, loader=loader, pin=6, drive_input=lambda level: drive_input(6, level))
    monitors = [cocotb.start_soon(sensor.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    tx, expected = b"\x96\x00\xA7", b"\x35\xFF\xC2"
    try:
        for mode, lsb, reply in ((0, False, expected), (3, True, b"\x35\xFF\xC3")):
            await loader.reset()
            sensor.master(False)
            a, data_a = spi_burst_packet(tx, expected, mode=mode, bus_hz=2_500_000,
                                         start=61, lsb_first=lsb, start_delay_clocks=51_240)
            b, data_b = dht_sensor(model="dht22", humidity_tenths=658, temperature_tenths=-123)
            await loader.start_frame(dual_upload_nibbles(
                a, b, mode=1, data_a=data_a, data_b=data_b, pins_a=range(5), pins_b=(0,)))
            async def spi_exchange_during_preamble():
                await Timer(853, unit="us")
                assert sensor.device_low, "SPI did not start during the DHT response"
                result = await run_spi_peripheral(
                    dut, mode, reply, half_bit=12, half_period_ps=200_000,
                    continuous=True, lsb_first=lsb, drive_miso=lambda bit: drive_input(MISO, bit))
                assert sensor.device_low, "DHT preamble ended during SPI"
                return result
            spi = cocotb.start_soon(spi_exchange_during_preamble())
            await Timer(20, unit="us")
            assert await sensor.read(800, phase_ps=4_167) == bytes.fromhex("0292807b8f")
            assert await spi == (tx, reply == expected)
            assert int(dut.uio_oe.value) & 0xC0 == 0
    finally:
        for monitor in monitors:
            monitor.cancel()


@cocotb.test()
async def test_h3_timing_rules_match_reference(dut):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from event_model import Window, evaluate

    host = LoaderHost(dut, clock_ps=16_666)
    rules = ((1, 0x100, 2, 4), (0x100, 1, 0, 2))
    # Same-cycle, early, both endpoints, late, missing stop, overlap and rearm.
    streams = [[(0, 1), (gap, 0x100)] for gap in range(1, 6)]
    streams += [[(0, 0x101)], [(0, 1)], [(0, 1), (1, 1), (2, 0x100),
                                        (5, 1), (9, 0x100), (10, 1), (12, 0x100)]]
    rng = Random(60)
    streams += [[(i, mask) for i in range(24)
                 if (mask := rng.choice((0, 0, 1, 0x100, 0x101, 2)))] for _ in range(10)]
    for stream in streams:
        await host.reset()
        schedule = dict(stream)
        words_a = [load_byte(0) | (schedule.get(i, 0) & 255) << 24 for i in range(32)]
        words_b = [load_byte(0) | (schedule.get(i, 0) >> 8) << 24 for i in range(32)]
        await host.start_frame(timed_dual_upload_nibbles(words_a, words_b, mode=1, rules=rules))
        events, statuses = [], [[], []]
        for cycle in range(45):
            tags = await host.sample_marker()
            tags |= (await host.sample_marker(bank_b=True)) << 8
            if tags:
                events.append((cycle, tags))
            for rule in range(2):
                statuses[rule].append(await host.sample_rule(rule))
            await FallingEdge(dut.clk)
        assert events == [(i + 2, mask) for i, mask in stream]
        for rule, config in enumerate(rules):
            verdicts, overlap = evaluate(Window(*config), events, 44)
            changes = {}
            for result in verdicts:
                changes[result.start + 4] = 0
                changes[result.visible] = {"pass": 1, "early": 2, "timeout": 3}[result.status]
            expected = 0
            for cycle, value in enumerate(statuses[rule]):
                expected = changes.get(cycle, expected)
                assert value & 3 == expected, (stream, rule, cycle, expected, value)
            assert bool(statuses[rule][-1] & 4) == overlap


@cocotb.test()
async def test_h3_feedback_and_invalid_configuration(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    # Start and stop coincide. At E+4 the branch still samples zero;
    # at E+5 it sees the registered pass and proceeds to the drive.
    a = [0x01000000 | load_byte(0), HALT]
    b = [0x01000000 | wait_clocks(4), branch_pin(6, 1, 5),
         branch_pin(6, 1, 4), HALT, drive(1, 1), HALT]
    frame = timed_dual_upload_nibbles(a, b, mode=1, rules=((1, 0x100, 0, 0), None),
                                      feedback=(0, 1))
    await host.reset()
    await host.start_frame(frame)
    await ClockCycles(dut.clk, 16, rising=False)
    assert int(dut.uio_oe.value) == int(dut.uio_out.value) == 0x40
    assert await host.sample_rule() == 1
    # Malformed selector, empty start mask, inverted bounds and truncated image.
    invalid = [frame[:4] + [0xF] + frame[5:],
               frame[:5] + [0]*4 + frame[9:],
               frame[:13] + [1, 0, 0, 0, 0, 0] + frame[19:], frame[:-1]]
    for payload in invalid:
        await host.reset()
        for nibble in payload:
            await host.send(nibble)
        await ClockCycles(dut.clk, 12, rising=False)
        assert int(dut.uio_oe.value) == 0
        assert await host.sample_rule() == 0
    await host.reset()
    await host.start([drive(1, 1, pin=7)])
    await ClockCycles(dut.clk, 5, rising=False)
    assert int(dut.uio_oe.value) == 0x80
    assert await host.sample_rule() == 0


@cocotb.test()
async def test_h3_real_window_boundaries(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    for gap in (59_999, 60_000, 60_001, 119_999, 120_000, 120_001):
        await host.reset()
        a = [0x01000000 | load_byte(0)]
        b = []
        left = gap
        while left:
            count = min(65_535, left)
            b.append(wait_clocks(count))
            left -= count
        b.append(0x01000000 | load_byte(0))
        await host.start_frame(timed_dual_upload_nibbles(
            a, b, mode=1, rules=((1, 0x100, 60_000, 120_000), None)))
        for _ in range(5):
            if await host.sample_marker():
                break
            await FallingEdge(dut.clk)
        else:
            raise AssertionError("Missing start event")
        # A marker is visible now. Skip to the exact stop event.
        await ClockCycles(dut.clk, gap, rising=False)
        assert await host.sample_marker(bank_b=True) == 1
        await ClockCycles(dut.clk, 3, rising=False)
        assert await host.sample_rule() == 0
        await FallingEdge(dut.clk)
        expect = 2 if gap < 60_000 else 3 if gap > 120_000 else 1
        assert await host.sample_rule() == expect


@cocotb.test()
async def test_h3_reactive_spi_dht22_60mhz(dut):
    loader = LoaderHost(dut, clock_ps=16_666)
    inputs = 0
    def drive_input(pin, level):
        nonlocal inputs
        inputs = (inputs & ~(1 << pin)) | (level << pin)
        dut.uio_in.value = inputs
    sensor = DhtHost(dut, loader=loader, pin=6, drive_input=lambda level: drive_input(6, level))
    monitors = [cocotb.start_soon(sensor.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    expected = b"\x35\xFF\xC2"
    try:
        for gap_us, reply, verdict in ((900, expected, 2), (1500, expected, 1),
                                      (2100, expected, 3), (1500, b"\x35\xFF\xC3", 0),
                                      (None, expected, 3)):
            await loader.reset()
            sensor.master(False)
            frame, _, _ = spi_dht22_image(reactive=True)
            await loader.start_frame(frame)
            assert await run_spi_peripheral(
                dut, 0, reply, half_bit=12, half_period_ps=200_000, continuous=True,
                drive_miso=lambda bit: drive_input(MISO, bit)) == (b"\x96\x00\xA7", reply == expected)
            if gap_us is None:
                await Timer(2100, unit="us")
                assert await loader.sample_rule(1) == 0
            else:
                await Timer(gap_us - 800, unit="us")
                if verdict == 1:
                    assert await sensor.read(800) == bytes.fromhex("0292807b8f")
                    assert await loader.sample_rule(1) == 1
                else:
                    await sensor.reject(800)
                    assert await loader.sample_rule(1) == 3
            assert await loader.sample_rule() == verdict
            dut._log.info("Reactive DHT gap %s us, SPI match %s, verdict %d",
                          gap_us, reply == expected, verdict)
    finally:
        for monitor in monitors:
            monitor.cancel()

# H4: all record words are obtained through the physical nibble handshake.
async def event_read_word(host, first=0xD):
    await host.send(first)
    word = (int(host.dut.uo_out.value) >> 1) & 15
    for shift in range(4, 32, 4):
        await host.send(0xD)
        word |= ((int(host.dut.uo_out.value) >> 1) & 15) << shift
    return word


async def event_read_capture(host, *, stop=True):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from event_capture import EventCapture
    if stop:
        await host.send(0xB)
    header = await event_read_word(host, 0xC)
    assert header & 255 == 1
    assert header >> 16 <= 256
    words = [header, await event_read_word(host)]
    for _ in range(header >> 16):
        words.append(await event_read_word(host))
    assert await event_read_word(host) == 0
    await host.send(0xE)
    return EventCapture.from_words(words), words


@cocotb.test()
async def test_h4_event_merging_and_disabled_capture(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    rng = Random(604)
    # Include consecutive repeats and simultaneous masks, with deterministic gaps.
    masks = [0x8181, 0x0100, 0x0001, 0, 0x0180]
    masks += [rng.choice((0, 0, 0x2000, 0x24, 0x8080, 0xFFFF)) for _ in range(59)]
    for mode, enable in ((1, True), (2, True), (0, True), (1, False)):
        await host.reset()
        a = [load_byte(0) | ((mask & 255) << 24) for mask in masks]
        b = [load_byte(0) | ((mask >> 8) << 24) for mask in masks] if mode else None
        await host.start_frame(event_upload_nibbles(a, b, mode=mode, enable=enable))
        observed = []
        for cycle in range(70):
            tags = await host.sample_marker()
            if mode:
                tags |= (await host.sample_marker(bank_b=True)) << 8
            if tags:
                observed.append((cycle - 1, tags))
            await FallingEdge(dut.clk)
        expected = [(i + 1, mask if mode else mask & 255) for i, mask in enumerate(masks)
                    if (mask if mode else mask & 255)]
        assert observed == expected
        capture, _ = await event_read_capture(host)
        assert capture.enabled == enable and not capture.full and not capture.lost
        assert list(capture.events) == (expected if enable else [])
        assert capture.end >= 70 if enable else capture.end == 0
        if enable:
            from event_model import capture as model_capture
            assert (list(capture.records), capture.lost) == model_capture(expected, capture.end)


@cocotb.test()
async def test_h4_long_gap_and_timestamp_boundaries(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    await host.reset()
    program = [0x01000000 | load_byte(0)]
    expected = [(1, 1)]
    for gap, tag in ((65534, 2), (65535, 4), (65536, 8), (131070, 16)):
        left = gap - 1
        while left:
            wait = min(left, 65535)
            program.append(wait_clocks(wait))
            left -= wait
        program.append(tag << 24 | load_byte(0))
        expected.append((expected[-1][0] + gap, tag))
    await host.start_frame(event_upload_nibbles(program, mode=0))
    await ClockCycles(dut.clk, expected[-1][0] + 65540, rising=False)
    capture, _ = await event_read_capture(host)
    from event_model import capture as model_capture
    assert list(capture.events) == expected
    assert (list(capture.records), capture.lost) == model_capture(expected, capture.end)
    assert sum(word == 0xFFFF0000 for word in capture.records) >= 3
    assert any(word == 0xFFFF0004 for word in capture.records), capture.records
    dut._log.info("Long-gap capture: %s, end %d", [f"{w:08x}" for w in capture.records], capture.end)


@cocotb.test()
async def test_h4_full_and_lost_without_overwrite(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    for overflow in (False, True, "quiet"):
        await host.reset()
        program = [((i % 255 + 1) << 24) | load_byte(i & 255) for i in range(256)]
        if overflow is True:
            program[-1] = 0x01000000 | jump(255)
        await host.start_frame(event_upload_nibbles(program))
        await ClockCycles(dut.clk, 270 + (65535 if overflow == "quiet" else 0), rising=False)
        capture, words = await event_read_capture(host)
        assert capture.full and capture.lost == bool(overflow)
        assert len(capture.records) == 256
        assert list(capture.events) == [(i + 1, i % 255 + 1) for i in range(256)]
        assert capture.replay_end == (256 if overflow else capture.end)
        repeated, again = await event_read_capture(host, stop=False)
        assert repeated == capture and again == words
        dut._log.info("Full capture: end %d, lost %s, records %d", capture.end, capture.lost, len(capture.records))
    await host.reset()
    await host.start_frame(event_upload_nibbles([HALT]))
    empty, _ = await event_read_capture(host)
    assert empty.enabled and not empty.records and not empty.full and not empty.lost


@cocotb.test()
async def test_h4_readback_isolation_and_frame_errors(dut):
    host = LoaderHost(dut, clock_ps=16_666)
    a = [0x01000000 | load_byte(0),
         0x02000000 | set_pins(1, enables=1, levels=1),
         wait_clocks(12), 0x04000000 | set_pins(1, enables=1, levels=0),
         wait_clocks(12), jump(1)]
    b = [0x01000000 | load_byte(0), HALT]
    frame = event_upload_nibbles(a, b, mode=1, rules=((1, 0x100, 0, 0), None))
    await host.reset()
    await host.start_frame(frame)
    await ClockCycles(dut.clk, 12, rising=False)
    # Header requests while recording are refused, and EXIT restores markers.
    assert await event_read_word(host, 0xC) == 0
    await host.send(0xE)
    assert await host.sample_rule() == 1
    levels = []
    async def observe():
        for _ in range(360):
            if int(dut.uio_oe.value) & 1:
                levels.append(int(dut.uio_out.value) & 1)
            await FallingEdge(dut.clk)
    monitor = cocotb.start_soon(observe())
    cap, _ = await event_read_capture(host)
    await monitor
    assert set(levels) == {0, 1}
    transitions = [i for i in range(1, len(levels)) if levels[i] != levels[i-1]]
    assert len(transitions) >= 12
    assert set(b-a for a,b in zip(transitions, transitions[1:])) == {13, 14}
    assert cap.records
    # Reset rejects stale memory; malformed trace config, mode, selector and incomplete image
    # never launch the engines or enter the readout session.
    for payload in (frame[:3] + [2] + frame[4:], frame[:4]+[3]+frame[5:],
                    frame[:5]+[15]+frame[6:], frame[:-1]):
        await host.reset()
        for nibble in payload:
            await host.send(nibble)
        await ClockCycles(dut.clk, 12, rising=False)
        assert int(dut.uio_oe.value) == 0
        assert await host.sample_rule() == 0
    await host.reset()
    await host.start([drive(1, 2, pin=7)])
    await ClockCycles(dut.clk, 5, rising=False)
    assert int(dut.uio_oe.value) == 128


@cocotb.test()
async def test_h4_reactive_trace_and_offline_replay(dut):
    loader = LoaderHost(dut, clock_ps=16_666)
    inputs = 0
    def drive_input(pin, level):
        nonlocal inputs
        inputs = (inputs & ~(1 << pin)) | (level << pin)
        dut.uio_in.value = inputs
    sensor = DhtHost(dut, loader=loader, pin=6, drive_input=lambda level: drive_input(6, level))
    watchers = [cocotb.start_soon(sensor.watch(pin)) for pin in (dut.uio_oe, dut.uio_out)]
    rules = ((1, 0x100, 60000, 120000), (0x100, 0x200, 1740, 1860))
    try:
        for gap, expected in ((900, "early"), (1500, "pass")):
            await loader.reset()
            sensor.master(False)
            frame, _, _ = spi_dht22_image(reactive=True, record_events=True)
            await loader.start_frame(frame)
            reply = b"\x35\xFF\xC2"
            assert await run_spi_peripheral(
                dut, 0, reply, half_bit=12, half_period_ps=200_000, continuous=True,
                drive_miso=lambda bit: drive_input(MISO, bit)) == (b"\x96\x00\xA7", True)
            await Timer(gap - 800, unit="us")
            if expected == "pass":
                assert await sensor.read(800) == bytes.fromhex("0292807b8f")
            else:
                await sensor.reject(800)
            live_status = [await loader.sample_rule(i) for i in range(2)]
            capture, words = await event_read_capture(loader)
            from event_model import Window
            assert not capture.lost and not capture.full
            for i, rule in enumerate(rules):
                results, overlap = capture.replay(Window(*rule))
                assert len(results) == 1 and not overlap
                want = expected if i == 0 else ("pass" if expected == "pass" else "timeout")
                assert results[0].status == want
                assert live_status[i] == {"pass": 1, "early": 2, "timeout": 3}[want]
                dut._log.info("Offline rule %d replay: %s", i+1, results[0])
            # Preserve both the raw readback and the cycle-stamped event CSV.
            Path(f"reactive_{expected}.hex").write_text("".join(f"{word:08X}\n" for word in words))
            capture.write_csv(f"reactive_{expected}.csv")
    finally:
        for watcher in watchers:
            watcher.cancel()
