# Vicarius V1.0 implementation and competition plan

**Current step — H7 open.** Run one [right-edge diagnostic](../test/README.md#h7-candidate-runs) at 60 MHz. Review the actual DEFs, power stripes, timing, congestion and proposed placements for all 75 targets before requesting its full build. Keep the [75-buffer baseline](v1-area-budget.md#h7-75-buffer-candidate) available for an independent full run on the same commit. Neither layout has qualified for a V1.0 freeze.

[Hardware checkpoints](#hardware-checkpoints) · [Freeze checklist](#freeze-checklist) · [Protocol queue](#protocol-queue) · [Release calendar](#release-calendar) · [Submission checklist](#submission-checklist)

## Starting point

| Item | Evidence and scope |
| --- | --- |
| Proven fallback | [Vicarius V0.5](https://github.com/anonno-02/tt-protocol-emulator/commit/9b23dc76a766402b2fec9d4a6ecaaf70ae0acacf), local tag `v0.5`, [five frozen HDL hashes](../test/rtl-framed-buffered-freeze.sha256). The tag identifies the hardware. Later firmware and tests must be preserved separately. |
| V0.5 verification | [114/114 local RTL tests per memory variant](../test/README.md#current-verification-status), 3 assembler tests, 11 demonstrated families. The recorded GitHub gate-level run covers 87 tests. Physical bench work remains open. |
| V1.0 proposal | [Design study and physical budget](v1-area-budget.md). The Python event and area tests exercise the proposal. V1.0 has verified local dual-engine RTL compatibility and no completed physical qualification yet. |
| Competition | [Jane Street rules and FAQ](https://blog.janestreet.com/protocol-emulator-asic-competition/) and [Tiny Tapeout submission guidance](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/). Prioritize post-fabrication flexibility, distinctive demonstrations, verification and a clear write-up. The protocol counts and internal dates below are project goals. |

Keep V0.5 reproducible. Develop V1.0 separately, preserve uncommitted firmware work and retain the latest known-good software snapshot alongside the hardware tag. Never move the V0.5 tag to a new commit.

## Hardware target

- Use IHP CMOS5L, 8×4 tiles and a 60 MHz clock. Keep existing 20 MHz images on their original clock. Set the candidate's effective clock metadata, timing constraint, generators and testbench consistently. Confirm the values in the actual build log.
- Provide two independent engines with 256 instructions and 64 private writable bytes each. Use two 256 × 32 SRAMs for 24-bit instructions plus eight marker bits. Keep existing framing and unmarked words compatible. No shared instruction arbitration.
- Lock the eight bidirectional pins to 8+0, 6+2 or 4+4 before launch. Reset releases all pins. Keep the lower four outputs direct and prevent shared ownership or unassigned drives.
- Provide two programmable timing windows, registered feedback and independent event and waveform recorders. The full design uses four SRAMs. The [capture contract](v1-area-budget.md#dual-trace-architecture) defines trigger behavior, sample rates, timestamp alignment and host readout.
- The estimated dual-trace design uses 48.6% of available placement rows under stress and 60.4% under adverse assumptions. The 60% placement target is a planning threshold. Confirm actual area, local congestion and timing before committing to the fourth SRAM.

### Four bring-up protocols

Use existing generators. Only adapt the images needed to verify hardware features. Keep the remaining V0.5 tests as regression coverage.

| Program | What it proves before freeze |
| --- | --- |
| UART | Legacy loading, 115200 baud 8N1 TX and echo, framing errors, reset and repeatability at the original clock |
| I²C TMP117 | Open-drain release, ACK before the ninth clock, device ID, reset and data-ready behavior at 100 and 400 kHz |
| SPI | Modes 0–3, both bit orders, continuous chip select and 2.5 MHz buffered transfers at 60 MHz, including mismatched replies |
| DHT22 | Qualified host start, turnaround, checksum and controlled silence when the timing rule rejects a request |

**Signature experiment.** In 6+2 mode, A checks a three-byte SPI response. B emulates a DHT22 sensor. Accept a qualified poll 60,000–120,000 clocks after the SPI match. Test one clock inside and outside each endpoint, both exact endpoints, absent match and absent poll. Verify B's response or silence independently at the pins. Check the second timing rule against the preamble and export the correlated event CSV and waveform VCD. Repeat with recording disabled and feedback unchanged. The [experiment specification](v1-area-budget.md#first-experiment-at-60-mhz) defines the expected timeline.

## Hardware checkpoints

Work in order. Each row is one focused implementation checkpoint. Record the evidence before advancing. If a check fails, keep that row open and isolate the first failing condition.

| ID | Deliverable | Exit evidence | State |
| --- | --- | --- | --- |
| H1 | Preserve the baseline, finalize the versioned upload format and implement marked words on **one** engine. Update the assembler, loader, testbench, file lists and both memory variants. | Round-trip old and new frames. Reject incomplete or invalid uploads with pins released. Test first and last addresses, zero markers, all marker bits and reset mid-load. Emit once per committed operation, including self-jumps, completed waits and bursts. Compare legacy pin traces and measure single-engine area. | Complete |
| H2 | Add the second engine, private stores, atomic arm/start and static pin ownership. | Prove legacy 8+0 behavior, both split modes, independent stalls, no writes across banks, no output contention and simultaneous reset. Run SPI and DHT22 together at 60 MHz before enabling reactions. | Complete |
| H3 | Implement both timing rules, status inputs and the reactive demo. | Compare decisions to the [reference model](../tools/event_model.py). Cover coincident tags, overlap, rearm, timer limits and exact four-clock feedback. Measure the two-engine design without recorders. Review synthesis and global-route timing before adding trace logic. | Feasibility review complete, slew repair and all-corner closure tracked |
| H4 | Add the event recorder alone and host readback. | Verify merged tags, long-gap records, timestamps, full and lost flags, readback isolation and offline replay. Save a reproducible event-only candidate and its measured costs. | Complete, event-only candidate preserved |
| H5 | Verify the waveform recorder alone. Add the host VCD exporter. | Compare against an independent pin monitor. Exercise all trigger sources, dividers 1, 6, 60, 600 and 1,024, early triggers, retriggers, wrap, pre-trigger counts 0, 128 and 255, manual stop and reset. Measure controller area and SRAM routing. | Complete, waveform-only candidate preserved |
| H6 | Combine the recorders. Select the candidate after the physical feasibility review. | Check simultaneous writes, staggered stops, stale metadata, rollover and full-bank isolation. Compare pins across neither, event-only, waveform-only and dual capture. Save passing and failing examples of the signature experiment. Check four-macro power and 60 MHz global-route STA. | Feasibility review complete; slew, fanout and electrical closure tracked at H7 |
| H7 | Qualify and freeze one candidate. | Complete every applicable item in the freeze checklist. Record the exact sources, build configuration, evidence and fallback decision. | Open. Baseline preserved. Right-edge global route and site review next. |

### Failure and fallback policy

1. **Functional regression.** Reproduce with the smallest recorded input and seed. Compare the reference model, RTL and pin monitor. Fix the cause and add a regression. Never discard a failing legacy test to obtain a pass.
2. **Timing or congestion.** Inspect the failing path, fanout, macro placement and local row pressure. Keep monitors off pin and next-PC paths. Repair the measured issue, then repeat the cheapest relevant check. Preserve the externally observed cycle contract.
3. **SRAM power.** Verify the selected LibreLane version from the job log. Inspect Metal4 stripes, macro rails, input buffer sites and final connectivity for every SRAM. A passing V0.5 toolchain is a reference. Avoid bypassing IR-drop, editing power pins to silence a check or accepting an unexplained short. [Known tool issue](https://github.com/TinyTapeout/ttihp-cmos5l-sram-example/issues/1)
4. **Scope reduction.** Prefer dual trace at 60 MHz. If dual trace is blocked, qualify the event-only 60 MHz design independently. Label it accurately and omit waveform claims. If neither V1.0 candidate qualifies by the cutoff, select the already frozen V0.5 hardware and its compatible firmware. Do not silently lower the clock, change the ISA or label V0.5 as V1.0.
5. **Build discipline.** Use local tests and synthesis first. Reuse existing reports. A failing remote build needs a diagnosis and a relevant change or confirmed infrastructure recovery before a retry. Preserve the [main-branch GDS workflow](../.github/workflows/gds.yaml). A push to main already starts a full build.

## Freeze checklist

A candidate is frozen only after the evidence below refers to one configuration and source revision. The extra engineering checks are Vicarius release criteria.

- [x] **Compatibility.** Run the complete original 114-test inventory plus new tests on flip-flop and IHP SRAM models. Check exact test names and counts. Require zero failures, skips, missing tests or duplicates. Run assembler, host, model and area tests. Confirm legacy 20 MHz behavior and new 60 MHz behavior separately.
- [x] **Behavior.** Verify the four bring-up programs, concurrent operation, isolation, reset safety, malformed uploads, marker timing, feedback and every retained recorder. Include negative tests and independent pin-level waveform checks. Re-run existing USB and Ethernet cases without enlarging their advertised scope.
- [ ] **Physical design.** Complete the Tiny Tapeout flow and precheck for the selected SRAM configuration. At fast, typical and slow corners require nonnegative setup and hold slack, zero negative slack totals and zero maximum-slew violations. Inspect every SRAM port, clock tree, fanout and capacitance. Resolve violations or document reviewed exceptions where permitted. Check routing, antenna, KLayout DRC, LVS, power connectivity and IR drop. Preserve reports and tool versions.
- [ ] **Gate-level verification.** Run the complete applicable pin-level suite on the actual final netlist. Identify any RTL-only internal checks separately and provide observable equivalents for release behavior. Investigate every mismatch.
- [ ] **Reproducibility.** Record commit, top module, normalized SHA-256 hashes for all HDL and includes, effective hardening settings, SRAM models, tool and PDK versions, build links, seeds, test inventory, timing table, demo uploads and waveform evidence. Keep the V0.5 manifest intact. Create a separate V1.0 manifest and version tag only for a qualified V1.0 revision.
- [ ] **Release decision.** Identify the selected target, capabilities, exclusions and freeze date. Verify a clean checkout reproduces uploads and tests. Update the README, ISA, datasheet, bench instructions, verification guide and roadmap. Record the selected manifest before unlocking F1.

**After the freeze**, compare the selected hashes and build settings before and after each protocol. Restrict changes to programs, assemblers, host software, tests, examples and documentation. If a program cannot fit, optimize it or report the verified subset. A genuine hardware blocker requires an explicit decision to reopen a separate hardware revision and repeat qualification.

## Protocol queue

**Entry condition.** H7 has recorded a qualified V1.0 build or the V0.5 fallback decision. Keep all eleven existing families and verify the selected revision before crediting them. V0.5 demonstrates UART, I²C, SPI, PS/2, SWD, low-speed USB, digital 10 Mbit/s Ethernet, JTAG, Classic CAN, 1-Wire and DHT11/DHT22. A new device, speed, direction or operating mode within a family does not increase the count.

The queue retains the approved order. The budget column limits implementation checkpoints per family. Combine steps whenever practical. Targets assume all preceding demonstrations pass. Report the actual verified total separately.

| ID | Family | Budget | Minimum demonstration and independent check | State |
| --- | --- | ---: | --- | --- |
| F1 | I²S | 3 | Configurable stereo TX, then RX and simultaneous operation. Decode both channels, word-select offset, pause and sample timing. | First after freeze |
| F2 | WS2812B | 1 | Multi-pixel colors, bit order, high/low widths and latch interval | Queued |
| F3 | APA102 | 1 | Chained pixels, brightness, clocked data and correct framing | Queued |
| F4 | SENT | 3 | Calibration, status, data nibbles, tick variation and CRC, including a bad frame | Queued |
| F5 | LIN | 3 | Break, sync, protected identifier and checksum. Exercise invalid parity and checksum. | Queued |
| F6 | Modbus RTU | 3 | Addressed register response, silent interval and CRC-16. Reject wrong address and bad CRC. | Queued |
| F7 | DMX512 | 2 | Break, mark, start code and selected channels across repeated frames | Queued |
| F8 | DALI | 3 | Manchester forward frame, addressed response, turnaround and invalid symbols | Queued |
| F9 | PROFIBUS-style UART framing | 3 | Selected telegram layout, parity and error handling. Label framing-only coverage explicitly. | Queued |
| F10 | Wiegand | 2 | 26- and 34-bit pulse trains, parity, spacing and malformed frames | Queued |
| F11 | MIDI | 2 | Note messages, running status, status changes and serial timing | Queued |
| F12 | NEC infrared | 2 | Encode and decode the digital envelope, complements, repeats and malformed bursts | Queued |
| F13 | MDIO | 3 | Clause 22 reads and writes, addressing, turnaround and high-impedance intervals | Queued |
| F14 | Microwire | 2 | EEPROM-style commands, address and data order, readback and deselect mid-frame | Queued |

**Milestones.** F1–F4 target 15 families, F5–F10 target 21 and F11–F14 target 25. Show the shared UART, Manchester and pulse primitives behind related demonstrations. Keep framing-only and physical-interface limitations visible.

### Beyond 25

If all fourteen targets are covered and the release calendar permits, try these additional uploads in order. Spend at most two checkpoints per item. Do not delay release work. Treat related encodings as variants when they add no distinct behavior.

| Priority | Stretch demonstration | Evidence to collect |
| ---: | --- | --- |
| 1 | DShot | Throttle and telemetry field, checksum, pulse timing and corrupted frames |
| 2 | HD44780-compatible interface | Four-bit initialization, command/data handling and enable timing |
| 3 | RC-5 infrared | Manchester coding, toggle handling and repeats, grouped with infrared in conservative counts |
| 4 | SD native command channel | Selected command and response frames, CRC7 and turnaround, with no storage claim |
| 5 | BiSS-C | Clocked sensor position, status and CRC over a bounded frame |
| 6 | A protocol chosen only after freeze | Publish its selection date, why it stresses the ISA, first working upload and unchanged hashes |

After these, choose further examples by new signaling behavior, available independent decoders and remaining time. Favor one convincingly verified unfamiliar protocol over several lightly changed examples.

### Definition of done for each upload

1. **Fit and implement.** Read the relevant specification, define the exact role, rate, pin allocation and external interface. Budget cycles per symbol, instruction count and peak writable bytes. Implement the generator and a first positive pin-level test in the same checkpoint.
2. **Challenge it.** Use an independent decoder or peripheral model. Cover timing boundaries, repeated transfers, distinct payloads, reset and malformed traffic where applicable. Include adversarial or randomized cases and save the seeds. One-checkpoint families still need these checks.
3. **Close the family.** Run the complete local RTL suite on both memory variants and the assembler tests. Check the frozen hashes and exact test inventory. Save useful FST or CSV evidence, an annotated waveform and repeatable generation commands. Check the downloaded traces against external pin observations when applicable.
4. **Publish evidence.** Update the [README](../README.md), [protocol roadmap](rtl-roadmap.md#protocol-development-roadmap), [bench guide](bench.md), [datasheet](info.md) and [verification guide](../test/README.md). Record the measured speed, resources, role, limits and evidence on the selected revision. Update the queue status and actual count.
5. **Handle limits.** If the budget expires, record the smallest failing case and measured constraint. Mark a verified subset as partial, or mark the item blocked and move on. Never inflate the count with untested behavior or silently skip a failed test.

## Release calendar

These are internal targets based on the December 22, 2026 planning checkpoint. Reassess against remaining time after each gate. Finish early and advance when evidence permits.

| Target window | Priority | Decision |
| --- | --- | --- |
| Dec 22–25 | H1–H2 | Check compatibility and simultaneous operation before adding monitors. |
| Dec 26–29 | H3–H5 | Test timing rules and both single-recorder builds. Keep a usable event-only candidate. |
| Dec 30–Jan 3 | H6–H7 | Select a qualified configuration by Jan 3. If V1.0 misses this cutoff, continue on frozen V0.5. |
| Jan 4–6 | F1–F4 | Sensors and peripherals. Prepare a phase verification package. |
| Jan 7–10 | F5–F10 | Industrial and automotive. Reassess actual test throughput. |
| Jan 11–13 | F11–F14 and stretch work if ahead | Stop adding features by the end of Jan 13, even if the target count is short. |
| Jan 14–15 | Release verification | Run final regressions and inspect the build artifacts, gate-level results, precheck and documentation. |
| Jan 16–17 | Submission buffer | Review the public repository and submission form. Target completion by Jan 17. |

The fourteen planned families have a combined ceiling of 33 implementation checkpoints. The previous two-variant regression took 18 min 28 s. Fourteen runs at that speed would take about 4 h 19 min before new tests, debugging, gate-level checks and physical builds. Re-measure after H7. Reduce stretch work first if progress slips. Keep the final verification window.

**Official deadline** is January 18, 2027 at 11:59 PM AoE, equivalent to January 19 at 11:59 UTC. Recheck [Jane Street's announcement](https://blog.janestreet.com/protocol-emulator-asic-competition/) and [Tiny Tapeout's competition page](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/) for form and flow updates before submission.

## Submission checklist

- [ ] Confirm one public, open-source entry on the selected freeze. Check the current Tiny Tapeout action, 8×4 metadata, 60 MHz effective SRAM build, actual top module and pin assignments.
- [ ] Link the passing GDS and precheck for the submitted revision. Review final gate-level, RTL, assembler, docs and viewer outcomes. Preserve artifact identifiers and timing summaries in the repository.
- [ ] Verify clean-checkout assembly, loader examples and simulation commands. Include a route from a blank program to an unfamiliar protocol, architecture and ISA documentation, a resource table and explicit limitations.
- [ ] Show a compact end-to-end demo with passing and failing traces. For V0.5, use its verified single-engine examples and external simulation waveforms. Publish only features present in the selected build.
- [ ] Explain the verification methodology, independent checks, important failures and repairs, AI assistance, physical interface requirements and any unverified bench claims.
- [ ] Confirm the submission URL and form, record the submitted commit and confirmation. A successful build or repository upload alone does not complete the entry.

## Progress record

Update the active row, evidence and next step after each checkpoint. Keep only verified claims in the public overview. Use this format when recording a result.

| Step | Revision and configuration | Evidence | Decision and next action |
| --- | --- | --- | --- |
| Study | V0.5 hardware `9b23dc76`, V1.0 proposed | [Area and event study](v1-area-budget.md#reproduce-the-study), 11 Python checks | H1 next. No V1.0 RTL or physical claim. |
| H1 | `codex/v1-hardware`, one engine, V0.5 software snapshot `fd4cf42` | [118/118 cocotb RTL tests per variant](../test/README.md#v10-h1-verification), 5/5 assembler and host-parser tests, 11/11 study checks. Local synthesis 97,914 µm² mapped cells. | Passed. H2 next. Physical qualification deferred to the planned physical gates. |
| H2 | `codex/v1-hardware`, two engines | [122/122 cocotb RTL tests per variant](../test/README.md#v10-h2-verification), 5/5 assembler and host-parser checks, 11/11 study checks. Mapped cells 190,327 µm² and two SRAMs. Concurrent SPI/DHT22 captured. | Passed. H3 next, including 60 MHz physical feasibility. |
| H3 | `bf931fb`, two engines and two timing rules | [126/126 cocotb RTL tests per variant](../test/README.md#v10-h3-verification), 5/5 assembler/host-parser checks, 11/11 study checks, standalone natural counter limit. Mapped cells 214,419 µm² and two SRAMs. Reactive SPI/DHT22 trace captured. | RTL passed. [Global-route diagnostic](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51100265115) completed at 60 MHz, typical setup/hold +5.341/+0.281 ns, zero overflow, four SRAM address slew violations. H4 ready with physical follow-ups recorded. |
| H4 | `v1.0-h4-event-only`, event-only candidate | [131/131 tests per memory variant](../test/README.md#v10-h4-verification), 6/6 assembler and host checks, 14/14 architecture/decoder checks, range test on both models; three SRAMs and 228,716 µm² mapped cells. | Complete. H5 next; H4 three-macro physical qualification remains open. |
| H5 | `v1.0-h5-waveform-only`, independent waveform-only candidate | [136/136 total tests per memory](../test/README.md#v10-h5-verification), 131 waveform-only and five event-only. 8/8 assembler and host, 16/16 model/decoder checks, standalone range passes, three SRAMs and 245,891 µm² mapped cells. | Complete. H6 ready; four-macro physical feasibility and final timing closure remain open. |
| H6 | `5b1668a`, combined dual trace | [141/141 tests per memory variant](../test/README.md#v10-h6-verification), 9/9 assembler and host, 16/16 model/decoder checks, standalone range tests on both memories; four SRAMs and 256,139 µm² mapped cells. | [Single 60 MHz diagnostic](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51262373569) succeeded. Typical setup/hold +5.105/+0.261 ns; 38.53% rows; zero overflow. H7 ready with 17 slew violations, fanout and electrical grid checks open. |
| H7 attempt | `3546a16`, four SRAMs, 60 MHz | [Full-run failure and repair](v1-area-budget.md#h7-signoff-attempt-at-60-mhz); all 55 ECO buffers inserted. Hold repair stopped at RSZ-3009, so final STA, GDS, precheck and gate-level regression did not execute. | Open; corrected resizer constraint locally. Separate authorization required for another physical run. |
| H7 corrected attempt | `8983d14`, four SRAMs, 60 MHz | [Extracted signoff results](v1-area-budget.md#h7-corrected-full-run-results-at-60-mhz), all 55 ECO buffers preserved, power/grid/IR and LVS pass, routing DRC zero. Slow setup −1.897 ns, slew and capacitance findings. | Open; measured next repair configuration prepared locally; precheck and full gate-level jobs skipped; local KLayout DRC/pin checks and 3/3 routed-netlist smoke cases passed. |
| H7 73-buffer attempt | `140aca9`, four SRAMs, 60 MHz | [GDS, ten prechecks and 141 gate-level cases passed](v1-area-budget.md#h7-73-buffer-signoff-run-at-60-mhz). All-corner setup/hold pass, zero slew. | Open; two capacitance violations per corner and fanout findings. No freeze. |
| H7 75-buffer candidate | Four SRAMs at 60 MHz with two audited output-load repairs | [Local configuration checks](v1-area-budget.md#h7-75-buffer-candidate) confirm all 75 unique targets and unchanged RTL. | Ready for an independent full run. |
| H7 right-edge candidate | Two trace memories moved 87.36 µm east on the same RTL | [Local geometry and audit replay](v1-area-budget.md#h7-right-edge-layout). Both layouts use one branch and a separate workflow run per selection. | Awaiting one right-edge diagnostic and manual review. |
