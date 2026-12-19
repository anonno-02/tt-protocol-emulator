# Vicarius RTL roadmap

**The framed buffered RTL is the release baseline.** A burst instruction transfers bits while the instruction engine waits. The uploaded program selects responses and controls protocol state. [RTL freeze](../test/README.md#framed-buffered-rtl-freeze-at-60-mhz)

## Current baseline

| Current firmware | Instruction words | Data bytes |
| --- | ---: | ---: |
| [Reusable low-speed USB endpoint-zero responder](usb.md#reusable-endpoint-zero-control-responder) | 256 | 60 |
| [10 Mbit/s Ethernet configurable MAC responder](ethernet.md#ethernet-configurable-mac-responder) | 256 | 64 |
| [20 MHz scripted USB compatibility sequence](usb.md#generate-an-upload-file) | 256 | 64 |

All three run on the same frozen RTL. [ISA](isa.md)

The 60 MHz SRAM build of `9b23dc76` passed Tiny Tapeout precheck. Across the three corners, the worst post-route setup and hold slack were +0.4200 ns and +0.1121 ns, and the maximum-slew violation count was zero. The local regression passed 87 RTL tests per instruction-memory variant. [Frozen build and corner results](../test/README.md#framed-buffered-rtl-freeze-at-60-mhz)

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

## 3. Grow capability with measured protocol milestones

**Low-speed USB.** The buffered datapath handles NRZI, bit stuffing, CRC5 and CRC16, RX clock recovery, and SYNC/PID and EOP framing. A 256-word control responder uses 60 buffer bytes and supports repeated standard endpoint-zero requests, including variable-length descriptor reads, configuration, interface, and GET_STATUS. It handles the tested retransmissions and idle bus reset. The twelve final simulation checkpoints cover these features at 60 MHz. Physical USB, reset during all blocking transfers, and broader Chapter 9 coverage remain separate work. [Buffered control responder](usb.md#reusable-endpoint-zero-control-responder) · [RTL freeze](../test/README.md#framed-buffered-rtl-freeze-at-60-mhz)

**10 Mbit/s Ethernet.** The frozen RTL transmits digital Manchester symbols with a three-clock half-bit at 60 MHz. The 224-word full-frame transmitter generates the FCS and streams 72 wire bytes (preamble, SFD and a 64-byte frame) in 57.6 µs. A reusable 256-word responder filters a configured local MAC, accepts arbitrary source MAC, type and 46-byte payload values, checks the incoming FCS, exchanges addresses and computes the reply FCS. A compact CRC workspace uses the original FCS field while preserving the variable source MAC. A marker-driven serial loop streams all 64 raw reply bytes. Tests cover multiple local/source addresses, successive transactions, ±1.5% bit-period drift, 6 ns edge jitter and rejection of wrong-address and corrupted frames. The previous fixed-MAC program retains optional payload edits. Larger frames, combined response policies, processing latency and physical 10BASE-T signaling remain future checkpoints. [Full-frame TX](ethernet.md#ethernet-full-frame-transmission) · [Preamble and SFD](ethernet.md#ethernet-preamble-and-start-frame-delimiter) · [Configurable MAC responder](ethernet.md#ethernet-configurable-mac-responder) · [Tiny Tapeout board and external electronics](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/#pins-speed-and-the-board)

## Release decision

Use the frozen 60 MHz SRAM revision for release evaluation. Keep new protocol behavior in uploaded programs where the current ISA can express it. Changes to the HDL or the hardening configuration require a new build for signoff. [Competition rules](https://blog.janestreet.com/protocol-emulator-asic-competition/#the-rules)
