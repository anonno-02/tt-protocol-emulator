# Vicarius RTL roadmap

**Build a larger, compatible baseline first. Then add one programmable transfer datapath that can move a stream of bits without executing instructions between bits.** The uploaded program will still decide what a packet means, which response to send, and when to change protocol state.

## Why revise the RTL

The current design sends and receives low-speed USB in simulation at 20 MHz. SET_ADDRESS and the first 18-byte descriptor use all 128 instruction slots and all 32 data bytes. The best prototype that adds the configuration descriptor needs 181 words and 32 bytes. That number is an assembly budget for an over-limit prototype. Its full transfer timing and behavior still need verification. [Current ISA](isa.md) · [USB measurements](usb.md#configuration-descriptor-fit-check)

The USB result exposes two distinct constraints. Byte checks, transmit-template updates, and packet sequencing fill the program store. Higher-rate interfaces add a timing constraint. The memory revision addresses the first constraint, and the transfer datapath addresses per-bit work.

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

## 1. Establish a compatible 256-word baseline

Start with **256 × 24-bit instruction words and 64 bytes of packet data** on the existing pinout. Prove legacy behavior at 20 MHz and measure the candidate against the 60 MHz constraint before adding the transfer datapath. The arrays would contain 6,656 raw storage bits, up from 3,328, before validity bits and control logic. The 181-word experiment leaves 75 instruction slots under this proposed ceiling, if it assembles and runs correctly after migration. Make the depths parameters so synthesis can also measure the existing sizes for comparison. The previous GDS run reported 35.8% utilization at one detailed-placement stage and no final setup or hold violations at 20 MHz. Doubling the raw storage makes a fresh synthesis and routing run necessary. [Previous GDS run](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48721581420)

1. Update the loader, engine, assembler, board loader, and test fixture together. Widen instruction addresses to eight bits, and represent the length and the next program counter with nine bits so falling through word 255 stops at 256. Extend the branch forms the compiler needs while keeping existing encodings and cycle timing valid. Keep the short masked branch available with its current destination range. Widen data addresses, counts, and bounds independently.
2. Keep the legacy upload frame and reserve its invalid zero-length prefix for a versioned extended frame. Define the extended instruction count as length minus one to represent all 256 words in eight bits. Include an explicit data length and require the complete frame and RUN marker before execution. Round-trip the frame through the assembler and board loader.
3. Check upload boundaries at words 127, 128, 255, and 256, branch and return across address 127, first and last data bytes, over-limit lengths, and reset during loading or execution. Run the existing RTL and assembler regression with legacy frames. Verify that old pin-level timing still matches.
4. Reassemble the best combined USB prototype with real relocations. Verify SET_ADDRESS and both 18-byte reads in one upload, including address commit after the host ACK, old-address rejection, payloads, toggles, CRCs, status, bus release, and turnaround. Keep this as a capacity checkpoint for the revision.

**Exit gate.** Use the same Tiny Tapeout hardening flow to compare mapped cell area, congestion, and setup and hold slack. Check the instruction-store read, decode, and branch path early at 60 MHz. If it misses, identify the critical path before changing the fetch or memory implementation, then evaluate the 48 MHz fallback. Require routed timing closure, GDS, precheck, and gate-level regression at the selected rate before claiming it. Retain the 20 MHz regression as the compatibility check. If standard-cell memory dominates area or delay, measure a supported SRAM macro and account for its read latency before adopting it. [Tiny Tapeout guidance on memory and placement](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/#how-much-fits)

### Compare the instruction memory implementations

The GDS workflow's `global-route` option stops at the timing analysis after global routing and publishes timing, congestion, and stage logs. Run it at 20 MHz with `flops` and `sram`. Compare mapped area, post-CTS hold buffer count, Metal3 overflow, and estimated setup and hold slack. Pushes to a `codex/hardening-*` branch start both diagnostics. Use `full` on the better candidate when it is ready for detailed routing and precheck.

The SRAM variant uses one IHP 256 × 32 macro for the uploaded 24-bit instructions and keeps the 64-byte data buffer in standard cells. The memory reads the next PC on the edge that updates the PC, including taken branches. Stalled instructions reread their current address. The macro floorplan and power stripe settings are a starting point for this tile and need verification against the routed layout. [Tiny Tapeout CMOS5L SRAM example](https://github.com/TinyTapeout/ttihp-cmos5l-sram-example)

For local 20 MHz simulation, run `python test/run_rtl.py --sram-model-dir PATH` with the foundry's `RM_IHPSG13_1P_256x32_c2_bm_bist.v` and `RM_IHPSG13_1P_core_behavioral_bm_bist.v` in that directory. Keep commit `e240fa5` available as the routed fallback while the 256-word candidate is evaluated.

## 2. Put timed bit transfers in reusable hardware

Add one **programmable transfer datapath** alongside the existing control engine. The first version owns the selected pins for a bounded transfer and returns completion or a fault to the program. It reads or writes the existing data RAM directly. The control engine waits for completion, which keeps arbitration and pin ownership simple for the first implementation.

| Hardware capability | Program controls | First proof |
| --- | --- | --- |
| Clocked serial shift | Data and clock pin mapping, generated or external edge, sampling and driving edge, bit order, length, and drive or release | Multi-byte SPI in all four modes, with one chip-select assertion |
| Timed serial burst | Integer or fractional bit period, initial phase, pin direction, and receive length | A buffered UART burst and a low-speed USB waveform generated by the same timing hardware |
| Bounded buffer access | Start address, length, direction, and completion status | Transfer around the last buffer byte, early abort, and reset with pins released |

Add register-indexed data addressing and a looping counter so uploaded programs can traverse buffers and packet tables. Preserve the existing direct pin instructions for fine-grained operations such as I²C START and STOP, turnaround, and exception handling. Test the new operations independently for edge timing, bit order, underrun or overflow, and reset during a burst before migrating a demo.

**Exit gate.** Run the migrated SPI demo and an SWD ID-read responder written after the new operations are defined. Use the same RTL for both and check SWD request and response parity and bidirectional turnaround. At the selected clock, measure instruction words per upload, sustained cycles per bit, buffer service, and post-route timing against the capacity baseline. The new operations should earn their area by handling multiple protocols without new protocol-specific RTL. [Arm SWD transaction example](https://developer.arm.com/-/media/Arm%20Developer%20Community/PDF/Low_Pin-Count_Debug_Interfaces_for_Multi-device_Systems.pdf#page=4)

## 3. Grow capability with measured protocol milestones

**Low-speed USB.** Add the shared streaming transforms after the base transfer datapath passes. Start with transition-on-zero encoding and decoding, configurable stuffing, and a polynomial CRC unit. Verify RX sampling and phase correction separately from TX. Keep address, endpoint, descriptor selection, DATA toggles, and retry policy in the uploaded program. Serve the two descriptors as ordinary data and budget 36 bytes for the descriptors, two 8-byte payload windows, and 12 working bytes. Header and CRC state live in the datapath registers under this 64-byte target. Repeat the earlier one-upload test, then demonstrate short requested lengths and distinguish a bad token, a bad CRC, and a lost ACK. Use the older scripted test as a reference for response timing.

**10 Mbit/s Ethernet.** Start from an external 10BASE-T PHY with a documented MII interface. Prototype transmit first with a modeled 2.5 MHz nibble clock, four data pins, and transmit enable. Measure timing with a four-bit mode of the same transfer datapath, and put frame assembly and policy in the uploaded program. Verify preamble, frame bytes, padding, FCS, and interframe gap before adding receive. Budget receive pins, clock-domain behavior, and PHY wiring separately. The initial target is digital MAC-side framing. Direct 10BASE-T signaling and full-speed USB are later targets gated by pin timing, clock recovery, and hardware verification. [10BASE-T/MII timing](https://ww1.microchip.com/downloads/en/devicedoc/00002165b.pdf#page=18) · [Tiny Tapeout board and external electronics](https://tinytapeout.com/competitions/jane-street-tt-protocol-emulator/#pins-speed-and-the-board)

## Release decision

Use the newest revision that has passing UART, SPI, and I²C regressions, updated upload tools, GDS, and Tiny Tapeout precheck. Keep the previously hardened revision as the submission fallback while the capacity and datapath changes are evaluated. Plan a release decision one week before the January 18 AoE submission deadline so layout or verification problems leave time to use the fallback. [Competition deadline](https://blog.janestreet.com/protocol-emulator-asic-competition/#the-rules)
