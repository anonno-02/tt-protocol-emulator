# Verification

[Project overview](../README.md) · [Instruction reference](../docs/isa.md) · [Demo and bench guide](../docs/bench.md)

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
| Assembler | Forward and backward labels, named pins, invalid targets, instruction limits, and separate frame and usage output. |

The PS/2 test verifies the [frozen source manifest](rtl-freeze.sha256) before uploading its firmware. The hashes cover the Verilog sources with LF-normalized line endings.

## Layout and gate-level checks

The [GDS workflow](../.github/workflows/gds.yaml) builds the design for the `ihp-sg13cmos5l` PDK, runs Tiny Tapeout precheck and gate-level simulation, and publishes the viewer artifact. The [docs workflow](../.github/workflows/docs.yaml) builds the datasheet PDF.

For a local gate-level simulation, obtain the final Verilog netlist from a matching hardening run, place it at `test/gate_level_netlist.v`, and set `PDK_ROOT` to the installed PDK parent directory. Then run these commands from `test/`.

```sh
make -B GATES=yes
python -m cocotb_tools.check_results results.xml
```

The **23 RTL tests and 3 assembler tests** passed locally. The last linked GDS, precheck, and gate-level pass is the earlier UART/TMP117 revision at `77e1064`. Use a new workflow run to establish the result for the current frozen RTL. [Baseline workflow](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48376101677)
