# Verification

[Project overview](../README.md) · [Instruction reference](../docs/isa.md) · [Demo and bench guide](../docs/bench.md) · [USB simulation guide](../docs/usb.md) · [Ethernet simulation guide](../docs/ethernet.md) · [CAN simulation guide](../docs/can.md)

## Current verification status

| Check | Result |
| --- | --- |
| V1.0 H6 flip-flop RTL regression | 141/141 passed on the combined build |
| V1.0 H6 SRAM RTL regression | 141/141 passed on the combined build |
| Assembler and host frame validation | 9/9 passed |
| V1.0 study and trace decoder tests | 16/16 passed |
| V0.5 frozen SRAM layout at 60 MHz | GDS and precheck passed; see [corner results](#framed-buffered-rtl-freeze-at-60-mhz) |
| V1.0 H7 right-edge candidate | Local geometry checked. Awaiting the [60 MHz diagnostic and buffer review](#h7-candidate-runs). |
| V1.0 H7 75-buffer candidate | Local configuration verified. Full GDS, precheck and gate-level results pending. [Candidate and reproducibility](../docs/v1-area-budget.md#h7-75-buffer-candidate) |
| V1.0 H7 73-buffer build | GDS, 10/10 prechecks and 141/141 gate-level tests passed at 60 MHz. Setup, hold and slew pass at all corners. Two capacitance violations remain per corner. [H7 results](../docs/v1-area-budget.md#h7-73-buffer-signoff-run-at-60-mhz) |
| V1.0 H6 global-route physical review | Four SRAMs; typical setup +5.105 ns and hold +0.261 ns; zero overflow; 17 instruction SRAM input slew violations. [Measured results](../docs/v1-area-budget.md#h6-physical-feasibility-at-60-mhz) |
| [GitHub gate-level regression at `16634b5`](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50525945731/job/155907425882) | 87/87 passed |
| Standalone JTAG clock sweep | Passed with each instruction memory |
| Targeted Classic CAN transmission, reception, on-chip framing and active transactions | 10/10 passed with each instruction memory |
| 1-Wire DS18B20 discovery and function commands | 6/6 passed with each instruction memory |
| DHT11/DHT22 response, repeated transactions and boundaries | 5/5 passed with each instruction memory |
| Physical bench | Pending |

### V1.0 H6 verification

The combined four-bank build preserves all 136 H5 test names, including the five event and five waveform cases, and adds five 60 MHz combined-recorder checks. All H4/H5 uploads use their previous layouts; version 7 selects the two independent banks using commands 8 and 9.

| H6 test | Verified behavior |
| --- | --- |
| Simultaneous writes and full isolation | Both recorders write on the same 256 consecutive source cycles, waveform freezes, event detects later loss, readback preserves every record |
| Event stops while waveform runs | Event freezes before the waveform trigger; readout of the event bank and refusal of an active waveform read leave its trigger timeline intact |
| Interleaved readback and reset | Swap banks midway through header/word readout, preserve nibble cursors, clear both histories on reset, reject malformed or incomplete frames |
| Recording modes and feedback | Neither, event-only, waveform-only and simultaneous capture produce identical output latch, OE and rule-status sequences |
| Correlated reactive signature | Accepted and early SPI/DHT22 cases, actual pin-level response, matching event and waveform trigger timestamps, offline replay and exported CSV/VCD |

Both memory variants passed the five targeted checks and the full combined RTL regression. Independent XML inventory comparison confirmed 141 unique executed cases per variant, including the original 114 V0.5 tests, with zero missing, duplicate, skipped or failed cases. Eight parallel simulation groups completed in 21 minutes. All nine assembler/host and 16 model/decoder tests passed. The separate `dual_trace_range_tb` supplies the two final 32-bit source cycles to both recorders, checks that both banks freeze at the maximum, and interleaves header/record reads. Both memory variants passed this isolated boundary test.

```sh
iverilog -g2012 -s dual_trace_range_tb -o range.vvp src/event_recorder.v src/waveform_recorder.v test/dual_trace_range_tb.v
vvp range.vvp
```

Use the SRAM behavioral models and `-D VICARIUS_INSTRUCTION_SRAM -D FUNCTIONAL -D SIM` for the SRAM version.

#### Correlated signature experiment

| Case | SPI success | DHT qualification / waveform trigger | Preamble marker | Waveform end | Event end |
| --- | ---: | ---: | ---: | ---: | ---: |
| Early request | 593 | 54,600 | — | 66,060 | 79,704 |
| Accepted request | 593 | 90,601 | 92,397 | 102,120 | 433,718 |

Each capture contains 256 waveform samples at divider 60. The live and replayed first rule report early/pass for the two cases, with the second rule reporting timeout/pass. The accepted DHT22 frame is `02 92 80 7B 8F`. The preamble marker at cycle 92,397 precedes the first scheduled sample asserting DHT output enable by less than one divider. In the early case the sensor never enables its output. The event recorder remains active during waveform capture/readback, as shown by its later end cycles.

Generate the upload with `python test/dual_program.py --reactive --record-both`. Run `python test/run_rtl.py` for the complete combined suite, or set `COCOTB_TEST_FILTER=test_h6_` to select the five new tests. Add `--sram-model-dir test/sim_build` for the SRAM model. The results include `dual_pass_event.hex`, `dual_pass_event.csv`, `dual_pass_wave.hex`, `dual_pass_wave.vcd` and equivalent early-request files. The event and waveform decoders retain a common absolute epoch.

The [mapped H6 area](../docs/v1-area-budget.md#h6-mapped-dual-recorder-candidate) is 256,138.73 µm² of standard cells and four SRAMs. The single [60 MHz four-SRAM diagnostic](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51262373569) passed the global-route flow, with 38.53% legal-row occupancy and positive typical setup and hold slack. [Physical review](../docs/v1-area-budget.md#h6-physical-feasibility-at-60-mhz) records the slew, fanout and grid checks still required for H7.

### V1.0 H5 verification

The independent waveform-only build selects `VICARIUS_WAVEFORM_ONLY`. Its five pin-level cases at a nominal 60 MHz verify the [version-6 capture format](../docs/isa.md#v10-waveform-capture-h5) using the external loader handshake.

| H5 test | Verified behavior |
| --- | --- |
| Dividers and physical pin samples | Dividers 1, 6, 60, 600 and 1,024; prehistory 0, 128 and 255; wrapped and early-trigger captures; independent comparison of every retained input/output/OE sample in split allocations |
| Pin, rule and simultaneous triggers | Rising/falling synchronized pin edges, event and rule triggers on the same edge, both rule banks, timeout without a stop marker |
| Manual stop, trigger and retrigger | Untriggered frozen history, manual trigger, discarded retrigger, full post-trigger budget, stable reread and continued pin activity |
| Pending stop, disabled and invalid frames | Stop between trigger and first sample, disabled capture, invalid configuration, incomplete upload and reset during readback |
| Reactive waveform | SPI/DHT22 pin-level accepted and early-request cases, trigger alignment, preamble output-enable timing, rule status and VCD export |

All 126 original and H1–H3 compatibility cases and five H5 cases passed on the waveform-only build. The five H4-specific cases passed independently on the event-only configuration. The complete inventory has 136 unique tests per memory model.

| H5 full regression | Waveform-only | Event-only | Total passed | Failed | Skipped |
| --- | ---: | ---: | ---: | ---: | ---: |
| Flip-flop memory | 131 | 5 | 136 | 0 | 0 |
| SRAM memory | 131 | 5 | 136 | 0 | 0 |

Elapsed wall time was 19m 43s across both variants. XML coverage was checked for every expected test with zero missing or duplicate cases. The initial targeted flip-flop case used an invalid SET_PINS test operand; correcting the fixture resolved it, and the final regression passed. Eight assembler/host tests, including mocked waveform trigger/readback, and sixteen architecture/decoder checks passed.

The table below shows exact results for the divider sweep, with `P` the requested prehistory and the trigger expressed in source core cycles.

| D | P | Trigger cycle | First sample | Last sample | Valid samples |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 0 | 19 | 19 | 274 | 256 |
| 1 | 255 | 301 | 46 | 301 | 256 |
| 6 | 128 | 904 | 138 | 1,668 | 256 |
| 60 | 128 | 181 | 0 | 7,860 | 132 |
| 600 | 255 | 2,401 | 0 | 3,000 | 6 |
| 1,024 | 255 | 4,097 | 0 | 5,120 | 6 |

The standalone range test drives the recorder at source cycles `FFFFFFFE` and `FFFFFFFF`. Both memory variants preserve the final samples, freeze and return the timestamp range flag.

```sh
iverilog -g2012 -s waveform_recorder_range_tb -o range.vvp src/waveform_recorder.v test/waveform_recorder_range_tb.v
vvp range.vvp
```

Include the SRAM behavioral models and `-D VICARIUS_INSTRUCTION_SRAM -D FUNCTIONAL -D SIM` for the SRAM version.

#### Recorded waveform experiment

The reactive upload uses D=60 and P=64. The exact trigger cycle for the early poll is 54,600 and the accepted poll 90,601, agreeing with H4's event logs. Both captures contain 256 samples. The accepted DHT22 low preamble starts about 30 µs after qualification and lasts about 80 µs. The early case never enables the DHT output and rule 2 records a timeout. The capture follows the source timeline even when the trigger falls between scheduled samples.

| Case | First sample | Trigger | Last sample | Rule 1 | Rule 2 |
| --- | ---: | ---: | ---: | --- | --- |
| Early | 50,760 | 54,600 | 66,060 | Early | Timeout |
| Accepted | 86,820 | 90,601 | 102,120 | Pass | Pass |

Generate the demo with `python test/dual_program.py --reactive --record-waveform`. From the repository root run `python test/run_rtl.py --waveform-only` for H5 tests, or add `--sram-model-dir test/sim_build` for the SRAM models if available there. Use `--waveform-only --compatibility` to run H1–H3 and the original protocol suite on the waveform-only hardware. Run `python test/run_rtl.py --event-only` for the independent H4 recorder tests. The default H6 runner includes both recorders and the complete suite.

Local evidence under `test/sim_build/v1-h5-regression/sram/h5/` includes the chronological raw captures `waveform_ring.hex`, `waveform_pass.hex` and `waveform_early.hex` and their exported VCD files. Run `python tools/waveform_capture.py waveform_pass.hex --vcd waveform_pass.vcd` after copying a capture. The VCD export was reproduced byte-for-byte from the actual SRAM readback.

The [measured area](../docs/v1-area-budget.md#h5-mapped-waveform-only-candidate) is 245,891.19 µm² mapped standard cells, including a 21,821.30 µm² waveform controller, and three SRAM macros. Full physical qualification remains pending.

### V1.0 H4 verification

The complete 131-test inventory preserves all 126 H3 cases, including the 114 V0.5 compatibility cases. The five additional H4 cocotb cases use the external loader handshake to read every event record at a nominal 60 MHz. The upload and record protocol are specified in the [ISA](../docs/isa.md#v10-event-capture-h4).

| H4 test | Verified behavior |
| --- | --- |
| Event merging and disabled capture | Single engine, both split allocations, simultaneous and repeated marker masks, independent pin observation and zero capture when disabled |
| Long gaps and timestamp boundaries | 65,534, 65,535, 65,536 and 131,070 clock gaps, exact empty extension words and event priority on the maximum-delta edge |
| Full and lost without overwrite | All 256 addresses, full versus lost, loss on an additional event or quiet-gap extension, stable reread, out-of-range stream termination and reset invalidation |
| Readback isolation and frame errors | Refusal while active, repeated pin activity during readback, preserved rule verdict, malformed configuration and incomplete upload rejection |
| Reactive trace and offline replay | SPI reply, accepted DHT22 reading and rejected early poll, chronological SRAM readout and independent evaluation of both timing rules |

The capture range is separately tested with explicit source cycle inputs at `FFFFFFFE` and `FFFFFFFF`. Both memory models preserved the last record and returned the range flag and maximum timestamp without wrapping.

```sh
iverilog -g2012 -s event_recorder_range_tb -o range.vvp src/event_recorder.v test/event_recorder_range_tb.v
vvp range.vvp
```

The SRAM model uses the same testbench with `-D VICARIUS_INSTRUCTION_SRAM -D FUNCTIONAL -D SIM` and the two IHP behavioral model files included.

| H4 full local regression | Logged passes before interruption | Resumed XML passes | Total passed | Failed |
| --- | ---: | ---: | ---: | ---: |
| Flip-flop memory | 97 | 34 | 131 | 0 |
| SRAM memory | 97 | 34 | 131 | 0 |

The first run was interrupted before its XML results were written. The exact 97 completed test names per variant were retained from the cocotb pass logs. The remaining 34 tests per variant ran in eight shards and completed in 9m 00s on Dec 23. The combined coverage check found zero missing, duplicated or failed tests. Original logs are in `test/sim_build/v1-h4-regression/` and resumed XML, logs and `combined-summary.json` are in `test/sim_build/v1-h4-resume/`. An initial flip-flop targeted group failed to open its waveform file; all its tests subsequently passed in the resumed regression. Six assembler and host tests, including mocked board readback, and fourteen architecture/decoder tests passed.

#### Recorded SPI/DHT22 experiment

The following source-cycle timestamps came from SRAM readback using the version-5 upload. Relative to the SPI marker, the passing request arrived after 90,008 clocks and the DHT preamble followed 1,796 clocks later. The early request arrived after 54,007 clocks and produced no preamble marker.

| Case | SPI match | Qualified request | Sensor preamble | Rule 1 | Rule 2 |
| --- | ---: | ---: | ---: | --- | --- |
| Early | 593 | 54,600 | — | Early | Timeout |
| Accepted | 593 | 90,601 | 92,397 | Pass | Pass |

The early capture contains two records. The passing capture contains nine records, including six empty long-gap extensions. Neither has a lost record. Rule replay from the host readback matches the live rule outputs and the independently decoded DHT22 payload `02 92 80 7B 8F`.

Generate the marked program with `python test/dual_program.py --reactive --record-events`. Select the new cases with `COCOTB_TEST_FILTER=test_h4_`. Local waveform and readback evidence is under `test/sim_build/v1-h4-targeted/sram/reactive/`, including `tb.fst`, `reactive_pass.hex`, `reactive_pass.csv`, `reactive_early.hex` and `reactive_early.csv`. Run the [decoder](../tools/event_capture.py) on the saved hexadecimal readback to reproduce the CSV and reclassify timing windows.

The [H4 area measurement](../docs/v1-area-budget.md#h4-mapped-event-only-candidate) maps 228,716.16 µm² of standard cells, 2,294 sequential cells and three SRAMs. The standalone event recorder adds 10,313.84 µm² of mapped logic. Final placement and all-corner timing remain open.

### V1.0 H3 verification

Four additional cocotb cases verify the timing-rule implementation at a nominal 60 MHz. Both instruction-memory variants passed the full regression. It retains all 122 H2 test names, including the 114 V0.5 compatibility cases.

| H3 test | Verified behavior |
| --- | --- |
| Timing rules against reference | Both rules, coincident start/stop tags, inclusive deadlines, overlap, rearming, reset and ten deterministic randomized event streams |
| Feedback and invalid configuration | Exact four-cycle registered status, visibility on the following instruction edge, malformed rule rejection and legacy upload recovery |
| Real window boundaries | Clock gaps of 59,999, 60,000, 60,001, 119,999, 120,000 and 120,001 for the 1–2 ms window |
| Reactive SPI/DHT22 | Independent SPI reply and DHT host-poll drivers, pin-level response decoding and measured silence on rejected requests |

The reactive example uses 23 words and 64 data bytes in engine A and 163 words and 52 data bytes in engine B. Rule 1 checks the SPI-to-poll interval. Rule 2 checks the sensor preamble against the qualified poll. Engine B reads the registered Rule 1 result before enabling its pin.

| Host case | Rule 1 | DHT22 response |
| --- | --- | --- |
| Matching SPI reply, poll after 900 µs | Early | Silent |
| Matching SPI reply, poll after 1,500 µs | Pass | Valid frame |
| Matching SPI reply, poll after 2,100 µs | Timeout | Silent |
| Mismatched SPI reply, poll after 1,500 µs | Idle | Silent |
| Matching SPI reply, no poll | Timeout | Silent |

For the passing case, the captured SRAM waveform shows 90,008 core clocks from SPI match to qualified poll and 1,796 clocks from poll to preamble. Both timing rules pass. The decoded DHT22 frame is `02 92 80 7B 8F`, with a 29.988 µs response delay, 79.997/80.080 µs preamble and bit highs of 26.066–70.097 µs.

To generate the reactive upload, run `python test/dual_program.py --reactive`. Select the four H3 cases with `COCOTB_TEST_FILTER=test_h3_` using the local runner described below. Local FSTs are in `test/sim_build/v1-h3-regression/`, with `sram/h3/reactive_timeline.csv` and `sram/h3/reactive_timing.png` derived from the SRAM trace. The CSV and PNG are local generated evidence.

The standalone Verilog counter test exercises the natural 16,777,215-clock limit, acceptance at that limit and expiry the next clock. Run from the repository root.

```sh
iverilog -g2012 -s timing_rule_max_tb -o rule-max.vvp src/timing_rule.v test/timing_rule_max_tb.v
vvp rule-max.vvp
```

| H3 full local regression | Passed | Failed | Skipped | Summed test runtime |
| --- | ---: | ---: | ---: | ---: |
| Flip-flop memory | 126 | 0 | 0 | 2h 28m 46s |
| SRAM memory | 126 | 0 | 0 | 2h 30m 22s |

Elapsed time across both variants was 43m 30s using eight concurrent simulators. Each expected case appears exactly once per variant in the combined results. Five assembler/host-parser tests and eleven architecture study tests also passed.

Hierarchical synthesis maps 214,419.18 µm² of standard cells, 2,144 sequential cells and two instruction SRAMs. The 60 MHz global-route diagnostic completed on `bf931fb` with +5.341 ns setup slack, +0.281 ns hold slack and four nominal SRAM slew violations. The review identifies provisional repair sites and confirms zero routing overflow. Final physical qualification remains pending. See the [H3 physical feasibility report](../docs/v1-area-budget.md#h3-physical-feasibility-at-60-mhz).

### V1.0 H2 verification

The 122-test inventory retains all 118 H1 cases and adds four tests of the dual-engine implementation at a nominal 60 MHz. At H2 the version rejection tests used unsupported version 4. H3 implements version 4 and updates those checks to reject version 5. Seven independent groups per memory variant ran with up to eight concurrent simulators. XML coverage was checked for every expected case.

| H2 test | Verified behavior |
| --- | --- |
| Atomic launch and pin modes | Both engines first drive on the same cycle with independent markers; 6+2 and 4+4 mappings, masked outputs, independent wait, locked ownership and legacy 8+0 recovery |
| Private memory | Independent program location 255, preload and runtime write/read at data byte 63, masked input behavior in both split modes |
| Incomplete and invalid frames | Partial A/B image, bad mode, delimiter and data count, reset while both engines drive, legacy recovery |
| Concurrent SPI/DHT22 | SPI at 2.5 MHz in mode 0 MSB-first and mode 3 LSB-first, three bytes under continuous CS, correct or mismatched reply while DHT22 responds |

The DHT22 frame in both concurrent cases was `02 92 80 7B 8F`, with 29.954 µs response delay, 79.997/80.080 µs preamble, 49.998 µs data lows and 26.066–70.097 µs data highs. The independent SPI model verified 48 clock edges, the transmitted bytes `96 00 A7` and match status for both replies. The captured SRAM trace shows DHT22 output enable asserted and DQ low during the entire 9.6496 µs SPI chip-select interval. The [dual-image generator](../test/dual_program.py) reproduces the example.

| H2 full local regression | Passed | Failed | Skipped | Summed test runtime |
| --- | ---: | ---: | ---: | ---: |
| Flip-flop memory | 122 | 0 | 0 | 54m 44s |
| SRAM memory | 122 | 0 | 0 | 56m 07s |

Elapsed time across both variants was 18m 34s. There were no missing or duplicated tests. Local results and FSTs are in `test/sim_build/v1-h2-regression/`, including `sram/h2/concurrent_spi_dht22.csv` and `concurrent_spi_dht22.png`. The filter `COCOTB_TEST_FILTER=test_h2_` selects the four H2 tests. Five assembler/host-parser tests and eleven architecture study tests passed. Hierarchical synthesis with the slow CMOS5L Liberty library mapped 190,327.31 µm² of standard cells, 1,896 sequential cells and two SRAM macros. Placement and timing qualification remain pending. The hardening preparation has been checked locally for both macro names, stripe-phase geometry and SRAM input report targets.

### V1.0 H1 verification

The H1 total of 118 tests comprised the 114-test V0.5 inventory and four H1 checks at a nominal 60 MHz. The unsupported-version fixture used version 3 at H1. The suite exercised legacy and extended uploads and marked words on both memory models. Six independent groups per variant ran with up to eight concurrent simulators. The XML inventory had zero failures, skips, missing cases or duplicates.

| H1 test | Observation |
| --- | --- |
| All addresses | All 256 masks and words, including address 255, compare cycle by cycle against an unmarked image |
| Commit and stall | Timed drive, qualified wait, two-bit shift, buffered TX, self-jumps and reset |
| Rejected and interrupted frames | Unsupported version, oversized preload, incorrect RUN, partial header/word/preload, HALT, invalid instruction, rejected burst and invalid target |
| Branch and preload | High-address call/return and jump, complete 64-byte preload, fresh legacy upload over marked SRAM locations |

| H1 local regression | Passed | Failed | Skipped | Summed test runtime |
| --- | ---: | ---: | ---: | ---: |
| Flip-flop memory | 118 | 0 | 0 | 41m 12s |
| SRAM memory | 118 | 0 | 0 | 42m 10s |

Elapsed time across both variants was 14m 01s. Local reports and captured FSTs are under `test/sim_build/v1-h1-regression/`. The `sram/h1/marker_trace.csv` and `marker_trace.png` files show the execution of the marked wait, shift, burst and self-jump example. Use `COCOTB_TEST_FILTER=test_h1_` for only the new checks. Clear the filter for the full suite.

The V0.5 source manifest still matches tag `v0.5` and local firmware snapshot `fd4cf42` on `codex/v0.5-firmware`. The H1 branch contains three modified HDL files. Its independent synthesis maps to 97,914.17 µm², up 1.75% from the V0.5 mapping. The SRAM footprint is unchanged. Physical timing and precheck of H1 remain pending.

### Historical V0.5 regression

The final V0.5 local RTL regression included the six JTAG, ten CAN, six 1-Wire and five DHT tests added after the 87-test gate-level run. All 114 expected test cases passed on each memory implementation, with zero failures and zero skipped, missing or duplicate test cases. The local run distributed the independent tests across five groups per memory variant, with up to eight simulator processes running concurrently.

| Local RTL regression | Passed | Failed | Skipped | Summed test runtime |
| --- | ---: | ---: | ---: | ---: |
| Flip-flop memory | 114 | 0 | 0 | 53m 15s |
| SRAM memory | 114 | 0 | 0 | 54m 57s |

Both regressions finished in 18m 28s of elapsed wall time with the parallel grouping. Waveform capture was enabled for the five DHT cases on each memory variant.

## Run the suite

Install Python 3.11 or later and Icarus Verilog. Confirm `iverilog -V` and `vvp -V` work in your terminal. The Python runner works from a Windows or Linux checkout and keeps its output under `test/sim_build/rtl-runner/`.

From the repository root:

```sh
python -m pip install -r test/requirements.txt
python -m pytest -q test/test_assembler.py
python test/run_rtl.py
```

Run the same suite using the SRAM instruction memory with the matching IHP behavioral models in a local directory.

```sh
python test/run_rtl.py --sram-model-dir PATH
```

See [layout and gate-level checks](#layout-and-gate-level-checks) for the model filenames and hardening workflow. The two local runs use separate build directories, `test/sim_build/rtl-runner/` and `test/sim_build/rtl-sram/`.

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
| [JTAG TAP](../docs/bench.md#jtag-tap) | Checks reset from all 16 states, IDCODE, BYPASS, all 16 instruction values, repeated scans, pause/resume, interrupted scans and TDO release. The IDCODE test also measures [clock variation and margins](#jtag-clock-limits). |
| [Classic CAN TX/RX](../docs/can.md#classic-can-transmit) | Checks 11-bit data frames at 500 kbit/s and 1 Mbit/s, all DLC values from 0 to 8, CRC-15, complementary stuff bits, frame delimiters, intermission and TXD timing. RX checks idle qualification, SOF, raw wire capture, sample timing and readback. The independent host decoder checks the captured CRC and stuffing. |
| [Classic CAN on-chip framing](#classic-can-on-chip-framing) | Generates CRC-15 and stuffs bits on-chip, then verifies unstuffed data and distinguishes stuffing, CRC and frame errors in the checked receiver. |
| [Classic CAN active transactions](#classic-can-active-transactions) | Live CRC, ACK and error flag timing, arbitration loss and transmitter bus monitoring at both CAN bit rates. |
| Pin instructions | Timed drive, open-drain release, atomic output updates, synchronized inputs, edge waits, and remapped shifts in both bit orders. |
| UART | Fixed-byte transmit, receive and echo, input bit-period offsets, false starts, framing errors, and recovery. |
| I²C TMP117 | Address matching, repeated START, device ID, soft reset, `Data_Ready`, and the fan cycle at 100 and 400 kHz. The test uses shortened conversion and scenario delays. |
| [1-Wire DS18B20](../docs/bench.md#1-wire-ds18b20) | Reset and presence timing, ROM selection and discovery, programmable conversion timing, scratchpad memory, configuration copy/recall and CRC-8 readback. |
| [DHT11/DHT22](../docs/bench.md#dht11-and-dht22) | Model-specific host start qualification, open-drain response timing, all 40 bits, on-chip checksum, repeated reads, turnaround recovery, and signed/unsigned measurement boundaries. |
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

### 1-Wire checkpoints

The combined DS18B20 firmware uses 253 instructions and 36 data bytes at a 60 MHz core clock. The upload includes all five ROM commands and six sensor function commands. The smaller 106-word ROM-only compatibility image uses eight data bytes. Cocotb resolves DQ as a pulled-up open-drain line and checks that the target never drives it high.

| Test | Coverage |
| --- | --- |
| `test_onewire_reset_read_rom_60mhz` | Combined image: rejection of 120 and 400 µs low pulses, reset widths 480/500/960 µs, full ROM reads, independent CRC-8 polynomial check, reset interrupting ROM transmission. |
| `test_onewire_match_skip_60mhz` | ROM-only compatibility image: exact and mismatched ROM addresses, Skip ROM, unsupported command, reset during a partial match and selection status. |
| `test_onewire_search_rom_60mhz` | Combined image: every ROM bit and complement, correct and wrong branch choices, both Alarm Search modes, reset during search, discovery followed by Match ROM and a CRC-checked scratchpad read without re-uploading. |

The timing fixtures include 1 and 15 µs master write-one pulses, 60 and 110 µs write-zero pulses, read-slot initiation of 1 or 6 µs and read sampling at 15 µs. The target drives the presence pulse for 120 µs and each read-zero pulse for 45 µs. Run `COCOTB_TEST_FILTER='test_onewire_'` with the normal Python runner. [Firmware and pin guide](../docs/bench.md#1-wire-ds18b20)

The firmware stores ROM, scratchpad, configuration shadow, four resolution-specific temperature values and the bit-count table in the 36-byte upload. The sensor tests use the 16,666 ps core period and independently check Dallas CRC-8 by polynomial division over the returned nine bytes.

| Test | Coverage |
| --- | --- |
| `test_onewire_scratchpad_60mhz` | Power-up 85 °C, updated TH/TL/configuration, reserved bits, copy/recall, external power indication, Read/Match/Skip ROM, wrong address rejection and scratchpad CRC. |
| `test_onewire_conversion_60mhz` | Busy and ready read slots at all four resolutions, negative temperature encoding, fractional-bit masking, repeated conversion and CRC. |
| `test_onewire_conversion_interrupted_60mhz` | Bus reset during conversion, previous reading retained while busy, distinct positive temperature and valid CRC after completion. |

The conversion fixtures use an accelerated 8 ms 12-bit conversion interval, scaled to 1, 2 and 4 ms at the lower resolutions. The default upload retains the nominal DS18B20 delays (93.75 through 750 ms). The full six-test 1-Wire regression can be selected with `COCOTB_TEST_FILTER='test_onewire_'`. All five normalized source hashes match the frozen RTL manifest.

All six 1-Wire tests passed as part of both 109-test regressions. Each memory variant produced 47 presence pulses, with delays of 30.0489–30.0653 µs and a pulse width of 119.9952 µs. The tests also checked read-zero pulse widths against 45 µs and validated the scratchpad and ROM CRCs independently. The combined Search ROM → Match ROM → Read Scratchpad sequence passed without an intervening upload. The separate focused reset and search tests passed on both memory variants before the full runs.

### DHT11 and DHT22 verification

The 161-word, 52-byte DHT responder uses one open-drain pin at a 60 MHz core clock. It computes the modulo-256 checksum from the four data bytes using indexed lookup tables. Cocotb resolves the bus, rejects any drive-high output or use of an unrelated pin, and independently decodes all 40 transmitted bits from their pulse widths.

| Test | Host start | Expected wire bytes |
| --- | ---: | --- |
| `test_dht11_60mhz` | 18 ms | `37 02 18 07 58` |
| `test_dht22_60mhz` (negative temperature) | 800 µs | `02 92 80 7B 8F` |
| `test_dht22_60mhz` (checksum overflow fixture) | 1 ms | `FF FF FF FF FC` |
| `test_dht11_repeated_boundary_60mhz` | 18 and 20 ms | `64 00 32 00 96` on repeated reads |
| `test_dht22_repeated_timing_60mhz` | 800, 900, 1,200 and 2,000 µs | `00 00 81 90 11` on repeated reads |
| `test_dht_payload_boundaries_60mhz` | 1 ms | `03 E8 03 20 0E`, `00 00 00 00 00`, `01 FE 80 7F FE`, and deterministic random data with independent checksum |

All five tests passed on each memory variant, decoding 13 valid frames per variant. DHT11 rejected 1 ms and 17.99 ms starts, and DHT22 rejected 200 µs, 790 µs and consecutive 400 µs starts. A second host low during the response delay aborted that transaction; the next valid start received a full reply. Repeat tests varied the host edge phase from 1 ps to 12,499 ps relative to a falling core-clock edge. The measured response delay was 29.950–29.965 µs, the preamble low/high widths were 79.997/80.080 µs, and every data low pulse lasted 49.998 µs. Data highs were within 0.14 µs of their nominal 26 or 70 µs values. Each response ended with a checked 50 µs trailing low and bus release. [DHT bench guide](../docs/bench.md#dht11-and-dht22)

For a waveform, use the capture-enabled DHT repeat/threshold tests. With the Python runner in PowerShell, run the following from the repository root with the matching IHP SRAM simulation models available locally.

```powershell
$env:COCOTB_TEST_FILTER = 'test_dht(11_repeated_boundary|22_repeated_timing)_60mhz$'
$env:WAVES = '1'
python test/run_rtl.py --sram-model-dir PATH
Remove-Item Env:COCOTB_TEST_FILTER, Env:WAVES
```

The resulting `test/sim_build/rtl-sram/tb.fst` includes `clk`, `uio_in[0]` (resolved DATA), `uio_out[0]`, and `uio_oe[0]` (sensor pull-low). The tests also write `output/dht11_waveform.csv` and `output/dht22_waveform.csv` in the simulator build directory, recording host and sensor pull-low transitions with the resolved bus level. These captures and the rendered waveforms show the measured 18 ms and 800 µs start pulses, preamble and data pulses. The local final regression retained an FST trace for both instruction-memory variants.

### Classic CAN verification

The ten CAN tests run through the normal loader at a 60 MHz core clock. Five tests exercise each of the two line rates, with independent frame decoding, CRC polynomial division and bus-level timing checks. See the [CAN guide](../docs/can.md) for the six upload modes, pin assignments and limitations.

| Test pair | Main coverage |
| --- | --- |
| `test_can_standard_tx_500kbps`, `test_can_standard_tx_1mbps` | [Raw TX](#classic-can-transmission), exact bit timing and complete encoded frames |
| `test_can_standard_rx_500kbps`, `test_can_standard_rx_1mbps` | [Raw RX](#classic-can-reception), idle qualification, SOF and sampling aperture |
| `test_can_encoded_500kbps`, `test_can_encoded_1mbps` | [On-chip framing](#classic-can-on-chip-framing), CRC generation/checking, stuffing and invalid frames |
| `test_can_active_tx_500kbps`, `test_can_active_tx_1mbps` | [Active transactions](#classic-can-active-transactions), ACK, arbitration and transmit errors |
| `test_can_live_rx_500kbps`, `test_can_live_rx_1mbps` | [Active transactions](#classic-can-active-transactions), live CRC, ACK timing and receive errors |

The same test module exercises SRAM and flip-flop memory. All ten CAN tests passed within each latest 114-test regression. To run only the CAN suite in PowerShell, use the existing RTL runner with the CAN test filter.

```powershell
$env:COCOTB_TEST_FILTER = 'test_can_'
python test/run_rtl.py
python test/run_rtl.py --sram-model-dir PATH
Remove-Item Env:COCOTB_TEST_FILTER
```

Replace `PATH` with the directory containing the two IHP SRAM simulation models. The complete regression includes all ten CAN tests automatically.

### Classic CAN transmission

The six-word upload uses a generic timed TX burst at a 60 MHz core clock. The generator computes the CRC-15 and stuffing before upload. A full payload has 98 bits subject to stuffing (19 header, 64 data and 15 CRC). At most 24 complementary bits and the 13-bit trailer including intermission give a 135-bit upper bound, or 17 packed bytes. The CAN ACK slot remains recessive on TXD. See the [CAN guide](../docs/can.md#classic-can-transmit) for pins, commands and scope.

| Test | Bit period | Core clocks per bit |
| --- | ---: | ---: |
| `test_can_standard_tx_500kbps` | 2 µs | 120 |
| `test_can_standard_tx_1mbps` | 1 µs | 60 |

Each rate sends a set of 14 frames, including every payload length, all-zero and all-one payloads, alternating bits, a final CRC stuff bit and a 17-byte packed frame. A separate decoder removes stuffing, checks the 11-bit identifier, DLC and payload, and validates the polynomial remainder of the received header, data and CRC sequence. The test samples every core cycle, checks the recessive trailer and intermission, and verifies that DONE asserts and TXD returns to idle. The 60 MHz simulation clock period is 16,666 ps, giving measured bit intervals of 1,999,920 ps and 999,960 ps respectively.

Both tests passed with SRAM and flip-flop instruction memory, covering 56 frame transmissions in total. The longest tested stream used identifier `0x078` and eight `0x3C` bytes, with 131 bits including intermission, 20 stuff bits and five recessive padding bits.

Run both tests with `COCOTB_TEST_FILTER='test_can_standard_tx_'` and the existing runner or Makefile. For a waveform, set `WAVES=1` with the Python runner and inspect `uio_out[0]` and `uio_out[2]`.

### Classic CAN reception

The 64-word passive receiver qualifies recessive idle with 23 checks separated by half a bit, then waits for SOF. A guard delay rejects short dominant pulses before the raw timed RX burst. It captures 17 bytes MSB first and sends them on `uio[4]` at a 5 Mbit/s diagnostic rate. The captured window begins at SOF, covers 136 bits and may contain bits following the first frame. The host decoder uses the DLC and stuffing to find the first frame's end.

| Test | CAN bit interval | Core clocks per bit |
| --- | ---: | ---: |
| `test_can_standard_rx_500kbps` | 2 µs | 120 |
| `test_can_standard_rx_1mbps` | 1 µs | 60 |

The fixtures cover all nine payload lengths, both ACK levels, a second frame immediately after a short frame's intermission, a 131-bit stream with 20 stuff bits and a final CRC stuff bit. The test varies SOF alignment across four offsets within a core clock. Long frames combine ±0.2% period offset with ±20 ns edge jitter. The TXD output stays recessive during capture and readback.

The receiver rejects a stuck-dominant bus, an eight-bit recessive gap during acquisition and a two-core-clock dominant pulse after READY. An artificial 136-bit stream places the expected level only from 55% to 72% of each bit cell after SOF, checking the fixed sampling cadence across the full buffer. The receive completion interval is about 135.7–135.8 bit periods after SOF. A host-side decoder extracts the first ID, payload and observed ACK from the full packed capture. The checked receive mode below carries out the frame checks on-chip.

Run `COCOTB_TEST_FILTER='test_can_standard_rx_'` with the existing runner to reproduce the capture tests. See [receive pin assignments and decode commands](../docs/can.md#classic-can-receive).

Both receive tests passed on both memory variants (56 frame captures and four sampling-aperture runs), together with both existing transmission tests. The observed DONE latency ranged from 135.696 to 135.771 bit periods after SOF.

### Classic CAN on-chip framing

The new upload modes use only the existing instructions and the timed burst engine. The transmitter's two-byte CRC state is stored left aligned in scratch registers. The polynomial XOR uses shift and rotation instructions with logic-zero and logic-one pad feedback on `uio[5:6]`. The stuffing loop packs wire bits into a 17-byte transmit region, inserting a complement after every run of five equal bits, including a run ending at the last CRC bit.

| Uploaded program | Instruction words | Buffer bytes |
| --- | ---: | ---: |
| CRC generation and stuffed transmission | 176 | 33 |
| Unstuffing and CRC validation | 252 | 48 |

The checked receiver waits for qualified SOF, captures the entire 136-bit window and parses the first frame. It removes stuffed bits, uses the decoded DLC to identify the CRC sequence, checks the fixed-form trailer and verifies a zero CRC remainder. The result contains a status byte and the unstuffed header, data and received CRC. Refer to the [on-chip framing guide](../docs/can.md#classic-can-on-chip-framing) for the output format and pin assignments.

| Fixture | Expected result |
| --- | --- |
| All DLCs from 0 to 8, random data, all-zero and all-one data | Valid |
| 131-bit frame with 20 stuff bits and final CRC stuff-bit fixture | Valid |
| Changed payload or CRC with corrected wire stuffing | CRC error (2) |
| Incorrect interior or final stuff bit | Stuffing error (1) |
| Dominant CRC delimiter or EOF bit, unsupported DLC | Frame error (3) |

Both `test_can_encoded_500kbps` and `test_can_encoded_1mbps` exercise 13 valid transmit and receive fixtures and seven corrupted receive fixtures each. Cocotb compares every emitted TXD bit and the unstuffed readback bytes with expected values, and checks error status independently. Eight-byte receive fixtures include a ±0.2% period offset and ±20 ns edge jitter. Both bit periods retain the exact timing of 120 and 60 core clocks per bit.

Both memory variants passed, for a total of 52 generated frames, 52 accepted frames and 28 rejected frames. The earlier four CAN tests also passed on each variant.

| CAN rate | DONE latency for valid frames, measured from SOF |
| --- | ---: |
| 500 kbit/s | 316.37–435.50 µs |
| 1 Mbit/s | 180.74–299.87 µs |

Each firmware image runs one transaction. Receive processing follows the fixed capture window, so a separate in-frame validation path is required to generate a timely ACK. The logic-zero and logic-one pad levels are fed back in simulation as for the Ethernet CRC program.

To reproduce these tests from the repository root, set `COCOTB_TEST_FILTER='test_can_encoded_'` and run the Python RTL runner with each instruction memory.

### Classic CAN active transactions

The active transmitter checks synchronized RXD during every transmitted bit. It yields if a competing node asserts dominant during a recessive identifier bit. Missing ACK and unexpected bus levels trigger a six-bit dominant error flag, followed by eight recessive delimiter bits and three recessive intermission bits. The image generates one transaction with pre-encoded wire bits.

The active receiver checks the CRC-15 while the frame is arriving. It divides the CRC state into 3-, 4-, 4- and 4-bit chunks. Indexed lookup, carry extraction and one `SAMPLE_IN` per chunk advance the state in 21 core clocks. The overlapping lookup rows and DLC table occupy 62 bytes. The main loop processes stuffing, header fields and length, and reaches the final bit dispatch 51 clocks after the logical bit sample. This fits the 60-clock bit period at 1 Mbit/s. The receiver uses SOF synchronization and a fixed sampling cadence.

| Resource | Active TX | Active RX |
| --- | ---: | ---: |
| Instruction slots | Up to 206 | 238 |
| Buffer bytes | 0 | 62 |

| Test | Coverage |
| --- | --- |
| `test_can_active_tx_500kbps`, `test_can_active_tx_1mbps` | Valid ACK; loss of arbitration to a lower-ID frame that finishes on the bus; bit monitoring error; missing ACK. |
| `test_can_live_rx_500kbps`, `test_can_live_rx_1mbps` | All nine DLC values, final CRC stuff bit, heavily stuffed data, CRC mismatch, interior/final stuff error, CRC delimiter error, ACK followed by an EOF error, unsupported DLC rejection. |

The receiver tests check every dominant pulse, its start relative to the expected bit boundary, and its complete width. They use four SOF phases and long-frame cases with ±200 ppm bit-period offset and ±10 ns injected edge jitter. The active TX tests model RXD as the dominant-low combination of the transmitted bit and peer's bit. The CRC error flag is measured after the ACK delimiter, whereas stuffing and form errors start the flag at the following bit boundary.

Both memory variants passed all four active tests. Across the two rates and two variants there were 52 valid receiver ACKs, 16 error flags without ACK, four ACKs followed by an EOF error flag, four unsupported-header rejections and 16 transmitter scenarios. The lookup transformations also matched the reference polynomial for every one of the 65,536 possible CRC-state/input combinations.

| Rate | Nominal ACK start offset | Offset with tested clock variation | ACK duration |
| --- | ---: | ---: | ---: |
| 500 kbit/s | +25.00 to +37.50 ns | −22.48 to +83.10 ns | 120 core clocks |
| 1 Mbit/s | +25.00 to +37.50 ns | +1.32 to +60.30 ns | 60 core clocks |

Offsets are measured at core falling edges relative to the host's expected bit boundary. A negative value denotes an early assertion. Every tested error flag lasted six bit periods. The receiver retains fixed SOF-referenced timing.

The SRAM waveform independently records the first 1 Mbit/s fixture (ID `0x000`, DLC 0).

| Signal event | Simulation time (ns) |
| --- | ---: |
| RXD falling at SOF | 141,402.678 |
| TXD falling in ACK slot (bit 41) | 182,426.036 |
| TXD rising at ACK release | 183,425.996 |

The output asserts 24.998 ns after the expected ACK boundary and remains dominant for 999.960 ns, or exactly 60 simulated core clocks.

The CAN guide describes the [active upload commands and status pins](../docs/can.md#classic-can-active-transactions). Run the targeted tests from the repository root with `COCOTB_TEST_FILTER='test_can_(active_tx|live_rx)_'`.

For a waveform using the Python runner in PowerShell, select `test_can_live_rx_1mbps$` as the filter and set `$env:WAVES = '1'`. The SRAM run writes `test/sim_build/rtl-sram/tb.fst`. Open it in GTKWave or Surfer and inspect RXD (`uio_in[1]`), TXD (`uio_out[0]`), DONE (`uio_out[2]`), READY (`uio_out[3]`), error (`uio_out[4]`) and valid (`uio_out[7]`). Clear both environment variables after waveform capture.

### JTAG clock limits

Use **2.5 MHz** for a symmetric TCK or **3.333 MHz** for a host that can hold TCK high twice as long as low. These rates leave margin for the tested clock variation at a 60 MHz core. The limiting factor is the time the uploaded program needs to reach its next edge wait.

| TCK low / high | Nominal rate | Minimum TDO setup | Minimum TDO hold | Passing phases |
| --- | ---: | ---: | ---: | ---: |
| 200 / 200 ns | 2.500 MHz | 133.343 ns | 250.005 ns | 9/9 |
| 183.326 / 183.326 ns | 2.727 MHz | 116.663 ns | 233.325 ns | 9/9 |
| 178.571 / 178.571 ns | 2.800 MHz | — | — | 2/9 |
| 100 / 200 ns | 3.333 MHz | 33.343 ns | 250.001 ns | 9/9 |
| 83.330 / 183.326 ns | 3.750 MHz | 16.667 ns | 233.325 ns | 9/9 |

Both memory variants produced the same results. The simulation uses a 16,666 ps core period. TCK high needs 11 core clocks to store TDI, wrap the IDCODE cursors and prepare the next output. TCK low needs five clocks to commit BYPASS and follow Update-IR directly with Select-DR. At exactly 60 MHz these budgets correspond to 183.333 ns high and 83.333 ns low. A symmetric clock needs 22 core clocks per bit. With independent pulse widths, the minimum is 16 clocks per bit. The two boundary rates have zero whole-cycle reserve.

The [standalone sweep](jtag_sweep.py) places the Update-IR falling edge and the 32nd IDCODE rising edge at nine offsets relative to the core, including 1 ps on either side of a core rise. Reducing either minimum pulse by 2 ps from the simulated boundary caused a miss at one offset. Deliberate overclock cases run separately from the 93-test suite. The sweep checks for a miss in each of those cases and reloads after a miss.

| Clock variation tested | Minimum setup | Minimum hold |
| --- | ---: | ---: |
| 2.5 MHz, 396/400/404 ns periods, 48–52% high | 121.817 ns | 238.331 ns |
| 3.333 MHz, 297/300/303 ns periods, 2:1 high to low | 29.447 ns | 245.546 ns |

Each high and low pulse varies independently by up to ±3 ns using a fixed random seed. The 2.5 MHz test uses 48% and 52% at the two offset periods and 50% at nominal, each with four starting phases. The 3.333 MHz sweep uses nine starting phases. Additional fixed tests drive both pulses at their minimum together (187.080/187.080 ns and 96/195 ns, low/high).

Setup measures from the last TDO data or enable change to the next rising TCK edge. Hold measures from the preceding rising edge to that change. These are digital pin intervals in RTL simulation. A physical board adds pad, wiring and host timing requirements.

At 3.333 MHz with a 100 ns low pulse, the SRAM waveform shows this sequence at the smallest observed setup interval.

| Sweep time (ns) | Relative time (ns) | Signal activity |
| ---: | ---: | --- |
| 3,808,814.315 | 0 | TCK falls. The host presents TMS and TDI. |
| 3,808,880.972 | 66.657 | TDO changes, leaving 33.343 ns before sampling. |
| 3,808,914.315 | 100 | The host samples TDO on rising TCK. |

To inspect the waveform, run `COCOTB_TEST_FILTER='test_jtag_idcode_60mhz$' make -B` in `test/` from a POSIX shell. Open `tb.fst` and display `clk`, `uio_in[0]` (TCK), `uio_in[1]` (TMS), `uio_in[2]` (TDI), `uio_out[3]` (TDO) and `uio_oe[3]`. This test includes the 1 MHz reference, symmetric limit and 2.5 MHz variation runs. The standalone sweep below also covers asymmetric clocks.

To reproduce the boundary sweep from the repository root, run the following with the test filter cleared. The runner stores results in a separate `jtag_sweep` subdirectory for each memory implementation.

```sh
python test/jtag_sweep.py
python test/jtag_sweep.py --sram-model-dir PATH
```

In PowerShell, set `$env:WAVES = '1'` before the SRAM sweep to capture `test/sim_build/rtl-sram/jtag_sweep/tb.fst`. Afterwards, run `Remove-Item Env:WAVES` to disable waveform capture for later runs.

### Randomized JTAG scans

The host models the selected register as a 4-bit instruction register, 32-bit IDCODE register or 1-bit BYPASS register. It compares every shifted TDO bit with the model and checks that the target releases TDO outside the shift states. Each test uses a fixed seed to replay the same traffic on both memory variants.

| Test in `test.py` | Seed | Coverage |
| --- | --- | --- |
| `test_jtag_randomized_scans_60mhz` | `0x5CA1` | All 16 instruction values in shuffled order, each followed by three data scans in one upload. Only the last four shifted bits select the instruction. |
| `test_jtag_pause_resume_60mhz` | `0xA115E` | Pause before the first bit, between instruction bits and around the 32- and 64-bit boundaries. Vary TDI during pauses and alternate IDCODE and BYPASS without returning to Idle. |
| `test_jtag_interrupted_scans_60mhz` | `0xAB07` | Reset during Shift, Pause and Exit2 for all three scan paths. Check IDCODE recovery, early instruction updates and fresh capture after short data scans. |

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
| `layout` | `baseline` or `right-edge` | `baseline` |
| `diagnostic_run_id` | Reviewed right-edge diagnostic run ID from the URL, required only for right-edge full | Blank |
| `clock_mhz` | `60`, `48`, or `20` MHz | `60` |
| `flow` | `full` for GDS and follow-on checks, or `global-route` for routing congestion and estimated timing | `full` |
| `instruction_memory` | `sram` for the IHP macro, or `flops` for flip-flop memory | `sram` |
| `librelane_version` | `auto`, `3.1.0rc1`, or `3.1.0.dev4` | `auto` |

The auto toolchain selects LibreLane `3.1.0.dev4` for SRAM and `3.1.0rc1` for flip-flops. The clock input sets the hardening constraint and build metadata. The compatibility tests use a 20 MHz stimulus, and the targeted transfer tests set their own 60 MHz clock.

### H7 candidate runs

Push `codex/v1-hardware` once. Use the [gds workflow](https://github.com/anonno-02/tt-protocol-emulator/actions/workflows/gds.yaml) on that branch for each row. Keep the same commit, `clock_mhz=60`, `instruction_memory=sram` and `librelane_version=3.1.0.dev4`. The development branch push runs RTL and docs. Only a push to `main` automatically starts baseline GDS.

| Purpose | `layout` | `flow` | `diagnostic_run_id` |
| --- | --- | --- | --- |
| First run, measure the new placement | `right-edge` | `global-route` | Blank |
| Reference full suite | `baseline` | `full` | Blank |
| New placement full suite, after review | `right-edge` | `full` | Numeric ID of the diagnostic |

If the UI omits the new fields, the equivalent first dispatch with GitHub CLI is below. Use one launch method only.

```powershell
gh workflow run gds.yaml --ref codex/v1-hardware -f layout=right-edge -f flow=global-route -f clock_mhz=60 -f instruction_memory=sram -f librelane_version=3.1.0.dev4
```

**Stop after the diagnostic.** The run omits fixed ECO insertion. Review the job summary and `right-edge-buffer-audit/buffer-audit.json`. Use the digits after `/actions/runs/` in the URL for the run ID. Verify all 75 proposed sites, the three standard-cell driver identities, both new capacitance repairs, all 176 SRAM inputs, stripe coverage, zero placement violations and overflow, and typical setup and hold. Inspect fanout, capacitance and slew findings in the reports. Every failing slew target needs a proposed repair. A successful diagnostic only establishes that the placement can proceed to review. Fast and slow results at this stage can be inherited from an earlier step.

If the audit blocks, inspect the saved diagnostic reports before spending another run. To replay locally, extract the diagnostic archive and point the script at its directory containing `resolved.json`. Pass matching standard-cell and SRAM LEFs from the recorded PDK revision.

```sh
python tools/test_hardening.py
python .github/scripts/audit-buffers.py DIRECTORY --layout right-edge --cell-lef CELL.lef --macro-lef SRAM.lef
```

**Full suites.** Launch each full build separately. The right-edge build checks the successful manual diagnostic, repository, branch, commit, layout, run ID and site inventory before using its placements. The baseline retains the original 75 targets and coordinates. Both use a 2.5 ns setup repair margin after global routing. Check that each final netlist retains all 75 connections and that all four SRAMs have power. Review extracted three-corner timing, slew, capacitance, fanout, routing, DRC, antenna, LVS, IR drop, precheck and all 141 gate-level cases against the [freeze checklist](../docs/v1-plan.md#freeze-checklist). No automatic promotion or freeze occurs.

### Local memory and gate-level tests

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

**Vicarius V0.5** names this hardware snapshot. The current firmware and regression include later additions. The [V1.0 dual-trace study](../docs/v1-area-budget.md#reproduce-the-study) uses V0.5 measurements for planning. Its Python tests cover area arithmetic and event semantics separately from the RTL regression. Waveform capture, VCD export and 60 MHz operation with four SRAMs await implementation and verification.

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
