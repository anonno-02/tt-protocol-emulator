# Verification

[Project overview](../README.md) · [Instruction reference](../docs/isa.md) · [Demo and bench guide](../docs/bench.md) · [USB simulation guide](../docs/usb.md) · [Ethernet simulation guide](../docs/ethernet.md)

## Current verification status

| Check | Result |
| --- | --- |
| Flip-flop RTL regression | 87/87 passed |
| SRAM RTL regression | 87/87 passed |
| Assembler | 3/3 passed |
| Frozen SRAM layout at 60 MHz | GDS and precheck passed; see [corner results](#framed-buffered-rtl-freeze-at-60-mhz) |
| GitHub gate-level regression at `67b8492` | 65/65 passed |
| Physical bench | Pending |

The 87-test results come from local RTL simulation of the latest USB and Ethernet upload programs. The published gate-level run covers the earlier 65-test revision.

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

To capture the 60 MHz buffered SET_ADDRESS and both-descriptor transfer, run `COCOTB_TEST_FILTER='test_hardware_usb_nrzi_framed_set_address_and_both_descriptors_60mhz$' make -B` from `test/` in a POSIX shell. The test uploads one program and drives the host side of the transfer.

## Coverage

The cocotb tests exercise the top level through the same loader and programmable pins available on the demo board. Independent bus models generate inputs and check the received bytes, timing, and pin directions.

| Area | Coverage |
| --- | --- |
| Loader and memory | Legacy and extended upload frames, rejected lengths, incomplete frames, branch and return across address 127, execution at address 255, 64-byte preload, and reset. |
| Indexed buffer access | Walks linked packet-table rows, writes indexed results and a sequential log, checks optional increment, rejects address overflow without wrapping, and checks the last byte and written length. |
| SWD IDCODE | At a 60 MHz core and 1 MHz SWCLK, checks the 32-bit IDCODE and even data parity, consecutive reads, one-clock turnarounds in both directions, and silence after a bad request parity bit. |
| Pin instructions | Timed drive, open-drain release, atomic output updates, synchronized inputs, edge waits, and remapped shifts in both bit orders. |
| UART | Fixed-byte transmit, receive and echo, input bit-period offsets, false starts, framing errors, and recovery. |
| I²C TMP117 | Address matching, repeated START, device ID, soft reset, `Data_Ready`, and the fan cycle at 100 and 400 kHz. The test uses shortened conversion and scenario delays. |
| SPI | All four modes, SCK timing, continuous chip select, ten-byte packets, early and late mismatches, and stored replies. |
| Hardware burst | At a 60 MHz simulated core clock, exchanges three bytes at 2.5 MHz in SPI modes 0–3 and in both bit orders, including an RX mismatch at the buffer boundary. Sends a raw 1.5 Mbit/s timed serial stream, stops on reset, and rejects overflow, pin conflicts, and undersized periods. |
| External-clock burst | At a 60 MHz simulated core clock, exchanges two bytes under an external clock in all four modes and both bit orders. Checks that the clock pin stays released, that a clock pause leaves the burst active, that RX reaches buffer byte 63, and that reset aborts the transfer. |
| Timed receive burst | At a 60 MHz simulated core clock, checks the midpoint sample and subsequent sample spacing with 40- and 39-clock bit periods. Tests both bit orders and reads back two captured bytes at buffer addresses 62 and 63. |
| Timed NRZI | At a 60 MHz simulated core clock, checks complementary J/K outputs and 40-clock symbols for low-speed USB SYNC and ACK. Independently drives that waveform into RX, checks both initial polarities, and reads back the decoded bytes across the buffer boundary at byte 63. |
| USB bit stuffing | At 60 MHz, checks every 40-clock TX symbol and RX byte readback when runs of ones span bytes. Covers a trailing stuffed bit and verifies error status and buffer contents when an interior or final stuffed transition is missing. |
| USB CRC5 and CRC16 | At 60 MHz, compares TX against known token and data packet waveforms and feeds those waveforms into RX. Includes a zero-length data packet, stuffing at the CRC boundary and after the final CRC bit, and distinct status for a corrupt CRC or missing stuff transition. |
| Buffered USB clock recovery | At 60 MHz, checks an eight-byte DATA1 packet and CRC16 with ±15,000 ppm host-rate offset and jitter up to 40 ns in the same cases. The fixed-phase control rejects those waveforms. A separate recovery case waits 80 µs for the start and tolerates jitter up to 65 ns at the nominal bit rate. |
| Framed buffered USB SETUP | At 60 MHz, checks a SETUP token, eight-byte DATA0 packet, and device ACK with two SE0 bit times, one J bit time, and bus release. Measures 2.07–2.12 µs from host EOP J to ACK SOP at nominal and ±1.5% host rates. Checks silence after bad SYNC, PID complement, CRC, or EOP. |
| Framed buffered USB GET_DESCRIPTOR | At 60 MHz, verifies the full 18-byte device descriptor as 8+8+2 bytes over DATA1, DATA0, DATA1. Checks each host ACK, the zero-length DATA1 status stage, turnaround of 1.82–2.13 µs, and final bus release. It also verifies short requests and rejection of invalid handshakes and status packets. |
| Framed buffered USB SET_ADDRESS and GET_DESCRIPTOR | At 60 MHz, verifies a malformed status ACK leaves address zero active, a valid ACK commits the switch, and the full device descriptor transfers in the same upload at addresses 5, 42, and 113. |
| Framed buffered USB SET_ADDRESS and both descriptors | At 60 MHz, verifies both 18-byte reads at the assigned address, in both orders and with a repeated first read. Checks 8+8+2 payload bytes, DATA toggles, CRC, EOP, host ACKs, status stages, turnaround, and completion only after both descriptor types have been served. |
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

The [framed buffered RTL manifest](rtl-framed-buffered-freeze.sha256) identifies the current 60 MHz SRAM freeze. The [earlier manifest](rtl-freeze.sha256) records the RTL used to demonstrate PS/2 as a firmware-only addition.

### Ethernet checkpoints

All ten checkpoints run at a 60 MHz core clock and 10 Mbit/s line rate. The uploaded programs use the frozen RTL and pass with both instruction-memory implementations.

| Test in `test.py` | Coverage |
| --- | --- |
| `test_ethernet_manchester_tx_60mhz` | All byte values, exact half-bit timing, buffer boundary |
| `test_ethernet_manchester_rx_recovery_60mhz` | Raw receive, clock recovery, drift and jitter |
| `test_ethernet_manchester_preamble_sfd_60mhz` | Qualified preamble, SFD, rejected candidates and rearming |
| `test_ethernet_crc32_generate_60mhz` | Independent CRC-32 known answers and buffer boundary |
| `test_ethernet_crc32_fcs_validation_60mhz` | Valid and corrupted minimum-size frames |
| `test_ethernet_full_frame_tx_60mhz` | Full 72-byte wire stream, continuous timing and generated FCS |
| `test_ethernet_frame_responder_60mhz` | FCS validation, fixed reply and turnaround |
| `test_ethernet_repeated_dynamic_responder_60mhz` | Repeated commands, MAC checks and rejection |
| `test_ethernet_arbitrary_fcs_responder_60mhz` | Arbitrary payload, optional edits and on-chip reply FCS |
| `test_ethernet_configurable_mac_responder_60mhz` | Configured local MAC, arbitrary peer, repeated accepted and rejected frames |

[Ethernet program catalog, upload commands, pin assignments and measured results](../docs/ethernet.md)

### Buffered control responder checkpoints

Each of the following cocotb tests uploads the same 256-word firmware from `usb_ls_buffered_control_program.py` and exercises it at a 60 MHz core clock. The tests run through the normal nibble loader and digital USB pins.

| Test suffix (`test_usb_buffered_final_…`) | Verification |
| --- | --- |
| `01_set_configuration` | Selection commits only after a valid status ACK, including a lost-ACK retry. |
| `02_get_configuration` | Returns 0, then 1 after selection, then 0 after deconfiguration. |
| `03_device_status` | Returns `0000` for the device. |
| `04_get_interface` | Returns alternate setting 0. |
| `05_set_interface` | Completes alternate setting 0 and checks readback. |
| `06_interface_status` | Returns `0000` for interface 0. |
| `07_endpoint_status` | Returns `0000` for endpoint zero. |
| `08_variable_descriptor_lengths` | Reads at address zero and the assigned address with lengths 1, 8, 9, 18, 64 and 256. |
| `09_invalid_requests` | Checks silence for a foreign address and corrupt CRC, STALL for several unsupported requests, and retained configuration. |
| `10_retransmissions` | Retransmits the same DATA1 payload after a missing ACK and ACKs a repeated zero-length OUT status. |
| `11_bus_reset` | A 10 ms SE0 interval while idle resets address/configuration and permits another enumeration without reload. |
| `12_end_to_end_stress` | Repeated descriptor requests, configuration and status requests at nominal and ±1.5% host rate with edge jitter. |

The individual checkpoint runs checked 169 responses with turnaround between 1.80 and 3.75 µs. To reproduce these tests, set `COCOTB_TEST_FILTER='test_usb_buffered_final_.*'` with the existing Make or Python runner. The HDL hashes remain those in the frozen manifest. [Protocol scope and limitations](../docs/usb.md#reusable-endpoint-zero-control-responder)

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

The [current verification status](#current-verification-status) summarizes the latest local and published regression results. The following sections record the earlier hardening checkpoints, culminating in the 60 MHz framed buffered freeze.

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

### Framed buffered RTL at 60 MHz

The SRAM build of `04dff773` generated the IHP CMOS5L GDS with LibreLane `3.1.0.dev4` and passed Tiny Tapeout precheck with CMOS5L KLayout DRC. Setup and hold total negative slack were zero in all three corners. The typical and slow corners exceeded the SRAM input slew limits. [GDS run](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50085405694) · [Post-route reports](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50085405694/artifacts/17134011855) · [Precheck](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50085405694/job/154433421133)

| Post-route corner | Worst setup (ns) | Worst hold (ns) | A_DIN[20] slew (ns) | A_DIN[21] slew (ns) | A_DIN[22] slew (ns) | A_DIN[23] slew (ns) | SRAM slew limit (ns) | Max-slew violations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fast | +8.0929 | +0.1130 | 0.3370 | 0.3378 | 0.3095 | 0.2749 | 0.3800 | 0 |
| Typical | +5.2481 | +0.2956 | 0.5174 | 0.5186 | 0.4759 | 0.4243 | 0.4760 | 2 |
| Slow | +0.2528 | +0.6240 | 0.7981 | 0.7999 | 0.7352 | 0.6576 | 0.5952 | 5 |

The typical violations are on `A_DIN[20:21]`. The slow violations cover all four listed data inputs and `A_WEN`, which reached 0.6468 ns. Each corner also reports 74 maximum-fanout violations on clock buffers and one maximum-capacitance violation on `A_DOUT[10]`.

### Framed buffered RTL freeze at 60 MHz

The framed buffered RTL is frozen at commit `9b23dc76`. The [SHA-256 manifest](rtl-framed-buffered-freeze.sha256) records the exact HDL blobs built on GitHub. The SRAM hardening flow inserts five `sg13cmos5l_buf_8` cells near the target macro pins after global routing. The final DEF confirms one dedicated buffer drives each pin. Setup and hold total negative slack were zero, all three corners had zero maximum-slew violations, and Tiny Tapeout precheck passed with CMOS5L KLayout DRC. [Source snapshot](https://github.com/anonno-02/tt-protocol-emulator/commit/9b23dc76a766402b2fec9d4a6ecaaf70ae0acacf) · [GDS run](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50093231071) · [Post-route reports](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50093231071/artifacts/17137105468) · [Precheck](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50093231071/job/154454742660)

| Post-route corner | Worst setup (ns) | Worst hold (ns) | A_DIN[20] slew (ns) | A_DIN[21] slew (ns) | A_DIN[22] slew (ns) | A_DIN[23] slew (ns) | A_WEN slew (ns) | Max-slew violations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fast | +8.1274 | +0.1121 | 0.0292 | 0.0315 | 0.0296 | 0.0297 | 0.0295 | 0 |
| Typical | +5.3022 | +0.2956 | 0.0450 | 0.0485 | 0.0452 | 0.0456 | 0.0451 | 0 |
| Slow | +0.4200 | +0.6239 | 0.0717 | 0.0779 | 0.0723 | 0.0729 | 0.0712 | 0 |

The freeze uses the setup, hold, slew, and Tiny Tapeout precheck results. The STA reports also record 74 maximum-fanout violations and one maximum-capacitance violation per corner, with the same counts as the previous run.

The subsequent firmware-only revision `67b8492` passed all 65 GitHub gate-level tests on the frozen SRAM netlist. [Gate-level job](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50103194721/job/154493006173)

### Earlier baseline

The earlier baseline at `e240fa5` passed 33 RTL tests, 3 assembler tests, 33 gate-level tests, and Tiny Tapeout precheck. [RTL and assembler run](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48721581043) · [GDS and precheck](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48721581420) · [Datasheet build](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48721581186)
