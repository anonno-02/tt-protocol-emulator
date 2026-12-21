"""Measure the JTAG pulse-width boundary separately from the RTL regression."""

import cocotb
from cocotb.triggers import FallingEdge, Timer

from test import JtagHost

CORE_PS = 16_666
IDCODE = 0x41234567


async def align_edge(host, phase_ps, edge_offset_ps=0):
    """Place a particular TCK edge at the requested phase after a core rise."""
    await FallingEdge(host.dut.clk)
    delay = (CORE_PS // 2 + phase_ps - edge_offset_ps) % CORE_PS
    if delay:
        await Timer(delay, unit="ps")


async def scan_pair(host, phase_ps):
    await host.route("111110")
    await host.route("1100")
    for index in range(4):
        await host.tick(int(index == 3), 1)
    await host.tick(1)  # Exit1-IR -> Update-IR

    # The short low pulse matters when Update-IR goes directly to Select-DR.
    await align_edge(host, phase_ps)
    assert await host.scan("dr", 0xACE5, 17) == 0xACE5 << 1
    assert await host.scan("ir", 1, 4) == 1

    # Three entry clocks and 31 earlier bits precede the rise shifting bit 32.
    # TDI bit 0 differs from the ID's final bit so a missed launch is visible.
    await align_edge(host, phase_ps, 34 * (host.low_ps + host.high_ps) + host.low_ps)
    value = 0x15A037E214EC958B6D
    assert await host.scan("dr", value, 101) == (value << 32) | IDCODE


async def sweep_pulses(host):
    phases = [1, *(CORE_PS * index // 8 for index in range(1, 8)), CORE_PS - 1]
    # One period of the 60 MHz simulation clock is 16,666 ps. The longest
    # paths need five low cycles for Update-IR and eleven high for ID wrap.
    min_low, min_high = 5 * CORE_PS, 11 * CORE_PS
    for low_ps, high_ps, jitter_ps in (
        (200_000, 200_000, 0), (183_352, 183_352, 0),
        (min_high, min_high, 0), (min_high - 2, min_high - 2, 0),
        (178_571, 178_571, 0), (125_000, 208_333, 0),
        (100_000, 200_000, 0),
        # 3.333 MHz, ±1% period, 2:1 high/low, ±3 ns per pulse.
        (99_000, 198_000, 3_000), (100_000, 200_000, 3_000),
        (101_000, 202_000, 3_000), (96_000, 195_000, 0),
        (min_low, min_high, 0),
        (min_low - 2, min_high, 0), (min_low, min_high - 2, 0),
    ):
        host.low_ps, host.high_ps = low_ps, high_ps
        host.jitter_ps = jitter_ps
        host.delays.clear()
        host.setup.clear()
        host.hold.clear()
        overclocked = low_ps < min_low or high_ps < min_high
        failures = []
        for phase_ps in phases:
            try:
                await scan_pair(host, phase_ps)
            except AssertionError as error:
                if not overclocked:
                    raise
                host.dut._log.info("Miss at phase %d ps, TCK %d: %s", phase_ps, host.cycles, error)
                failures.append(phase_ps)
                # A missed edge can desynchronize the TAP until the next upload.
                await host.upload(IDCODE)
        host.dut._log.info(
            "TCK low/high %d/%d ps (%.6f MHz), jitter +/- %d ps: %d/%d phases passed",
            low_ps, high_ps, 1e6 / (low_ps + high_ps), jitter_ps,
            len(phases) - len(failures), len(phases),
        )
        if overclocked:
            assert failures, "Recheck the measured boundary: every overclocked phase passed"
        else:
            host.dut._log.info(
                "TDO delay %d..%d ps, min setup %d ps, min hold %d ps",
                min(host.delays), max(host.delays), min(host.setup), min(host.hold),
            )
            assert min(host.setup) > 0 and min(host.hold) > 0


@cocotb.test()
async def measure_jtag_limit(dut):
    host = JtagHost(dut)
    await host.upload(IDCODE)
    monitors = [cocotb.start_soon(host.watch_tdo(pin)) for pin in (dut.uio_out, dut.uio_oe)]
    try:
        await sweep_pulses(host)
    finally:
        for monitor in monitors:
            monitor.cancel()


if __name__ == "__main__":
    from run_rtl import main

    raise SystemExit(main("jtag_sweep"))
