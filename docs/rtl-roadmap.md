# Vicarius RTL roadmap

**Vicarius V0.5 is the frozen release baseline.** A burst instruction transfers bits while the instruction engine waits. The uploaded program selects responses and controls protocol state. [RTL freeze](../test/README.md#framed-buffered-rtl-freeze-at-60-mhz)

**V1.0 H6 RTL verification is complete.** The combined candidate captures protocol event markers and triggered physical pin waveforms independently on a common timeline. Both recorders support separate stop and readback. All 141 RTL tests passed per memory variant, including the original 114 V0.5 cases. The four-SRAM 60 MHz global-route feasibility review completed with 38.53% row occupancy, positive typical setup and hold slack and zero overflow. The corrected H7 full flow resolved the hold-repair error and reached extracted STA, connected power grids, IR analysis and clean LVS. Slow setup and residual slew/capacitance remain open. [H7 signoff review](v1-area-budget.md#h7-corrected-full-run-results-at-60-mhz) [H6 verification](../test/README.md#v10-h6-verification)

Follow the [V1.0 implementation and freeze plan](v1-plan.md) first. The [architecture study](v1-area-budget.md) targets two engines, two timing checks and four 256 × 32 SRAMs at 60 MHz on 8×4 tiles. Measure the core, each recorder alone and then both together. The event-only build is the first fallback. V0.5 has passing full GDS and precheck. H3 has preliminary global-route physical results. Hold new protocol families until the hardware decision.

## Current baseline

| Current firmware | Instruction words | Data bytes |
| --- | ---: | ---: |
| [Reusable low-speed USB endpoint-zero responder](usb.md#reusable-endpoint-zero-control-responder) | 256 | 60 |
| [10 Mbit/s Ethernet configurable MAC responder](ethernet.md#ethernet-configurable-mac-responder) | 256 | 64 |
| [20 MHz scripted USB compatibility sequence](usb.md#generate-an-upload-file) | 256 | 64 |
| [JTAG TAP with IDCODE and BYPASS](bench.md#jtag-tap) | 105 | 32 preloaded, 64 at runtime |
| [Classic CAN live receiver](can.md#classic-can-active-transactions) | 238 | 62 |
| [Combined DS18B20 1-Wire sensor](bench.md#ds18b20-function-commands) | 253 | 36 |
| [DHT11/DHT22 sensor responder](bench.md#dht11-and-dht22) | 161 | 52 |

All run on the same frozen RTL. [ISA](isa.md)

The 60 MHz SRAM build of `9b23dc76` passed Tiny Tapeout precheck. Across the three corners, the worst post-route setup and hold slack were +0.4200 ns and +0.1121 ns, and the maximum-slew violation count was zero. The local regression passed 114 RTL tests per instruction-memory variant. [Frozen build and corner results](../test/README.md#framed-buffered-rtl-freeze-at-60-mhz)

Jane Street asks for post-fabrication programmability. UART, SPI, and I²C are the starting point. Low-speed USB and 10 Mbit/s Ethernet are stretch targets. The design must fit the IHP CMOS5L 8×4 shuttle allocation and pass the Tiny Tapeout flow. [Competition rules and FAQ](https://blog.janestreet.com/protocol-emulator-asic-competition/) · [Tiny Tapeout constraints](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/)

## Clock targets

Use **60 MHz as the revised core timing target**. The competition specifies no fixed core clock. Tiny Tapeout estimates about **66 MHz maximum output frequency** through the pads and mux for this shuttle and reports a measured 60 MHz clock from the demo board. Use the I/O estimate as a planning ceiling and check pin timing separately from the internal clock. [Jane Street clock and I/O FAQ](https://blog.janestreet.com/protocol-emulator-asic-competition/#design) · [Tiny Tapeout board guidance](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/#pins-speed-and-the-board)

| Core clock | STA period | Low-speed USB clocks/bit | Full-speed USB clocks/bit | 10BASE-T clocks/half-bit | Role |
| --- | ---: | ---: | ---: | ---: | --- |
| 20 MHz | 50 ns | 13⅓ | 1⅔ | 1 | Legacy uploads and regression |
| 48 MHz | 20.833 ns | 32 | 4 | 2.4 | Fallback target if 60 MHz misses timing |
| 60 MHz | 16.667 ns | 40 | 5 | 3 | Target for the revised datapath |

The table gives nominal timing budgets. At 60 MHz the simulation verifies low-speed USB receiver phase tracking and turnaround with a 40-clock bit period. A modeled 2.5 MHz MII link would give 24 core clocks per nibble. Physical interface timing remains a bench task. [USB-IF signaling rates](https://usb.org/sites/default/files/CabConn_Legacy_3_1_Compliance_Rev_1_1.pdf#page=9)

Carry the selected clock through the program generator, uploader, cocotb clock, Tiny Tapeout clock metadata, and hardening constraint. Compile cycle-based delays and timer thresholds for the selected clock. Run legacy firmware at 20 MHz. Use a measured board or external clock for fast hardware tests and check its accuracy against the protocol budget. [Demo-board clock measurement](https://blog.janestreet.com/protocol-emulator-asic-competition/#design)

## 1. Expand the instruction memory and qualify SRAM

The expanded loader accepts legacy frames and a versioned extended frame. The SRAM variant uses one IHP 256 × 32 macro for uploaded 24-bit instructions and keeps the 64-byte data buffer in standard cells. The memory reads the next program counter on the edge that updates it, including taken branches. Stalled instructions reread their current address. The local regression checks both memory implementations. [Upload frame](isa.md#upload-frame) · [Tiny Tapeout CMOS5L SRAM example](https://github.com/TinyTapeout/ttihp-cmos5l-sram-example)

The 60 MHz SPI regression uses 300 core clocks per half-period to preserve the firmware demo's 100 kHz wire clock. It checks all four modes against the peripheral model. The 20 MHz tests continue to cover the existing uploads.

The baseline slew warnings were on `engine.imem/A_DIN[23:20]`. The four nets had approximately 90–127 fF of extracted wire capacitance and each was driven by a single-strength input buffer. The candidate registers the input nibble before the loader uses it. Local Yosys synthesis confirmed that these SRAM inputs now have register drivers. [Baseline timing reports](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49535991884/artifacts/16878363184)

The generated-clock candidate passed the 60 MHz global-route check, full GDS build, Tiny Tapeout precheck, and all 36 GitHub gate-level tests. All four SRAM inputs met their extracted slew limits in all three corners. The smallest margin was 15.6 ps at the slow corner. [Full-build results](../test/README.md#full-transfer-build-at-60-mhz)

## 2. Put timed bit transfers in reusable hardware

The first **programmable transfer datapath** owns the selected pins for a bounded transfer and returns completion status to the program. It reads or writes the existing data RAM while the engine waits. The 2.5 MHz SPI burst ran at 60 MHz in all four modes and both bit orders. It exchanged three bytes with continuous SCK under one chip-select assertion and reduced the firmware from 91–99 words to 23. The timed mode emitted a raw 1.5 Mbit/s two-byte stream with 40 core clocks per bit. [Burst instruction reference](isa.md#buffered-transfers)

| Hardware capability | Program controls | First proof |
| --- | --- | --- |
| Clocked serial shift | Data and clock pin mapping, generated or external clock, sample edge, bit order, and length | Multi-byte SPI in all four modes |
| Timed serial output | Integer bit period, output pin, bit order, and length | Raw serial output at the low-speed USB symbol rate |
| Bounded buffer access | Start address, length, in-place clocked capture, and completion status | Transfer through byte 63, rejected overflow, and reset with pins released |

External-clock transfers use synchronized edges to shift and sample buffered data. Timed receive captures raw serial bits into the buffer at a fixed cadence, with the first sample halfway into the first bit period. Indexed reads and writes let an uploaded program walk packet tables with scratch registers while retaining the ordinary data pointer. Preserve the direct pin instructions for I²C START and STOP, turnaround, and exception handling. [Indexed instructions](isa.md#register-indexed-data)

The SWD IDCODE responder uses the same RTL as the SPI demo. Its 20-word upload uses indexed reads to stream ACK, IDCODE, and even parity from a 37-byte table. Cocotb checks request parity and both turnarounds at a 60 MHz core clock with a 1 MHz host clock. [SWD demo](bench.md#swd-idcode)

The JTAG firmware encodes TAP states as branch destinations. It keeps the uploaded identifier in the lower half of the data buffer and uses the upper half to delay incoming TDI by 32 bits. The longest path occurs every 32 shifts when the buffer cursors wrap. At a 60 MHz core, allocating more time to TCK high allows a faster scan clock. [JTAG clock limits](../test/README.md#jtag-clock-limits)

## 3. Grow capability with measured protocol milestones

**Low-speed USB.** The buffered datapath handles NRZI, bit stuffing, CRC5 and CRC16, RX clock recovery, and SYNC/PID and EOP framing. A 256-word control responder uses 60 buffer bytes and supports repeated standard endpoint-zero requests, including variable-length descriptor reads, configuration, interface, and GET_STATUS. It handles the tested retransmissions and idle bus reset. The twelve final simulation checkpoints cover these features at 60 MHz. Physical USB, reset during all blocking transfers, and broader Chapter 9 coverage remain separate work. [Buffered control responder](usb.md#reusable-endpoint-zero-control-responder) · [RTL freeze](../test/README.md#framed-buffered-rtl-freeze-at-60-mhz)

**10 Mbit/s Ethernet.** The frozen RTL transmits digital Manchester symbols with a three-clock half-bit at 60 MHz. The 224-word full-frame transmitter generates the FCS and streams 72 wire bytes (preamble, SFD and a 64-byte frame) in 57.6 µs. A reusable 256-word responder filters a configured local MAC, accepts arbitrary source MAC, type and 46-byte payload values, checks the incoming FCS, exchanges addresses and computes the reply FCS. A compact CRC workspace uses the original FCS field while preserving the variable source MAC. A marker-driven serial loop streams all 64 raw reply bytes. Tests cover multiple local/source addresses, successive transactions, ±1.5% bit-period drift, 6 ns edge jitter and rejection of wrong-address and corrupted frames. The previous fixed-MAC program retains optional payload edits. Larger frames, combined response policies, processing latency and physical 10BASE-T signaling remain future checkpoints. [Full-frame TX](ethernet.md#ethernet-full-frame-transmission) · [Preamble and SFD](ethernet.md#ethernet-preamble-and-start-frame-delimiter) · [Configurable MAC responder](ethernet.md#ethernet-configurable-mac-responder) · [Tiny Tapeout board and external electronics](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/#pins-speed-and-the-board)

**Classic CAN.** The raw programs demonstrate standard 11-bit data frames at 500 kbit/s and 1 Mbit/s. Firmware implements on-chip CRC-15 and stuffing in separate TX and RX images. A four-chunk, table-driven CRC update takes 21 core clocks, enabling the live receiver to check CRC and assert ACK within the frame at both rates. The 238-word receiver uses 62 bytes, and the pre-encoded active transmitter checks arbitration and transmit errors. Cocotb exercises all DLC values and corrupted CRC, stuffing and trailer fields. The single-transaction demonstrations use SOF-referenced timing. Continuous resynchronization, retries and error confinement are further work. [CAN simulation guide](can.md) · [Verification](../test/README.md#classic-can-verification)

**1-Wire DS18B20.** The combined 253-word image implements five ROM commands and six sensor function commands at standard speed using 36 buffer bytes for ROM, scratchpad, configuration shadow, temperature values and a bit-count table. It supports discovery, addressed scratchpad access, timed conversion and Dallas CRC-8 generation on the same upload. All six 1-Wire tests passed in both 109-test regressions at 60 MHz. Alarm Search eligibility is upload-configured, and the memory shadow is volatile. The smaller ROM-only image remains available. [Firmware and pin guide](bench.md#1-wire-ds18b20) · [Verification](../test/README.md#1-wire-checkpoints)

**DHT11/DHT22.** A 161-word image uses 52 data bytes and one open-drain pin to respond with a configurable 40-bit sensor frame. Firmware calculates the checksum from the four uploaded measurement bytes using table-driven nibble addition. Tests verify DHT11 and DHT22 start thresholds, repeated requests, start-edge timing, aborted turnaround, signed temperature and checksum boundaries. Both memory variants passed all five DHT tests at 60 MHz in the 114-test regression. The firmware reports a fixed uploaded reading. Physical conversion and minimum sampling intervals are outside the demonstrated behavior. [Firmware and pin guide](bench.md#dht11-and-dht22) · [Waveform verification](../test/README.md#dht11-and-dht22-verification)

## Protocol development roadmap

The target is 25 demonstrated protocol families on the frozen, 60 MHz architecture. UART, I²C, SPI, PS/2, SWD, low-speed USB and 10 Mbit/s Ethernet are the seven baseline demonstrations. JTAG, Classic CAN, 1-Wire and DHT11/DHT22 have since brought the total to **11 verified families**. The remaining fourteen are implementation targets whose feasibility must be established against the instruction, memory and timing budgets.

| Phase | Demonstration target | Target cumulative total | Status |
| --- | --- | ---: | --- |
| Named protocols | JTAG and Classic CAN | 9 | Verified |
| Sensors and peripherals | 1-Wire, DHT11/DHT22, I²S, WS2812B, APA102, SENT | 15 | In progress (11 verified) |
| Industrial and automotive | LIN, Modbus RTU, DMX512, DALI, PROFIBUS-style framing, Wiegand | 21 | Planned |
| Additional interfaces | MIDI, NEC infrared, MDIO, Microwire | 25 | Planned |

| Priority | Protocol | Demonstration scope | Status |
| ---: | --- | --- | --- |
| 1 | JTAG | TAP, IDCODE, BYPASS, scans, pause/resume and timing | Verified |
| 2 | Classic CAN | Standard frames, stuffing, CRC-15, live ACK, arbitration and error detection | Verified |
| 3 | 1-Wire | DS18B20 discovery, selection, memory commands, temperature conversion and CRC-8 | Verified |
| 4 | DHT11/DHT22 | Configurable temperature and humidity response and checksum | Verified |
| 5 | I²S | Stereo audio transmission and reception | First after freeze |
| 6 | WS2812B | Programmable RGB LED data stream | Planned |
| 7 | APA102 | Clocked RGB LED frames | Planned |
| 8 | SENT | Automotive sensor pulse encoding and CRC | Planned |
| 9 | LIN | Break, synchronization, protected identifier and checksum | Planned |
| 10 | Modbus RTU | Addressed register responder and CRC-16 | Planned |
| 11 | DMX512 | Break, start code and selected lighting channels | Planned |
| 12 | DALI | Manchester-coded lighting commands and responses | Planned |
| 13 | PROFIBUS-style UART framing | Selected telegram exchange and parity | Planned |
| 14 | Wiegand | 26-bit and 34-bit access-control formats and parity | Planned |
| 15 | MIDI | Note events, running status and serial timing | Planned |
| 16 | NEC infrared | Command encoding, decoding and repeat frames | Planned |
| 17 | MDIO | Clause 22 PHY register reads and writes | Planned |
| 18 | Microwire | EEPROM-style command and data exchange | Planned |

After the [hardware freeze decision](v1-plan.md#freeze-checklist), start with I²S stereo audio transmission and reception. Follow the [ordered firmware queue](v1-plan.md#protocol-queue) and its [stretch targets](v1-plan.md#beyond-25). Each protocol is verified using a pin-level cocotb model and measured instruction and buffer budgets. A completed protocol is followed by the full regression on both instruction-memory variants and updated documentation. Physical bench verification and broader protocol compliance require separate evidence.

### Verification and release cadence

| Milestone | Verification |
| --- | --- |
| Individual firmware feature | Targeted local cocotb tests |
| Completed protocol | Full local RTL regression on both memory variants, assembler checks, and documentation |
| Completed development phase | Main-branch GitHub build, GDS, precheck, gate-level simulation and documentation |
| Final submission | Consolidated verification, timing and signoff review |

The full 60 MHz SRAM GDS workflow runs on every push to `main`. The latest published gate-level suite at `16634b5` covered 87 tests. The newer 114-test local regression includes JTAG, Classic CAN, 1-Wire and DHT. [Verification results](../test/README.md#current-verification-status) · [Workflow](../.github/workflows/gds.yaml)

## Release decision

Keep V0.5 as the release fallback until a V1.0 candidate meets the [freeze checklist](v1-plan.md#freeze-checklist). Once a release target is selected, add protocols through uploads. Changes to the HDL or hardening configuration require a new build for signoff. [Competition rules](https://blog.janestreet.com/protocol-emulator-asic-competition/#the-rules)
