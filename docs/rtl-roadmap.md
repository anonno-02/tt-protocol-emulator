# Vicarius RTL roadmap

**Keep the routed 256-word SRAM design as the release baseline.** The transfer candidate adds a programmable burst datapath that moves a stream of bits while the engine waits on one instruction. The uploaded program still decides which response to send and when to change protocol state.

## Current baseline

The 256-word design serves SET_ADDRESS, both 18-byte descriptors, configuration and interface requests, and all three endpoint-zero GET_STATUS variants in one scripted low-speed USB upload. At the final checkpoint the image fills all 256 instruction slots and 64 data bytes. The local cocotb suite covers the sequence at 20 MHz. [Current ISA](isa.md) · [USB program measurements](usb.md#generate-an-upload-file)

The SRAM variant passed GDS, power-grid checks, LVS, and Tiny Tapeout precheck at a 60 MHz core constraint. Worst post-route setup and hold slack were +3.7366 ns and +0.1232 ns. The gate-level job passed all 36 tests at 20 MHz stimulus, and the eight newer USB cases passed locally on that same netlist. The timing report recorded up to four maximum-slew violations per corner. [GitHub run](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49535991884) · [Verification details](../test/README.md#recorded-results)

Jane Street asks for post-fabrication programmability. UART, SPI, and I²C are the starting point. Low-speed USB and 10 Mbit/s Ethernet are stretch targets. The design must fit the IHP CMOS5L 8×4 shuttle allocation and pass the Tiny Tapeout flow. [Competition rules and FAQ](https://blog.janestreet.com/protocol-emulator-asic-competition/) · [Tiny Tapeout constraints](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/)

## Clock targets

Use **60 MHz as the revised core timing target**. The competition specifies no fixed core clock. Tiny Tapeout estimates about **66 MHz maximum output frequency** through the pads and mux for this shuttle and reports a measured 60 MHz clock from the demo board. Use the I/O estimate as a planning ceiling and check pin timing separately from the internal clock. [Jane Street clock and I/O FAQ](https://blog.janestreet.com/protocol-emulator-asic-competition/#design) · [Tiny Tapeout board guidance](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/#pins-speed-and-the-board)

| Core clock | STA period | Low-speed USB clocks/bit | Full-speed USB clocks/bit | 10BASE-T clocks/half-bit | Role |
| --- | ---: | ---: | ---: | ---: | --- |
| 20 MHz | 50 ns | 13⅓ | 1⅔ | 1 | Legacy uploads and regression |
| 48 MHz | 20.833 ns | 32 | 4 | 2.4 | Fallback target if 60 MHz misses timing |
| 60 MHz | 16.667 ns | 40 | 5 | 3 | Target for the revised datapath |

The table gives nominal timing budgets. Receiver phase, synchronization, turnaround, and external interface timing still need tests. A 60 MHz clock gives the low-speed USB datapath an integer 40-clock bit period and an external 2.5 MHz MII link 24 core clocks per nibble. Direct Manchester signaling requires its own receive and electrical validation. [USB-IF signaling rates](https://usb.org/sites/default/files/CabConn_Legacy_3_1_Compliance_Rev_1_1.pdf#page=9) · [10BASE-T transmit and MII timing](https://ww1.microchip.com/downloads/en/devicedoc/00002165b.pdf#page=18)

Carry the selected clock through the program generator, uploader, cocotb clock, Tiny Tapeout clock metadata, and hardening constraint. Compile cycle-based delays and timer thresholds for the selected clock. Run legacy firmware at 20 MHz. Use a measured board or external clock for fast hardware tests and check its accuracy against the protocol budget. [Demo-board clock measurement](https://blog.janestreet.com/protocol-emulator-asic-competition/#design)

## 1. Finish verifying the 256-word baseline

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

External-clock transfers now use synchronized edges to shift and sample buffered data. The next datapath additions are timed receive and register-indexed data addressing so uploaded programs can traverse packet tables. Preserve the direct pin instructions for I²C START and STOP, turnaround, and exception handling.

**Exit gate.** Run the migrated SPI demo and an SWD ID-read responder written after the new operations are defined. Use the same RTL for both and check SWD request and response parity and bidirectional turnaround. At the selected clock, measure instruction words per upload, sustained cycles per bit, buffer service, and post-route timing against the capacity baseline. The new operations should earn their area by handling multiple protocols without new protocol-specific RTL. [Arm SWD transaction example](https://developer.arm.com/-/media/Arm%20Developer%20Community/PDF/Low_Pin-Count_Debug_Interfaces_for_Multi-device_Systems.pdf#page=4)

## 3. Grow capability with measured protocol milestones

**Low-speed USB.** Add the shared streaming transforms after the base transfer datapath passes. Start with transition-on-zero encoding and decoding, configurable stuffing, and a polynomial CRC unit. Verify RX sampling and phase correction separately from TX. Keep address, endpoint, descriptor selection, DATA toggles, and retry policy in the uploaded program. Serve the two descriptors as ordinary data and budget 36 bytes for the descriptors, two 8-byte payload windows, and 12 working bytes. Header and CRC state live in the datapath registers under this 64-byte target. Repeat the earlier one-upload test, then demonstrate short requested lengths and distinguish a bad token, a bad CRC, and a lost ACK. Use the older scripted test as a reference for response timing.

**10 Mbit/s Ethernet.** Start from an external 10BASE-T PHY with a documented MII interface. Prototype transmit first with a modeled 2.5 MHz nibble clock, four data pins, and transmit enable. Measure timing with a four-bit mode of the same transfer datapath, and put frame assembly and policy in the uploaded program. Verify preamble, frame bytes, padding, FCS, and interframe gap before adding receive. Budget receive pins, clock-domain behavior, and PHY wiring separately. The initial target is digital MAC-side framing. Direct 10BASE-T signaling and full-speed USB are later targets gated by pin timing, clock recovery, and hardware verification. [10BASE-T/MII timing](https://ww1.microchip.com/downloads/en/devicedoc/00002165b.pdf#page=18) · [Tiny Tapeout board and external electronics](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/#pins-speed-and-the-board)

## Release decision

Use the newest revision that has passing UART, SPI, and I²C regressions, updated upload tools, GDS, and Tiny Tapeout precheck. Keep the validated 60 MHz SRAM design available while the transfer datapath is evaluated. Plan a release decision one week before the January 18 AoE submission deadline. [Competition deadline](https://blog.janestreet.com/protocol-emulator-asic-competition/#the-rules)
