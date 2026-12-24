# Vicarius V1.0 design study

[Implementation and freeze plan](v1-plan.md) · [Project overview](../README.md) · [V0.5 timing and freeze](../test/README.md#framed-buffered-rtl-freeze-at-60-mhz) · [Area calculator](../tools/area_budget.py) · [Event model](../tools/event_model.py)

**V1.0 target** — Two independent protocol engines, two programmable timing checks and two complementary recorders. Budget four 256 × 32 SRAM macros on 8×4 tiles and one 60 MHz core clock (16.667 ns nominal period). The event log explains the sequence of transactions. The waveform shows how the digital pins behaved around the selected trigger.

For example, a controller reads a status byte over SPI. A millisecond later, it polls an emulated sensor. Vicarius could check the time between those transactions, deliberately leave the sensor silent on an early poll and record the events that explain the failure. An engineer could change the permitted delay and repeat the test without rewriting the protocol implementations.

**Evidence boundary.** [Vicarius V0.5](https://github.com/anonno-02/tt-protocol-emulator/commit/9b23dc76a766402b2fec9d4a6ecaaf70ae0acacf) has passed the full physical flow. V1.0 H3 has preliminary global-route results. H4 implements event recording and host readback. H5 implements triggered waveform capture and VCD export in an independent three-SRAM build. H6 combines both recorders in a four-SRAM implementation. Physical qualification remains pending.

## Why change the design?

[Chameleon](https://github.com/hashinisraq/chameleon-asic/blob/main/docs/spec.md) already describes three engines, inter-engine flags, debug access and a logic analyser program. The [competition FAQ](https://blog.janestreet.com/protocol-emulator-asic-competition/#design) values concurrency and programmability. Our proposed demonstration focuses on programmable relationships between transactions. It makes no claim of being the first design to use event monitoring.

| Choice | Benefit | Constraint |
| --- | --- | --- |
| Original three-engine proposal | Three independent bus programs | Less room for physical repair and timing checks |
| **Two engines with dual trace** | Measure a deadline, react to it and correlate that decision with pin behavior | Two simultaneous programs and four SRAMs to place and power |
| Three engines with timing checks | Extra concurrent endpoint | Higher routing risk and a third source requires a different event record format |

Both engines retain a private 256 × 24-bit program, 64 writable bytes, timers and a buffered datapath. Together they hold 512 instructions and 128 data bytes. Neither program can borrow the other bank. Sharing a single-port instruction memory would introduce fetch contention. Keeping memories local also avoids a shared arbitration path to the pins.

## Dual-trace architecture

| SRAM | Contents | Write policy |
| --- | --- | --- |
| 0 and 1 | One 24-bit instruction and eight marker bits per word, one bank per engine | Load before launch, then fetch independently |
| 2 | 256 event records, each `[31:16] delta · [15:8] tags B · [7:0] tags A` | Append on events and long gaps, stop when full |
| 3 | 256 digital samples, each `[31:24] status · [23:16] output enables · [15:8] outputs · [7:0] inputs` | Circular before the trigger, bounded afterward |

Each single-port bank holds 1 KiB. Total macro capacity is 4 KiB, including 2 KiB for tracing. The two working buffers remain in standard cells. The trace memories can write on the same clock without arbitration. Build switches independently remove either recorder and its SRAM. At runtime a disabled recorder issues no writes. Timing checks and engine progress must be independent of capture, overflow and host readout.

```mermaid
flowchart LR
    A["Engine A + SRAM 0"] -->|markers| M["Two timing rules"]
    B["Engine B + SRAM 1"] -->|markers| M
    M -->|registered verdict| A
    M -->|registered verdict| B
    M -->|aligned tags| E["SRAM 2 · event log"]
    A --> P["Static pin ownership"]
    B --> P
    P -->|registered observations| W["SRAM 3 · waveform ring"]
    M -->|trigger| W
    E --> H["Host readout after capture"]
    W --> H
```

### Waveform capture and synchronization

- **Observe digital signals.** Record synchronized `uio_in`, selected `uio_out` and `uio_oe` in physical pin order, before any virtual input substitutions. Record both two-bit verdicts in status bits 3–0, the trigger-sample flag in bit 4 and reserve bits 7–5 as zero. Use registered copies with matched pipeline delays. A released output has OE = 0 regardless of its output latch. Input synchronization, external pull-ups and pad delays can affect readback. Validate external timing independently.
- **Use a shared timeline.** Start a core-cycle count at launch. Record the event epoch, trigger cause, trigger cycle, first retained sample cycle, sample divider, oldest address, valid counts, end cycles and loss flags in metadata outside the SRAMs. Use 32-bit cycle timestamps and stop capture with a sticky range flag before rollover (about 71.6 s). Event timestamps refer to instruction completion. A timeout can trigger even if no instruction emits a tag. Distinguish the deciding edge from the later registered verdict and trigger edge.
- **Choose the trigger before launch.** Arm on a selected event mask, a selected rule outcome, a synchronized pin edge or a manual request. Latch the first trigger on a core edge, even between samples. Preserve all simultaneous cause bits and ignore retriggers until rearmed. Trigger logic runs at the core rate. Route it only to capture controls.
- **Set the sampling rate.** Use a clock enable every `D` core clocks, with integer `D` from 1 to 1,024, stored as a ten-bit `D − 1`, and a fixed phase from launch. The trigger sample is the first scheduled sample at or after the trigger, at most `D − 1` clocks later. Keep the exact trigger cycle even when decimating. Short pulses can disappear between samples.
- **Allocate the ring.** Choose `P` from 0 to 255. Retain up to `P` prior samples, one trigger sample and `255 − P` subsequent samples. The default is 128 + 1 + 127. Early triggers return a shorter valid history. Manual stop before a trigger returns the most recent valid samples and marks the capture untriggered. Allow in-flight writes to drain before readout. Reset invalidates the capture without requiring an SRAM clear.

| Divider | Sample rate | Period | Coverage of 256 sample intervals |
| ---: | ---: | ---: | ---: |
| 1 | 60 MHz | 16.67 ns | 4.267 µs |
| 2 | 30 MHz | 33.33 ns | 8.533 µs |
| 6 | 10 MHz | 100 ns | 25.6 µs |
| 60 | 1 MHz | 1 µs | 256 µs |
| 120 | 500 kHz | 2 µs | 512 µs |
| 600 | 100 kHz | 10 µs | 2.56 ms |

Coverage is `256 × D / 60 MHz`. The first and last sample timestamps differ by 255 intervals.

### Host readout and VCD export

Freeze both recorders before host access, with independent full and truncated flags. The event log can continue after the waveform freezes until stopped or full. Use the existing nibble request and acknowledgement wires for versioned read commands. Return nibbles on spare `uo_out[4:1]`, leaving `uo_out[0]` for acknowledgement. No protocol pin is needed. The host should read the header first, unwrap the ring from its oldest valid address and merge both streams by source cycle. Export the event list as CSV and digital samples as VCD with a trigger marker. Convert each absolute cycle to picoseconds with rounding to avoid accumulated drift. Mark missing history explicitly. Offline rule replay is valid only over complete event intervals.

## A programmable experiment

1. **Mark existing instructions.** The [V0.5 SRAM interface](../src/engine.v) writes zero to bits 31–24 and executes bits 23–0. In V1.0, the assembler would attach eight independent marker bits to each word. Markers consume no additional instruction slots. A tagged word needs two more loader nibbles in the proposed format. Retain zero tags and the old six-nibble word format for existing uploads.
2. **Observe each execution once.** Emit the tag when a valid instruction commits. For a timed output this means the edge that starts the hold. For a wait, shift or burst it means completion. A stalled fetch emits nothing. A jump to itself can commit every cycle. Ignore reset, preload, HALT and invalid instructions. Define error markers through explicit firmware paths. Qualify the SRAM tag separately from decoding the pin action.
3. **Check two timing windows in parallel.** At each clock combine the two tag bytes as `{B[7:0], A[7:0]}`, with B in bits 15–8. Each rule has 16-bit start and stop masks and 24-bit minimum and maximum delays. Any selected bit matches. A rule can observe a single bus or span both. A 24-bit span reaches about 279.62 ms at 60 MHz.
4. **Return the verdict.** In split mode, each engine selects one rule before launch. Two read-only local input bits 7–6 report `00` waiting or idle, `01` pass, `10` early or `11` timeout. Firmware can use existing pin-branch instructions to select a response. Outputs to those logical bits are masked. No rule can seize a pin, interrupt a burst or write another engine's memory.
5. **Correlate both traces.** SRAM 2 stores one record per marked cycle, merging simultaneous markers. Emit an empty record after 65,535 quiet clocks. An event exactly at that limit takes the slot. Re-evaluate recorded events with new windows offline and inspect the corresponding digital samples in SRAM 3. This reconstructs decisions for the observed sequence. It cannot predict a changed controller's subsequent pin traffic.

### Precise boundary behavior

A stop at either endpoint passes. An earlier stop returns early. With no stop by the maximum, timeout occurs at maximum plus one, including for the largest programmable limit. The counter must detect expiry before wrapping. A same-cycle start and stop measure zero clocks. Each rule accepts one outstanding start. A second start while busy sets a sticky overlap indicator and preserves the original start. Expiry takes priority over new events on that edge. A fresh start after completion clears the previous verdict. Reset clears rules, results, trace validity and output enables.

The proposed feedback budget is four clocks (66.7 ns) after the deciding edge. Register the local events, align both lanes, match masks, update the counters and mirror the result locally. A branch must sample after the mirror updates. Check alignment across both lanes and keep this latency fixed. Timing decisions use the original commit cycles. The model calculates verdicts and visibility times. Pipeline stages, pin actions, resets and the loader require RTL tests.

### First experiment at 60 MHz

Use the existing [SPI burst controller](../test/spi_program.py) and [DHT22 responder](../test/dht_program.py). A matched peripheral reply starts the check. A separate host requests the DHT22 reading. The time window is a user-defined test policy.

| Lane | Existing word index | Proposed mask | Event |
| --- | ---: | ---: | --- |
| A, SPI | 19 | `0x0001` | Reply matched after a three-byte exchange at 2.5 MHz |
| B, DHT22 | 74 | `0x0100` | Qualified request starts turnaround |
| B, DHT22 | 78 | `0x0200` | Sensor starts the low preamble |

The [model tests](../tools/test_event_model.py) build the existing images and check these anchors. Their low 24 bits and lengths remain unchanged at 23 and 161 words. These indices refer to the original images. A future assembler should resolve markers from labels after adding the response policy.

- Rule 1 checks 60,000–120,000 clocks (1–2 ms) between SPI success and DHT request qualification. In the proposed active demo, B checks the verdict at the end of its roughly 30 µs turnaround and responds only on a pass. A missing SPI match must leave B silent. Limit the first experiment to one qualified request per launch to avoid using a stale verdict.
- Rule 2 checks 1,740–1,860 clocks (29–31 µs) between request qualification and preamble. An intentionally suppressed reply should produce a timeout. Independently check the actual DHT pin edges, payload and checksum. A marker confirms instruction execution. A pin monitor checks what the external receiver saw.
- Sweep the first deadline by one clock in the model. At 59,999 clocks the result is early. At 60,000 and 120,000 it passes. At 120,001 or with no request it times out. In RTL, vary the phase of external edges and separate synchronizer latency from the measured instruction intervals.

**Dual-trace demonstration.** Trigger on the DHT qualification marker with `D = 60` and 64 pre-trigger samples. The 191 following samples cover the expected 30 µs turnaround and both 80 µs preamble phases. In a passing case, the event log should show the preamble marker and the waveform should show pin 6 pulling low then releasing. In an early case, expect no marker, OE low throughout the response window and a rule 2 timeout. The event log ties this short capture back to the earlier SPI exchange. Use a separate full-rate trigger to inspect SPI edges. One 256-sample window cannot cover both entire transactions at 60 MHz.

### Pin and upload contract

| Locked mode | Engine A | Engine B |
| --- | --- | --- |
| Compatibility | All eight physical pins, existing ISA | Held reset |
| 6 + 2 | `uio[5:0]` | Local 0–1 on `uio[7:6]` |
| 4 + 4 | `uio[3:0]` | Local 0–1 on `uio[7:6]` and 2–3 on `uio[5:4]` |

Keep the lower four outputs direct. The two upper pairs each need at most a two-way selection for output data and enable. Keep B's mapping fixed across split modes. Mask unassigned inputs and outputs. Reject incompatible pin declarations in the assembler. The 6 + 2 layout leaves A's optional SPI match pin 4 available. Use this layout for the first experiment.

H2 implements [version 3 dual-image loading](isa.md#v10-dual-images-h2), with a locked mode and two independently loaded 32-bit images. The A delimiter arms A and transfers the shared loader to B. The final delimiter starts both on one clock. H3 adds timing rule masks, thresholds and feedback selection in version 4. Future versions will carry recorder enables, triggers, divider and pre-trigger count. Legacy and version 1/2 images retain compatibility mode.

## Measured baseline

The [V0.5 post-route reports](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50093231071/artifacts/17137105468) contain the detailed-route DEF, post-route STA state and corner reports. The [workflow](../.github/workflows/gds.yaml) selects 60 MHz and SRAM for a main-branch build. The [preparation script](../.github/scripts/prepare-hardening.py) applies those settings to the build checkout.

| Measurement | Result |
| --- | ---: |
| 8×4 design boundary | 1,724.16 × 710.64 µm |
| Core inside margins | 1,718.40 × 703.08 µm |
| Reported core area | 1,208,170 µm² |
| 9,167 standard cells including clock and repair cells | 141,474 µm² |
| One 256 × 32 SRAM, 416.64 × 118.78 µm | 49,488.5 µm² |
| Combined area excluding fill | 190,962.5 µm² |
| Core utilization excluding fill | 15.81% |
| Row area lost to the edge SRAM and surrounding clearance | 56,519 µm² |

The row loss comes from subtracting the DEF row sites from the unrounded core area. The 84,381 fill cells are excluded. The SRAM uses 24 of each word's 32 bits. Timing repair alone accounts for 1,538 cells and 20,951 µm². Multiplying the visible empty fraction by the number of engines would miss the effect of macro placement, wiring and additional buffers.

### Cross-check with local synthesis

An independent hierarchical Yosys 0.63 mapping of the frozen sources used the CMOS5L slow library at 1.08 V and 125 °C. The table sums Liberty area per module, excluding child instances and the SRAM black box. Both synthesis and the routed baseline count 966 sequential cells.

| Module | Standard-cell area before placement |
| --- | ---: |
| Loader | 6,521 µm² |
| Engine, local state and data memory | 76,223 µm² |
| Buffered transfers | 13,487 µm² |
| Total from unrounded values | 96,231 µm² |

The routed standard-cell area is about 1.47 times the local mapped area. The two flows differ in mapping, flattening and physical repair. The model charges the full **141,474 µm²** per copy, including a complete loader. Removing two loaders would save only about 13,041 µm² before placement and would require new control logic.

## Area and optimization choices

### H1 measured logic increment

Using the same hierarchical Yosys mapping and slow Liberty library as V0.5, the single-engine H1 implementation maps to 97,914.17 µm² of standard cells versus 96,230.82 µm² for V0.5. The estimated increment is 1,683.35 µm² (1.75%) before placement. Sequential cells increase from 966 to 983. The physical instruction SRAM remains the same 256 × 32 macro. The increase includes the versioned loader, eight registered marker bits and the temporary pin observation mux. H2 should incorporate this measured increment when replacing the shared-control area allowances. Routed timing and cell area are still pending.

### H2 mapped dual-engine area

The H2 hierarchy has one shared loader, two engine instances and two burst units. Recursively counting every mapped instance gives 190,327.31 µm² of standard-cell area and 1,896 sequential cells. The two instruction macros occupy 98,977 µm² in total. The mapped cells are about 5,501 µm² smaller than two independently mapped H1 top modules. Applying the historical V0.5 mapping-to-route ratio of 1.47 gives a provisional routed cell estimate of 279,781 µm². The original dual-trace budget remains conservative for the unimplemented monitor and recorder logic.

The H2 hardening preparation declares both SRAMs, with origins at (3.36, 3.78) and (677.76, 3.78) µm. Both use FS orientation and their horizontal separation is 15 Metal4 stripe pitches. The script specifies candidate translated ECO buffer sites and requests slew reports for 88 SRAM input pins. H3 must examine placement, stripe integrity, congestion and actual input drive before accepting these sites. No physical timing measurement is available for H2.

### H3 mapped timing monitor

The same hierarchical Yosys mapping gives 214,419.18 µm² of standard cells, 2,144 sequential cells and two SRAM macros. The H3 increment over H2 is 24,091.87 µm², about 12.7%. Each rule maps to 4,709.31 µm². The control and configuration growth is included in the shared loader measurement. Applying the historical factor of 1.47 gives a provisional routed standard-cell estimate of 315,196 µm². Keep the original dual-trace placement budget until actual physical results can replace these estimates.

#### H3 physical feasibility at 60 MHz

The [global-route diagnostic](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51100265115) completed on commit `bf931fb` using LibreLane 3.1.0.dev4 and PDK `89d42ee6d2fd9b50b86a1aada6fee6673c3e6008`. The effective clock period was 16.666667 ns. It deliberately deferred the fixed-site ECO buffers.

| Physical quantity | Measured |
| --- | ---: |
| Core area | 1,208,170 µm² |
| Available legal row area from DEF | 1,093,865 µm² |
| Standard-cell area after global route | 307,093 µm² |
| Two instruction SRAMs | 98,977 µm² |
| Standard-cell row occupancy | 28.1% |
| Combined standard-cell and macro core utilization | 33.6% |
| Final routing resource demand | 18.18% |
| Final global routing overflow | 0 |
| Setup slack, typical corner | +5.341 ns |
| Hold slack, typical corner | +0.281 ns |
| Setup and hold TNS, typical corner | 0 ns |

The final MidPNR STA evaluated the typical corner. The fast and slow metrics in its cumulative state came from the pre-placement STA stage. Those earlier hold slacks were −0.428 ns and −0.656 ns respectively. Complete all-corner post-route STA remains part of H7.

The four observed maximum-slew violations are on lane A's SRAM address inputs. The V0.5 data and write-enable target pins pass the nominal diagnostic. All 88 SRAM input slews were recorded. The largest lane B input slew is 0.471833 ns.

| SRAM pin | Measured slew (ns) | Limit (ns) | Candidate buffer site (µm) |
| --- | ---: | ---: | --- |
| A_ADDR[3] | 0.501550 | 0.476000 | (208.80, 139.86) |
| A_ADDR[5] | 0.492880 | 0.476000 | (215.04, 139.86) |
| A_ADDR[6] | 0.542552 | 0.476000 | (190.08, 139.86) |
| A_ADDR[7] | 0.492508 | 0.476000 | (191.04, 143.64) |

The [full hardening configuration](../.github/scripts/prepare-hardening.py) now includes these four provisional lane A buffer sites. All 14 proposed sites fit legal, unoccupied rows without mutual overlap in the measured global-route and post-global-route resizer DEFs, using the matching PDK cell dimensions. The four additional buffers have yet to be physically tested. Recheck each site after adding the recorders.

Both SRAMs retained their planned FS orientation and coordinates. The stripe extension assigned 19 VPWR and 19 VGND stripes to each macro. A geometric check against the matching macro LEF confirmed that the crossing stripes fit the correct supply columns, reach all three supply pin types, span the core height and have at least 2.34 µm separation between opposite net stripes. The flow reports 1,028,737 pre-extension power-grid violations from its original PDN check. Post-extension geometry supports the proposed placement. Electrical connectivity, IR drop, final routing and LVS still require the full flow. Typical STA also recorded 151 fanout violations and zero capacitance violations.

The measured margin and zero global-routing overflow support moving to the event-only recorder feasibility checkpoint. The four SRAM slew repairs and all-corner signoff remain tracked. The local diagnostic archive and logs are in `test/sim_build/v1-h3-regression/`. No full GDS or precheck was part of this diagnostic.

### H4 mapped event-only candidate

H4 adds a 256 × 32 event SRAM, a 32-bit launch-relative cycle counter, capture controller and command/readout logic to the two-engine, two-rule design. Version 5 supports single and split modes. The recorder merges source markers into one record per cycle and stops appending when full. The counter saturates at its 32-bit limit. The [host utility](../tools/event_capture.py) exports source-cycle CSV and replays observed events.

| Hierarchical mapping, slow CMOS5L library | H3 | H4 event-only | Increment |
| --- | ---: | ---: | ---: |
| Standard-cell area (µm²) | 214,419.18 | 228,716.16 | 14,296.98 |
| Sequential cells | 2,144 | 2,294 | 150 |
| SRAM macro count | 2 | 3 | 1 |
| Macro footprint (µm²) | 98,977 | 148,465.5 | 49,488.5 |

The event recorder itself maps to 10,313.84 µm² and 113 sequential cells. The overall increase in mapped standard-cell area is 6.67%, including the shared timestamp and loader changes. Using H3's measured global-route cell area of 307,093 µm² and the historical 1.47 multiplier for the increment gives an estimated 328,110 µm² of routed standard cells. Subtracting a conservative 66,000 µm² third-SRAM reservation from the measured H3 legal row area yields approximately 31.9% row occupancy. These are estimates until the three-macro design is placed and routed.

The provisional third SRAM origin is (1217.28, 3.78) µm with FS orientation, 27 Metal4 stripe pitches from lane A. This coordinate fits the 8×4 die and preserves the horizontal row-site grid. The prepared SRAM flow describes all three macro instances and power connections, with 132 input slew targets. The independent build switch `VICARIUS_NO_EVENT_RECORDER` removes the recorder for a waveform-only hardware study. The 14 H3 ECO buffer sites must be rechecked against the new placement. No H4 physical flow was launched.

Synthesis artifacts are local in `test/sim_build/v1-h4-synth/`. The measurement uses the same hierarchical Yosys mapping and slow CMOS5L standard-cell Liberty file as H3. With `LIB` set to that Liberty path, reproduce the mapped hierarchy in a POSIX shell from the repository root.

```sh
yosys -p "read_verilog -D VICARIUS_INSTRUCTION_SRAM src/project.v src/loader.v src/engine.v src/imem_sram.vh src/burst.v src/timing_rule.v src/event_recorder.v; synth -top tt_um_top_ggly_frvr -noabc; check -assert; dfflibmap -liberty $LIB; abc -liberty $LIB; clean; stat -liberty $LIB"
```

H3 provides the preliminary physical baseline, and the final V1.0 target still requires H7 signoff.

### H5 mapped waveform-only candidate

The H5 independent build selects `VICARIUS_WAVEFORM_ONLY`. It replaces the event recorder with one 256 × 32 waveform SRAM and the associated trigger, divider, history, metadata and readout logic. The H4 event-only tag remains available independently.

| Hierarchical mapping, slow CMOS5L library | H3 | H4 event-only | H5 waveform-only |
| --- | ---: | ---: | ---: |
| Standard-cell area (µm²) | 214,419.18 | 228,716.16 | 245,891.19 |
| Sequential cells | 2,144 | 2,294 | 2,474 |
| SRAM macros | 2 | 3 | 3 |
| Macro footprint (µm²) | 98,977 | 148,465.5 | 148,465.5 |

The waveform recorder module maps to 21,821.30 µm² and 215 sequential cells. The full waveform-only increment over H3 is 31,472.02 µm² (14.68%) and 330 sequential cells, including loader configuration, the physical input synchronizer and shared epoch. Using the H3 global-route baseline and 1.47 growth factor for the increment estimates 353,357 µm² of routed cells and 34.4% row occupancy after reserving the third macro. An additive estimate for both controllers before sharing readout is approximately 260,188 µm² mapped cells and 197,954 µm² of SRAM footprint. Applying the same routing allowance gives about 38.9% row occupancy with four macros. Measure the combined design in H6 before relying on that estimate.

The prepared hardware build uses `python .github/scripts/prepare-hardening.py --clock 60 --memory sram --waveform-only` in a disposable checkout. The waveform SRAM occupies the third provisional origin (1217.28, 3.78) µm FS. Configuration checks confirm three macro instances, three power connections and 132 distinct SRAM input slew targets. Physical placement, routing, input slew and all-corner setup/hold still require a build. No H5 remote build was launched.

The same synthesis procedure as H4 uses the additional `-D VICARIUS_WAVEFORM_ONLY` define and `src/waveform_recorder.v` source. Local mapped hierarchy and area summary are in `test/sim_build/v1-h5-synth/`.

### H6 mapped dual-recorder candidate

The H6 default build contains two private instruction stores and both independent recorders. Version 7 shares a launch epoch and uses commands 8 and 9 to select the readback bank. The H4 and H5 captures retain their previous record and sample formats.

| Hierarchical mapping, slow CMOS5L library | H3 | H4 | H5 | H6 |
| --- | ---: | ---: | ---: | ---: |
| Standard-cell area (µm²) | 214,419.18 | 228,716.16 | 245,891.19 | 256,138.73 |
| Sequential cells | 2,144 | 2,294 | 2,474 | 2,591 |
| SRAM macros | 2 | 3 | 3 | 4 |
| Macro footprint (µm²) | 98,977 | 148,465.5 | 148,465.5 | 197,954 |

The H6 increment is 41,719.56 µm² of mapped standard cells (19.46% over H3). Sharing the loader and timestamp keeps the combined measurement about 4,049 µm² below the additive H4/H5 projection. The event and waveform controller modules retain their H4/H5 mapped areas. Based on the H3 placed cell area and the 1.47 increment allowance, the estimated routed cell area is 368,421 µm² and row occupancy is 38.3%. The measured diagnostic below confirms a slightly higher 38.5% row occupancy.

| Instance | Origin (µm) | Orientation |
| --- | --- | --- |
| Engine A instruction SRAM | (3.36, 3.78) | FS |
| Engine B instruction SRAM | (677.76, 3.78) | FS |
| Event SRAM | (1217.28, 3.78) | FS |
| Waveform SRAM | (1217.28, 529.20) | N |

The macro footprints fit inside the actual H3 core without overlap, on the cell-site grid and the same Metal4 stripe phase. The two trace SRAMs share x columns with opposite vertical orientations, so their signal edges face the channel and their power columns align. The reference stripe extension explicitly supports stacked SRAMs on common columns. The local configuration check confirms four power connections and 176 distinct slew report targets. The physically measured H3 buffer sites require renewed legality and slew checks in the new placement. Synthesis and configuration evidence is in `test/sim_build/v1-h6-synth/`.

### H6 physical feasibility at 60 MHz

[Global-route diagnostic 51262373569](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51262373569) used commit `5b1668a7e84ee3077641b9e06f7002accf20d03e`, LibreLane 3.1.0.dev4, IHP CMOS5L PDK `89d42ee6d2fd9b50b86a1aada6fee6673c3e6008` and a 16.6667 ns period. The single run completed successfully in 5 min 25 s. It stopped after global-routing STA and excluded the fixed-site ECO buffers.

| Measured result | H3 two SRAMs | H6 four SRAMs |
| --- | ---: | ---: |
| Placed standard-cell area | 307,093 µm² | 374,991 µm² |
| SRAM macro area | 98,977 µm² | 197,954 µm² |
| Total instance area | 406,070 µm² | 572,945 µm² |
| Occupancy of actual legal rows | 28.1% | 38.53% |
| Typical setup worst slack | +5.34124 ns | +5.10465 ns |
| Typical hold worst slack | +0.28143 ns | +0.26077 ns |
| Typical setup/hold TNS | 0 / 0 ns | 0 / 0 ns |
| Final global-route overflow | 0 | 0 |
| Typical maximum-slew violations | 4 | 17 |

The four SRAMs occupied their specified origins and orientations. Actual legal-row area is 973,334.88 µm². Total instance area uses 46.76% of the 1,225,260 µm² die. Final routing demand is 27.73%, with zero overflow and zero placement violations. The standard-cell increase over H3 after global routing is 67,898 µm² (22.11%). Fast and slow metrics in the accumulated flow state are inherited from pre-placement analysis; the final global-routing report covers only the typical corner.

| SRAM | Worst measured input slew | Violations above 0.476 ns |
| --- | ---: | ---: |
| Engine A | 0.567979 ns, DIN[24] | 9 |
| Engine B | 0.562622 ns, DIN[24] | 8 |
| Event recorder | 0.263610 ns, DIN[6] | 0 |
| Waveform recorder | 0.289641 ns, DIN[28] | 0 |

All 176 SRAM inputs were reported. The violating pins are DIN[10,11,13,14,15,17,18,19,24] on A and DIN[10,11,13,14,15,17,18,24] on B. The typical report finds zero maximum-capacitance violations and 176 fanout violations (172 clock-leaf outputs and four other drivers). H7 must review those fanout findings, close slew and confirm all-corner timing.

The offline DEF/LEF audit confirms 19 correctly aligned VPWR and 19 VGND stripes per SRAM, coverage of VDD, VDDARRAY and VSS, and 2.34 µm minimum opposite-rail separation. The reference stripe-extension step completed, including the stacked recorder SRAMs. Pre-extension power-grid warnings remain. The attempted final electrical grid report was absent from the diagnostic artifact, so post-extension electrical connectivity, IR drop and LVS remain open. A dedicated post-extension grid check in the physical flow is needed at H7.

Both actual global-route placement snapshots were audited against the matching PDK cell LEF. Nine of the fourteen earlier fixed-buffer sites remain legal and five require relocation. All 17 newly identified slew targets have provisional legal, non-overlapping buffer sites. The 31 proposed placements are recorded in the local `test/sim_build/v1-h6-regression/provisional-eco-sites.json`; these have not been inserted or physically rechecked. H7 should apply the measured repairs, recheck sites after the resulting placement, and prove slew closure. The full report archive and independent XML regression summaries are in `test/sim_build/v1-h6-regression/`. No full GDS, precheck or gate-level run was part of H6.

The dual-recorder architecture remains the preferred H7 candidate based on area, nominal slack and routing feasibility. The separately preserved event-only candidate is available if the final four-macro signoff cannot qualify.

### H7 signoff attempt at 60 MHz

The single [full H7 flow](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51309898957) on `3546a16` used the 16.6667 ns clock, four SRAMs and LibreLane 3.1.0.dev4. The seven synthesizable HDL files and SRAM wrapper match H6, which passed all 141 RTL cases per memory variant. The hardening configuration targeted 55 load-local `sg13cmos5l_buf_8` repairs, comprising 14 earlier repairs, 17 measured H6 violations and 24 additional input transitions near the slow-corner margin. All sites were checked against both H6 global-route placements.

The routed DEF at `41-odb-insertecobuffers` confirms 55 dedicated buffer outputs, each driving its selected SRAM pin. The run then stopped in `OpenROAD.ResizerTimingPostGRT`. Its three-corner resizer found 15 hold-margin endpoints, with initial worst slack +0.019 ns against the 0.05 ns repair margin. OpenROAD reported RSZ-3015 (no eligible loads) followed by RSZ-3009 on `_21042_/X`.

The exact failing net, `engine.write_data[14]`, is driven by `_21042_/X` and has two input loads, `eco_buffer_9/A` and `eco_buffer_34/A`, driving lane A and B DIN[14]. The previous `RSZ_DONT_TOUCH_RX` matched both ECO instances and their output nets, making the two upstream input loads ineligible for delay insertion. The local correction restricts protection to `^eco_buffer_[0-9]+_net$` and disables post-global-route setup buffer removal. The failed placement confirms the two formerly locked loads are now eligible while all 55 macro-side nets remain protected. The full physical effect is unverified.

| H7 signoff check | Outcome |
| --- | --- |
| H6 exact RTL regression | 141/141 each, unchanged HDL |
| ECO insertion | 55/55 dedicated drivers in post-ECO DEF |
| Post-global-route setup/hold repair | Stopped at RSZ-3009 |
| Final all-corner setup, hold, slew and capacitance | Unavailable |
| Routed power-grid check, IR drop and LVS | Pending |
| Final GDS, precheck and gate-level regression | Did not run |

The H7 post-ECO DEF was independently checked again against the matching SRAM LEF. All four SRAMs retain 19 VPWR and 19 VGND full-height aligned stripes each, with 2.34 µm minimum spacing between opposite rails and no overlap with opposite supply-pin columns. The dedicated routed power-grid check was configured after fill. Its mock connected and disconnected cases passed locally, but the actual run stopped before reaching that step. The gate-level runner passed two smoke cases using the local H6 mapped netlist and independently verified its 141-case XML aggregation. The actual final gate-level netlist was not produced. [Full build logs](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51309898957/artifacts/17652277979) and local `test/sim_build/v1-h7-signoff/` retain the evidence. The single authorized run was consumed. H7 stays open until the corrected candidate can be qualified.

### H7 corrected full-run results at 60 MHz

The single authorized repeat, [run 51312779643](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51312779643), built commit `8983d14` with the same four SRAMs, clock period of 16.6667 ns, LibreLane 3.1.0.dev4 and PDK `89d42ee6d2fd9b50b86a1aada6fee6673c3e6008`. The changed protection constraint resolved the previous resizer error. All 55 buffers remained dedicated to their SRAM terminals through detailed routing. The resizer inserted 14 additional hold-delay buffers and the flow reached extracted multi-corner STA, power-grid analysis, GDS streaming and LVS. The final slow-corner setup checker blocked release; precheck and the full gate-level job were skipped.

| Extracted timing corner | Worst setup (ns) | Worst hold (ns) | Setup TNS (ns) | Hold TNS (ns) | Slew violations | Capacitance violations |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Fast | +7.192386 | +0.070694 | 0 | 0 | 0 | 3 |
| Typical | +3.918883 | +0.280917 | 0 | 0 | 4 | 2 |
| Slow | −1.896970 | +0.617477 | −23.603889 | 0 | 13 | 1 |

| Final routed electrical/geometry check | Result |
| --- | --- |
| Dedicated power-grid step | PASS, four SRAMs and all 12 supply terminals, both grids electrically connected |
| Typical static IR drop | VPWR 0.222 mV, VGND 0.193 mV with the default source model |
| Detailed-routing violations / antenna violations | 0 / 0 |
| LVS | Zero errors |
| Standard cells / four SRAMs | 376,813 / 197,954 µm² |
| Physical GDS | Streamed internally; submission artifact withheld by failing setup gate |
| Gate-level regression / Tiny Tapeout precheck | GitHub jobs skipped; three local routed-netlist smoke cases, pin geometry and KLayout DRC passed |

The actual routed [power-grid report](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51312779643/artifacts/17656885060) confirms that the reference stripe extension solves the pre-extension connectivity warnings for this four-macro geometry. Magic reported 190 illegal-overlap findings in the SRAM flow. The actual streamed GDS independently passed the CMOS5L KLayout rule deck and its dependencies from the pinned PDK with zero DRC findings (332 report categories, zero items), and passed the Tiny Tapeout 8×4 pin geometry check using the final LEF. These local checks resolve the geometry evidence for this layout; the official complete Tiny Tapeout precheck job remains pending.

All 176 SRAM input pins were reported at each corner. The 17 instruction SRAM input slew findings from H6 are resolved. The slow-corner maxima are 0.554389 ns (A REN), 0.399779 ns (B REN), 0.901124 ns (event DIN[4]) and 0.590675 ns (waveform DIN[5]), compared with the 0.5952 ns limit. Eight event DIN[0:7] inputs now violate that limit, and four are also above the typical limit. Five additional slow-corner slew findings are on a single combinational net driven by `_20046_/Y`. Capacitance violations originate on instruction outputs A DOUT[10], B DOUT[20] and `fanout784/X`. The three corners each report 183 fanout findings, including 172 clock-leaf outputs and eleven other drivers.

#### Measured timing closure route

The slow corner's worst path starts at engine A SRAM DOUT[0] and drives a register through the execution decode. Its SRAM clock-to-output delay is 5.5144 ns and subsequent logic includes several small high-fanout buffers. The separate output-enable paths also fail. The post-global-route setup repair reported +0.115 ns before detailed routing, while the extracted worst slack is −1.897 ns. The revised local configuration therefore targets a 2.5 ns setup repair margin at the post-global-route stage without changing the earlier floorplan or clock period. The measured degradation is approximately 2.012 ns. An interpolation of six slow-Liberty buffer arcs at the worst path's measured loads and input slews estimates 1.578 ns of independent arc-delay improvement if those buffers are upsized to `buf_4`; actual timing requires rerouting and extraction.

The proposed local repair set adds 18 output/input buffers to the previous 55. This covers eight event input violations, five waveform margin inputs, lane A REN, the two SRAM output capacitance findings, the high-slew combinational driver and the high-capacitance fanout driver. All 18 targeted terminals exist in the run's pre-ECO DEF and the proposed sites were audited using both the actual pre-ECO and detailed-route placements, matching cell and macro LEF dimensions and preserving the prior site reservations. Keep the macro-side net protection fix, all-corner timing checks and routed electrical power validation. The 73-buffer configuration and 2.5 ns timing margin are local, unqualified repairs. No additional remote run was launched.

The actual generated `final/nl` netlist passed three local cocotb smoke cases using the same gate simulation models: legacy timed instructions, simultaneous dual capture and interleaved readback/reset. Full gate-level regression is still required. The [full reports](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51312779643/artifacts/17656885060) and [extracted STA / IR subset](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51312779643/artifacts/17654948274) are stored in `test/sim_build/v1-h7-corrected/` along with the proposed sites, review JSON, local KLayout report `local-cmos5l-drc.lyrdb` and three gate-level smoke test results. Keep H7 open until the corrected physical candidate has positive setup and hold slack, zero slew violations across all corners, reviewed capacitance and fanout findings, and complete precheck and gate-level evidence.

### H7 73-buffer signoff run at 60 MHz

[Run 51322551305](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51322551305) built the exact published commit `140aca94206fb9eafc864aa5c8a9d0f0262e5801` with four SRAMs, a 16.666667 ns period, 73 ECO buffers, a 2.5 ns post-global-route setup repair margin, LibreLane 3.1.0.dev4 and PDK `89d42ee6d2fd9b50b86a1aada6fee6673c3e6008`. The submission netlist contains 73 ECO buffer instances, and the final routed DEF confirms all 73 distinct target connections. GDS, all ten Tiny Tapeout prechecks and all 141 gate-level cases passed. Both gate-level XML archives match the complete inventory with zero failures, skips, missing cases or duplicates.

| Extracted corner | Worst setup (ns) | Worst hold (ns) | Setup / hold TNS (ns) | Slew violations | Capacitance violations | Fanout findings |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Fast | +8.162937 | +0.110334 | 0 / 0 | 0 | 2 | 181 |
| Typical | +5.499901 | +0.300298 | 0 / 0 | 0 | 2 | 181 |
| Slow | +0.081990 | +0.624279 | 0 / 0 | 0 | 2 | 181 |

All 176 SRAM inputs were reported per corner. Slow-corner maximum slew was 0.282835 ns on engine A, 0.400149 ns on engine B, 0.463875 ns on the event recorder and 0.433148 ns on the waveform recorder. The final layout has 377,522 µm² of standard cells and 197,954 µm² of SRAM. Global-route overflow, final routing DRC, antenna findings, critical disconnected pins and LVS errors were all zero. The routed power check verified all 12 terminals on the four SRAMs and connectivity on both supply nets. Typical static IR drop was 0.222 mV on VPWR and 0.194 mV on VGND using the default source model.

| Remaining capacitance finding | Limit (fF) | Fast (fF) | Typical (fF) | Slow (fF) |
| --- | ---: | ---: | ---: | ---: |
| `engine_b.imem/A_DOUT[22]` | 64.000 | 67.557 | 67.329 | 67.147 |
| `_17816_/X` (`sg13cmos5l_buf_1`) | 300.000 | 308.109 | 307.583 | 307.458 |

Each corner also reports 172 clock-leaf and nine other fanout findings. The build reports capacitance as a warning, which explains the successful GitHub result. The remaining SRAM limit exceedance and buffer load have no approved exception. Keep H7 open and preserve the successful artifacts. A placement audit found provisional legal `buf_8` origins at (989.76, 162.54) µm for the SRAM output and (519.84, 158.76) µm for the standard-cell driver. These sites are free in both pre-ECO and detailed-route placements and avoid the 73 reserved sites. The study is recorded in `cap-repair-site-study.json`. A new extracted run would be needed to verify capacitance and preserve the +0.082 ns slow setup margin. Recheck capacitance, fanout, timing and all release gates on the resulting layout before freezing.

[Final reports](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51322551305/artifacts/17661301829) · [GDS and netlist](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51322551305/artifacts/17659649610) · [Precheck](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51322551305/artifacts/17662438987) · [Gate-level results](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51322551305/artifacts/17682127075). Local evidence is in `test/sim_build/v1-h7-73-buffer/`.

### H7 75-buffer candidate

The full four-SRAM configuration appends two `sg13cmos5l_buf_8` output-load repairs to the 73-buffer build. The new sites were audited against both placement snapshots from run 51322551305. The original buffer order, 60 MHz target, 2.5 ns post-global-route setup repair margin and RTL are preserved.

| Target | Buffer origin (µm) | Worst measured load before repair | Limit |
| --- | --- | ---: | ---: |
| `engine_b.imem/A_DOUT[22]` | (989.76, 162.54) | 67.557 fF | 64.000 fF |
| `_17816_/X` | (519.84, 158.76) | 308.109 fF | 300.000 fF |

Local configuration generation confirms four SRAMs and exactly 75 unique targets with the expected sites. Both target terminals appear in the pre-ECO and routed DEFs. Extracted capacitance and timing for this candidate remain pending. The preceding build had only +0.082 ns slow-corner setup slack, so review the new all-corner reports even if GitHub shows success.

After pushing `codex/v1-hardware`, manually dispatch the [GDS workflow](https://github.com/anonno-02/tt-protocol-emulator/actions/workflows/gds.yaml) on that branch with `layout=baseline`, `clock_mhz=60`, `flow=full`, `instruction_memory=sram` and `librelane_version=3.1.0.dev4`. Leave `diagnostic_run_id` blank. Confirm all 75 buffers in the final layout and review setup, hold, slew, capacitance, fanout, power, routing and LVS. Require the Tiny Tapeout precheck and complete gate-level inventory for that same netlist. The candidate remains unfrozen pending that review.

### H7 right-edge layout

The two recorder SRAMs move 87.36 µm to the right. The instruction memories, all 43 top-left signal pins, clock, RTL and tile size stay fixed. The placer can use all legal rows. Both recorder macros end at the core boundary of 1,721.28 µm, leaving the 2.88 µm tile margin.

| SRAM | Baseline x (µm) | Right-edge x (µm) | Both y (µm) | Orientation |
| --- | ---: | ---: | ---: | --- |
| Engine A | 3.36 | 3.36 | 3.78 | FS |
| Engine B | 677.76 | 677.76 | 3.78 | FS |
| Event trace | 1,217.28 | 1,304.64 | 3.78 | FS |
| Waveform trace | 1,217.28 | 1,304.64 | 529.20 | N |

**Local estimates.** The placement model reproduced all 294 baseline row segments. For right-edge it predicts 976,116 µm² of legal rows and 38.68% occupancy using the prior 377,522 µm² of standard cells. Replaying the stripe allocator with the prior grid and the SRAM LEF predicts 19 VPWR and 19 VGND stripes per macro with a minimum opposite-rail gap of 2.34 µm. The full flow must still demonstrate electrical connectivity, IR drop, routing and timing.

**Buffer review.** In run 51322551305 the insertion DEF placed 48 of 73 buffers away from their requested origins. Some original sites held timing cells. The two additional baseline sites are clear in the pre-ECO and pre-fill detailed-route DEFs. The baseline keeps its exact configuration. On right-edge, eight event and five waveform buffer origins follow their memories. All 75 starting footprints fit the predicted rows without mutual overlap. Occupancy by placed logic remains unknown.

The [audit](../.github/scripts/audit-buffers.py) includes timing cells, checks terminal identity and uses the intersection of free spaces in the global-route and post-resizer DEFs. Each buffer occupies 13 consecutive sites. The search keeps available origins and proposes nearby alternatives for blocked sites. Replaying the archived H6 diagnostic found 75 common sites, 176 measured SRAM inputs and the known 17 typical slew findings. These measurements apply to H6 only. The [right-edge diagnostic](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/51564284122) reached typical setup +5.04461 ns and hold +0.288039 ns with zero overflow. Its initial audit stopped on fanout784/X. Both DEFs map the original source and eight downstream loads to fanout788/X on net788. Corrected replay found 75 common free sites and moved 55 starting positions. All five typical slew findings have proposed repairs. The [full-build settings](../test/README.md#h7-candidate-runs) consume those reviewed sites. The final insertion and routed DEFs determine the actual positions and connections.

### Historical area estimates

Row use counts standard cells against the placement rows left after SRAM clearance. Core use includes the physical macro area. The [60% placement target](../src/config.json) is a planning reference. It does not establish that the layout routes or meets timing.

| Budget item | Standard | Adverse |
| --- | ---: | ---: |
| One complete engine, routed V0.5 | 141,474 µm² | 141,474 µm² |
| Shared control, timestamp and readout | 20,000 µm² | 40,000 µm² |
| Two programmable timing checks and staging | 60,000 µm² | 80,000 µm² |
| Event recorder control | 10,000 µm² | 20,000 µm² |
| Waveform recorder control | 26,000 µm² | 40,000 µm² |
| Row reservation per SRAM, including clearance | 66,000 µm² | 72,000 µm² |
| Additional growth on standard cells | 15% | 20% |

The table below retains the initial V0.5-based comparison. H3 and H6 have measured global-route results; H4 and H5 have independent mapped standard-cell results. Final detailed-route costs remain estimates. Both monitors together need 208 bits for two pairs of 16-bit masks, two pairs of 24-bit limits and two 24-bit counters, before staging and status. At 48.9888 µm² per `dfrbpq_1` those flops alone cost about 10,190 µm².

**Why the waveform allowance increased.** The earlier equal-controller estimate charged 10,000 µm² per bank. A triggered ring also needs sample staging, trigger control, pointers, divider and metadata. As a sizing proxy, allow 192 enabled bits (one `dfrbpq_1` and one `mux2_1` per bit) plus 512 `and2_1` gate equivalents. The local slow library gives `192 × (48.9888 + 18.144) + 512 × 9.072 = 17,534 µm²` rounded. Applying the V0.5 routing factor of 1.47 gives about 25,776 µm², rounded up to 26,000 µm². The adverse case allows 40,000 µm². Replace these proxies with module-level synthesis before committing the floorplan.

| Engines | Recorders | SRAMs | Core use | Row use | Stressed rows | Adverse rows |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 2 | None | 2 | 38.2% | 33.7% | 38.8% | 45.4% |
| 2 | Events | 3 | 43.2% | 36.9% | 42.5% | 51.2% |
| 2 | Waveform | 3 | 44.5% | 38.5% | 44.3% | 53.6% |
| **2** | **Dual** | **4** | **49.4%** | **42.3%** | **48.6%** | **60.4%** |
| 3 | None | 3 | 54.0% | 49.9% | 57.4% | 65.8% |
| 3 | Dual | 5 | 65.2% | 61.5% | 70.8% | 85.5% |

All rows include timing checks. Three-engine rows are area comparisons only. A third tag byte would require a new event encoding. Stressed and adverse percentages include their respective growth factors.

**Standard case.** Four SRAMs occupy 197,954 µm². Standard cells total 398,948 µm² before growth and about 458,790 µm² afterward. Four clearance reservations leave 944,170 µm² of placement rows. At the 60% target this allows 566,502 µm² of cells, leaving **107,712 µm²** after growth.

**Adverse case.** Available rows fall to 920,170 µm². The estimated 555,538 µm² of cells exceed the 552,102 µm² target by **3,436 µm²**. Holding the other adverse assumptions fixed, the waveform controller could use at most 37,137 µm² before growth. Measure all controller costs together. First share readout logic and remove redundant staging where timing permits. Keep both trace banks independent during capture. Reducing sample rate alone saves no macro area. If routing or timing still fails, keep the event recorder and remove waveform capture for the fallback build.

## Physical feasibility at 60 MHz

**Pin distance is the main timing risk.** All 43 non-power interface pins in the V0.5 DEF lie along the top edge between x = 29.76 and 191.04 µm. The rightmost standard cell ends at x = 495.84 µm. Additional engines spread much farther from the pins.

| V0.5 post-route corner | Setup slack | Hold slack | Maximum slew violations |
| --- | ---: | ---: | ---: |
| Fast | +8.1274 ns | +0.1121 ns | 0 |
| Typical | +5.3022 ns | +0.2956 ns | 0 |
| Slow | +0.4200 ns | +0.6239 ns | 0 |

The slow path starts at `engine.imem/A_DOUT[8]` and ends at `uio_out[2]`. Data arrives at 12.6633 ns against 13.0833 ns required. The path to `uio_oe[3]` is the worst reported typical setup path. Keeping pins 0–3 directly connected avoids inserting an owner selector on either path. Placement changes can still consume their margin.

### Output selector sensitivity

A slow-library calculation screens a possible selector on the measured rising data path. For each assumed load between driver and selector, re-evaluate the `a21o_1` B1 rise delay and transition, then use that transition on the selector's A0 input. Keep the observed 97.879 fF external net load on the final cell. Subtract the unmodified driver delay at that load. The numbers use bilinear interpolation of the unconditional Liberty arcs with 0.182804 ns driver input slew.

| Intermediate load | Added delay, `mux2_2` | Added delay, `mux4_1` |
| ---: | ---: | ---: |
| 10 fF | 0.022 ns | 0.317 ns |
| 25 fF | 0.133 ns | 0.426 ns |
| 50 fF | 0.302 ns | 0.597 ns |
| 75 fF | 0.454 ns | 0.756 ns |

At 25 fF the illustrative four-way selector alone consumes roughly the entire V0.5 margin. This is a sensitivity calculation for one rising arc. The library-only baseline gives 0.583 ns for the driver versus 0.555 ns in extracted STA. Wire delay, other arcs, placement, resizing and clocks require a routed design. Even the two-way selector needs checking on the upper pins. Avoid adding a pipeline cycle without revalidating edge sampling, turnaround and open-drain release.

### Floorplan to investigate

Keep both engines near the fixed pin cluster. Place the two trace SRAMs in the right region, stacked vertically with the same horizontal origin and their signal edges facing a central logic channel. Two 440 × 150 µm reservations fit geometrically in 528 × 703.08 µm. Verify rail alignment, stripe clearance and pin escape before accepting a placement. Reserve registered paths for the waveform bus, aligned tags and trigger. Keep feedback timing independent of trace writes.

| Region | Width × height | Macros | Stressed rows | Adverse rows |
| --- | --- | ---: | ---: | ---: |
| Left, engine A | 595.20 × 703.08 µm | 1 | 51.1% | 57.7% |
| Middle, engine B | 595.20 × 703.08 µm | 1 | 51.1% | 57.7% |
| Right, monitor and both recorders | 528.00 × 703.08 µm | 2 | 41.3% | 68.7% |

Each engine region is charged half the shared allowance and 5,000 µm² for event staging. The right region carries the remaining monitoring logic and both controller allowances. This gives 86,000 µm² on the right before standard growth and 130,000 µm² before adverse growth. The widths sum to the measured core width.

The adverse case concentrates too much logic beside the trace banks. Move comparison and feedback registers closer to the engines and rebalance widths after placement. Redistribution alone cannot recover the global shortfall. Keep tag logic off the next-PC path. Check added fanout on actual outputs and enables, including the slow path to pin 2. Align any extra trace pipeline stages in both streams without changing protocol timing.

The [SRAM power flow](../.github/scripts/prepare-hardening.py) extends full-height Metal4 stripes. Validate every macro's array and periphery rails, signal clearances, power connectivity, IR drop and LVS. The five V0.5 input buffer locations are specific to that macro position. Revalidate legal sites for the five original input buffer targets and the four H3 address inputs, then inspect all SRAM pins in each recorder configuration. The V0.5 slow report also flags 74 clock-buffer fanout violations and 70.108 fF on `A_DOUT[10]` against 64 fF allowed. Address these explicitly before qualifying V1.0.

## Decision gates for a future implementation

1. **Protect V0.5.** Use a separate revision. Measure the cost of enabling the upper SRAM byte, write buffers and registered tag capture on one engine first. Require unchanged legacy and extended pin traces. Test stalls, holds, self-jumps, invalid instructions and reset.
2. **Prove the two-engine case.** Check upload isolation, all pin partitions, simultaneous launch, independent stalls, conflicting pin declarations, open-drain release and reset during transfers. Verify the two rules against an independent pin model and the timing model. Confirm feedback latency at one-clock boundaries. Measure routing, setup and hold at 16.667 ns before enabling recording.
3. **Verify each recorder alone.** For events, test simultaneous tags, long gaps, full memory and overflow. For waveforms, cover dividers 1, 6, 60, 600 and 1,024, all trigger sources, phase offsets, early triggers, retriggers, ring wrap, `P` = 0, 128 and 255, manual stop and reset. Compare unwrapped samples against an independent cocotb monitor. Measure each controller and its routing separately.
4. **Combine the recorders.** Force simultaneous writes and staggered freezes. Check that one full bank cannot block the other. Execute the SPI/DHT22 deadline sweep, decode the host readout and compare timestamps and VCD levels against simulation. With feedback disabled, require identical protocol pin behavior across all four capture configurations. Check readback isolation, reset while armed, stale metadata and counter rollover.
5. **Qualify the four-SRAM layout.** Run global routing and STA at 60 MHz before a full build. Review local congestion, both recorder write paths, output taps, trigger alignment, all four power connections and per-macro input buffers. If the dual build misses timing, optimize and remeasure or select the separately verified event-only build at 60 MHz.
6. **Require physical evidence.** Complete both RTL memory regressions, gate-level simulation and detailed routing for the selected design. Inspect all three corners for setup, hold, slew, capacitance and fanout. Check antenna, DRC, LVS, power connectivity, IR drop and Tiny Tapeout precheck. Record the exact tool versions and verify every supply net given the [SRAM stripe issue](https://github.com/TinyTapeout/ttihp-cmos5l-sram-example/issues/1). V0.5 remains the release fallback until those checks pass.

## Reproduce the study

Run from the repository root using Python 3.11 or later. The tests check the area estimates and the event model separately from the V0.5 cocotb regression. The event example uses synthetic timestamps. It does not simulate the waveform ring or host interface.

```sh
python tools/event_model.py
python -m unittest discover -s tools -v
python tools/area_budget.py
python tools/area_budget.py --adverse
python tools/area_budget.py --adverse --waveform 37137
```

The third calculator invocation checks the break-even waveform allowance. Use `--events` and `--waveform` to enter independent controller costs in µm². Use `--peripheral 10000` to reproduce the old equal-controller assumption. To verify the V0.5 inputs, pass `--baseline path/to/reports.zip` or an extracted `state_out.json` from the OpenROAD STAPostPNR step.

For the independent mapping check, use the following Yosys commands with `slow.lib` pointing to the SG13CMOS5L standard-cell slow library. Keep module hierarchy and sum cell areas once. The SRAM has a separate physical area.

```text
read_verilog -D VICARIUS_INSTRUCTION_SRAM src/project.v src/loader.v src/engine.v src/imem_sram.vh src/burst.v
synth -top tt_um_top_ggly_frvr -noabc
check -assert
dfflibmap -liberty slow.lib
abc -liberty slow.lib
clean
stat -liberty slow.lib
```
