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
| Loader and memory | Legacy and extended upload frames, rejected lengths, incomplete frames, branch and return across address 127, execution at address 255, 64-byte preload, and reset. |
| Pin instructions | Timed drive, open-drain release, atomic output updates, synchronized inputs, edge waits, and remapped shifts in both bit orders. |
| UART | Fixed-byte transmit, receive and echo, input bit-period offsets, false starts, framing errors, and recovery. |
| I²C TMP117 | Address matching, repeated START, device ID, soft reset, `Data_Ready`, and the fan cycle at 100 and 400 kHz. The test uses shortened conversion and scenario delays. |
| SPI | All four modes, SCK timing, continuous chip select, ten-byte packets, early and late mismatches, and stored replies. |
| Hardware burst | At a 60 MHz simulated core clock, exchanges three bytes at 2.5 MHz in SPI modes 0–3 and in both bit orders, including an RX mismatch at the buffer boundary. Sends a raw 1.5 Mbit/s timed serial stream, stops on reset, and rejects overflow, pin conflicts, and undersized periods. |
| External-clock burst | At a 60 MHz simulated core clock, exchanges two bytes under an external clock in all four modes and both bit orders. Checks that the clock pin stays released, that a clock pause leaves the burst active, that RX reaches buffer byte 63, and that reset aborts the transfer. |
| PS/2 | Seven scan-code bytes, odd parity, start and stop bits, clock and data timing, host inhibit, and return to idle. |
| Low-speed USB | Tests check packet encoding, receive clock recovery, framing, and CRCs. The GET_DESCRIPTOR tests check the four-byte language descriptor and the full 18-byte device descriptor over DATA1, DATA0, DATA1. They also check host acknowledgments, zero-length status, pin-level turnaround, and silence after rejected packets. |
| USB SET_ADDRESS | Checks zero-length DATA1 at address zero, rejection of early address probes and an invalid ACK, then silence at address zero and NAK at the assigned address after a valid ACK. |
| Combined USB upload | Runs SET_ADDRESS and the full 18-byte descriptor read without reloading. Checks the responses at address 113, data toggles, CRCs, turnaround, final status ACK, and silence for a wrong address or corrupt address-status ACK. |
| Extended USB upload | Runs SET_ADDRESS followed by both 18-byte descriptor reads at address 113 with one upload. Checks both 8+8+2 transfers, DATA toggles, CRCs, status handshakes, and final bus release at 20 MHz. |
| USB SET_CONFIGURATION | Extends the same upload with SET_CONFIGURATION for value 1. Checks the zero-length DATA1 status packet and configured pin at nominal and ±0.2% host rates. A corrupt final ACK leaves the pin low. |
| USB GET_CONFIGURATION | Reads back one-byte DATA1 `01` after SET_CONFIGURATION in the same upload. Checks the packet CRC, turnaround, OUT status handshake, and silence after a corrupt SET_CONFIGURATION status ACK. |
| USB device GET_STATUS | Continues the same upload through GET_CONFIGURATION, then reads two-byte DATA1 `00 00`. Checks CRC, turnaround, the OUT status handshake, and output release at nominal and ±2,000 ppm host rates. |
| USB GET_INTERFACE | Requests the alternate setting for interface 0 after device GET_STATUS. Checks one-byte DATA1 `00`, CRC, turnaround, and the OUT status handshake at nominal and ±2,000 ppm host rates. |
| USB SET_INTERFACE | Selects interface 0, alternate setting 0, between two GET_INTERFACE reads in one upload. Checks the zero-length IN status packet, both one-byte `00` readbacks, CRCs, and turnaround at nominal and ±2,000 ppm host rates. |
| USB interface GET_STATUS | Requests status for interface 0 after the second GET_INTERFACE. Checks the two-byte DATA1 payload `00 00`, CRC, turnaround, and the final OUT status handshake at nominal and ±2,000 ppm host rates. |
| USB endpoint 0 GET_STATUS | Continues after interface GET_STATUS and requests status for endpoint address `0x00`. Checks DATA1 `00 00`, CRC, turnaround, and completion after the final OUT status handshake. |
| Assembler | Forward and backward labels, named pins, invalid targets, instruction limits, and separate frame and usage output. |

The [frozen source manifest](rtl-freeze.sha256) records the earlier RTL used to demonstrate PS/2 as a firmware-only addition. The capacity revision tests the same PS/2 program through the legacy frame format.

## Layout and gate-level checks

The [GDS workflow](../.github/workflows/gds.yaml) runs a full **60 MHz SRAM** build on pushes to `main` for the `ihp-sg13cmos5l` PDK. A full run generates the submission artifact, runs Tiny Tapeout precheck and gate-level simulation, and deploys the viewer on `main`. The [docs workflow](../.github/workflows/docs.yaml) builds the datasheet PDF.

For a manual run, open **Actions → gds → Run workflow** and select the branch.

| Input | Choices | Default |
| --- | --- | --- |
| `clock_mhz` | `60`, `48`, or `20` MHz | `60` |
| `flow` | `full` for GDS and follow-on checks, or `global-route` for routing congestion and estimated timing | `full` |
| `instruction_memory` | `sram` for the IHP macro, or `flops` for flip-flop memory | `sram` |
| `librelane_version` | `auto`, `3.1.0rc1`, or `3.1.0.dev4` | `auto` |

The auto toolchain selects LibreLane `3.1.0.dev4` for SRAM and `3.1.0rc1` for flip-flops. The clock input sets the hardening constraint and build metadata. The compatibility tests use a 20 MHz stimulus, and the targeted transfer tests set their own 60 MHz clock.

To run the SRAM RTL variant locally, place the IHP `RM_IHPSG13_1P_256x32_c2_bm_bist.v` and `RM_IHPSG13_1P_core_behavioral_bm_bist.v` models in one directory and run `python test/run_rtl.py --sram-model-dir PATH`.

For a local gate-level simulation, obtain the final Verilog netlist from a matching hardening run, place it at `test/gate_level_netlist.v`, and set `PDK_ROOT` to the installed PDK parent directory. Then run these commands from `test/`.

```sh
make -B GATES=yes
python -m cocotb_tools.check_results results.xml
```

## Recorded results

The local suite passed all 49 RTL tests with each instruction-memory implementation and all 3 assembler tests. It covers the extended upload boundary and the USB sequence through endpoint 0 GET_STATUS at 20 MHz, plus targeted SPI, external-clock exchange, and raw timed output cases at 60 MHz.

Commit `4a01ca3` generated an IHP CMOS5L GDS for the 256-word SRAM design at 60 MHz. Post-route STA had +3.7366 ns worst setup slack, +0.1232 ns worst hold slack, and zero total negative slack across all three corners. The timing report recorded up to four maximum-slew violations per corner. OpenROAD confirmed both SRAM supply nets connected, LVS passed, and Tiny Tapeout precheck passed. The netlist passed all 36 gate-level tests in that commit with 20 MHz stimulus. [Build and timing reports](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49535991884) · [Precheck](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49535991884/job/152524201329) · [Gate-level tests](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49535991884/job/152524201425)

All eight newer USB checkpoints through endpoint 0 GET_STATUS passed locally on that archived gate-level netlist with Icarus 13 and the matching IHP simulation models. The loader register and hardware burst are changes in the subsequent RTL candidate.

### Transfer candidate at 60 MHz

Commit `9c68782` passed IHP CMOS5L global routing and timing analysis at a 16.667 ns clock period using LibreLane `3.1.0.dev4`. Setup and hold total negative slack were zero at the nominal corner. The worst setup path ran from the instruction SRAM to `uio_out[5]`. [Diagnostic run](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49763332067) · [Reports](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49763332067/artifacts/16981807184)

| Nominal global-route metric | SRAM baseline | Transfer candidate |
| --- | ---: | ---: |
| Worst setup slack | +9.013 ns | +7.131 ns |
| Worst hold slack | +0.269 ns | +0.316 ns |
| Routing demand | 6.20% | 6.68% |
| Routing overflow | 0 | 0 |
| Standard-cell area | 115,383 µm² | 127,621 µm² |
| Maximum-slew violations | 0 | 0 |

The four SRAM input slew warnings on the baseline appeared after detailed routing and parasitic extraction. Both versions had zero slew violations at global route.

### Full transfer build at 60 MHz

Commit `2d98401` added per-pin slew reporting to the candidate's unchanged RTL and produced the IHP CMOS5L GDS with LibreLane `3.1.0.dev4`. OpenROAD confirmed both supply nets connected, LVS passed, and Tiny Tapeout precheck passed with the CMOS5L KLayout deck. All three corners had zero setup and hold total negative slack and zero maximum-slew violations. [Full build](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49768728288) · [Post-route reports](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49768728288/artifacts/16986012054) · [Precheck](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49768728288/job/153332072826)

| Post-route corner | Worst setup slack (ns) | Worst hold slack (ns) | A_DIN[20] slew (ns) | A_DIN[21] slew (ns) | A_DIN[22] slew (ns) | A_DIN[23] slew (ns) | SRAM slew limit (ns) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fast | +8.9432 | +0.1355 | 0.2447 | 0.1982 | 0.1891 | 0.2214 | 0.3800 |
| Typical | +6.5701 | +0.3326 | 0.3767 | 0.3048 | 0.2905 | 0.3421 | 0.4760 |
| Slow | +2.3782 | +0.6897 | 0.5796 | 0.4698 | 0.4480 | 0.5277 | 0.5952 |

Slew values are the largest reported rise or fall transitions. All four SRAM inputs passed in every corner. The smallest margin was 15.6 ps on `A_DIN[20]` in the slow corner.

All 36 gate-level tests passed on this netlist at 20 MHz stimulus. The external-clock burst is a later RTL change. [Gate-level job](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49768728288/job/153332073028)

### Earlier baseline

The earlier baseline at `e240fa5` passed 33 RTL tests, 3 assembler tests, 33 gate-level tests, and Tiny Tapeout precheck. [RTL and assembler run](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48721581043) · [GDS and precheck](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48721581420) · [Datasheet build](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48721581186)
