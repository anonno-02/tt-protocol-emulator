# Verification

[Project overview](../README.md) · [Instruction reference](../docs/isa.md) · [Demo and bench guide](../docs/bench.md) · [USB simulation guide](../docs/usb.md)

## Run the suite

Install Python 3.11 or later and Icarus Verilog. Confirm `iverilog -V` and `vvp -V` work in your terminal. The Python runner works from a Windows or Linux checkout and keeps its output under `test/sim_build/rtl-runner/`.

From the repository root:

```sh
python -m pip install -r test/requirements.txt
python -m pytest -q test/test_assembler.py
python test/run_rtl.py
```

To reproduce the GitHub Actions simulator invocation or record an FST waveform, use GNU Make from a checkout path without spaces.

```sh
cd test
make -B
python -m cocotb_tools.check_results results.xml
gtkwave tb.fst tb.gtkw
```

The [test workflow](../.github/workflows/test.yaml) publishes `tb.fst` and `results.xml` in its `test-results` artifact. You can open the waveform with GTKWave or Surfer.

To capture just the 18-byte USB device descriptor transfer, run `COCOTB_TEST_FILTER='test_usb_low_speed_device_descriptor$' make -B` from `test/` in a POSIX shell. The test uploads the program and drives the host side of the transfer.

## Coverage

The cocotb tests exercise the top level through the same loader and programmable pins available on the demo board. Independent bus models generate inputs and check the received bytes, timing, and pin directions.

| Area | Coverage |
| --- | --- |
| Loader and memory | Nibble handshake, rejected lengths, 128th instruction, incomplete frames, 32-byte preload, writable buffer, and reset. |
| Pin instructions | Timed drive, open-drain release, atomic output updates, synchronized inputs, edge waits, and remapped shifts in both bit orders. |
| UART | Fixed-byte transmit, receive and echo, input bit-period offsets, false starts, framing errors, and recovery. |
| I²C TMP117 | Address matching, repeated START, device ID, soft reset, `Data_Ready`, and the fan cycle at 100 and 400 kHz. The test uses shortened conversion and scenario delays. |
| SPI | All four modes, SCK timing, continuous chip select, ten-byte packets, early and late mismatches, and stored replies. |
| PS/2 | Seven scan-code bytes, odd parity, start and stop bits, clock and data timing, host inhibit, and return to idle. |
| Low-speed USB | Tests check packet encoding, receive clock recovery, framing, and CRCs. The GET_DESCRIPTOR tests check the four-byte language descriptor and the full 18-byte device descriptor over DATA1, DATA0, DATA1. They also check host acknowledgments, zero-length status, pin-level turnaround, and silence after rejected packets. |
| Assembler | Forward and backward labels, named pins, invalid targets, instruction limits, and separate frame and usage output. |

The PS/2 test verifies the [frozen source manifest](rtl-freeze.sha256) before uploading its firmware. The hashes cover the Verilog sources with LF-normalized line endings.

## Layout and gate-level checks

The [GDS workflow](../.github/workflows/gds.yaml) builds the design for the `ihp-sg13cmos5l` PDK, runs Tiny Tapeout precheck and gate-level simulation, and publishes the viewer artifact. The [docs workflow](../.github/workflows/docs.yaml) builds the datasheet PDF.

For a local gate-level simulation, obtain the final Verilog netlist from a matching hardening run, place it at `test/gate_level_netlist.v`, and set `PDK_ROOT` to the installed PDK parent directory. Then run these commands from `test/`.

```sh
make -B GATES=yes
python -m cocotb_tools.check_results results.xml
```

## Recorded results

The local suite passed 33 RTL tests and 3 assembler tests, including low-speed USB clock recovery, a configured SETUP transaction, and the complete 18-byte device descriptor control read. The USB tests use ideal digital pad feedback at 20 MHz.

Commit `123857d` passed all 23 RTL tests, all 3 assembler tests, and all 23 gate-level tests. The GDS run also passed Tiny Tapeout precheck and published the `tt_submission`, `precheck_reports`, and `gatelevel_test_results` artifacts. The docs workflow published the PDF. [RTL and assembler run](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48632300024) · [GDS and precheck artifacts](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48632300049) · [Gate-level job](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48632300049/job/149502214934) · [Datasheet build](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48632299895)
