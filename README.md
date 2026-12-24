# Vicarius

**Vicarius V0.5** is the frozen single-engine RTL. The [V1.0 design study](docs/v1-area-budget.md) targets two engines at 60 MHz on 8×4 tiles. Its proposed [dual trace](docs/v1-area-budget.md#dual-trace-architecture) would pair a protocol event log with a triggered digital waveform so a developer could inspect the pins around a missed deadline. The [Python model](tools/event_model.py) covers events and timing rules only.

The V1.0 H6 development branch implements two programmable engines, two timing rules and two independent recorders for event logs and triggered digital waveforms. Both captures record the reactive SPI/DHT22 experiment on a single cycle timeline. Bank-selectable host readback produces a correlated CSV and VCD. The separate H4 event-only and H5 waveform-only candidates are preserved. [Dual capture format](docs/isa.md#v10-dual-capture-h6) · [Implementation plan](docs/v1-plan.md)

**A programmable serial protocol engine for Tiny Tapeout.** Upload a program to control eight bidirectional pins with up to 256 instructions and 64 writable data bytes. Eleven protocol families have been demonstrated in simulation on the same architecture. The framed buffered RTL passed the 60 MHz SRAM build, post-route setup, hold and slew checks, and Tiny Tapeout precheck. The test suite uses 20 MHz for legacy uploads and 60 MHz for the newer transfer demos.

[V1.0 implementation and freeze plan](docs/v1-plan.md) · [Architecture and ISA](docs/isa.md) · [Protocol roadmap](docs/rtl-roadmap.md#protocol-development-roadmap) · [Demo and bench guide](docs/bench.md) · [Verification](test/README.md) · [Tiny Tapeout datasheet](docs/info.md)

[USB simulation guide](docs/usb.md) · [Ethernet simulation guide](docs/ethernet.md) · [CAN simulation guide](docs/can.md)

## Demonstrated protocols

| Protocol | Mode and speed | What the demo does |
| --- | --- | --- |
| UART | 115200 baud, 8N1 | Transmits a byte or receives and echoes one. Reports a low stop bit as a framing error. |
| I²C | 100 and 400 kHz | Emulates TMP117 startup and a scripted 25 → 80 → 25 °C temperature cycle. |
| SPI | Modes 0–3 | The software controller runs at 100 kHz. The generated-clock hardware burst sustained 2.5 MHz in RTL simulation at a 60 MHz core clock. The external-clock burst also exchanges buffered bytes in all four modes in simulation. |
| SWD | IDCODE read, 1 MHz SWCLK | A 20-word upload checks request parity and returns ACK OK, the IDCODE, and even data parity with turnaround in both directions. |
| PS/2 | Keyboard-to-host | Sends up to 32 scan-code bytes with odd parity and checks for host inhibit before each frame. |
| Low-speed USB | 1.5 Mbit/s | One 60 MHz buffered control responder serves SET_ADDRESS, variable-length device and configuration descriptors, configuration and interface selection/readback, and three GET_STATUS recipients. It supports tested retries and idle bus reset. |
| Ethernet Manchester TX/RX | 10 Mbit/s | At 60 MHz, a reusable 256-word responder filters an upload-configured destination MAC, accepts arbitrary source MAC and payload data, validates incoming FCS, exchanges both addresses and generates a new FCS for the complete reply. A fixed-MAC variant also supports configurable payload edits. [Full-frame TX](docs/ethernet.md#ethernet-full-frame-transmission) · [Configurable MAC responder](docs/ethernet.md#ethernet-configurable-mac-responder) |
| [JTAG TAP](docs/bench.md#jtag-tap) | 2.5 MHz TCK at 50% duty | A 105-word upload implements all 16 TAP states, five-clock reset, configurable IDCODE and one-bit BYPASS. A longer high phase supports 3.333 MHz in simulation. [Timing limits](test/README.md#jtag-clock-limits) |
| [Classic CAN TX/RX](docs/can.md#classic-can-active-transactions) | 500 kbit/s and 1 Mbit/s | Standard 11-bit data frames, on-chip encoding and checking, live CRC validation and ACK, transmit arbitration and active error flags. Separate uploads demonstrate each role. |
| [1-Wire DS18B20](docs/bench.md#1-wire-ds18b20) | Standard speed | A single 253-word sensor upload implements all five ROM commands and six function commands, including timed conversion, writable scratchpad and on-chip CRC-8. Alarm eligibility is upload-configured. |
| [DHT11/DHT22](docs/bench.md#dht11-and-dht22) | Single-wire pulse-width signalling | A 161-word upload returns configurable temperature and humidity measurements with on-chip checksum generation, repeated reads, model-specific start qualification and turnaround recovery. |

The demos have been verified in digital simulation. Ethernet uses a single digital Manchester pin and currently handles minimum-size frames. Physical interface and board testing remain pending. The capacity revision accepts the legacy uploads used for PS/2 and USB. The framed buffered RTL is frozen at the [60 MHz SRAM checkpoint](test/README.md#framed-buffered-rtl-freeze-at-60-mhz). JTAG, Classic CAN, 1-Wire and DHT11/DHT22 were subsequently added entirely through uploaded programs. The [protocol roadmap](docs/rtl-roadmap.md#protocol-development-roadmap) records future development targets.

## Quick start

Use Python 3.11 or later and put Icarus Verilog (`iverilog` and `vvp`) on your PATH. Run from the repository root.

```sh
python -m pip install -r test/requirements.txt
python -m pytest -q test/test_assembler.py
python test/run_rtl.py
```

Generate any of the following example uploads. Each generator writes the loader frame to stdout and reports instruction usage on stderr.

```sh
python test/ps2_program.py 0x1C 0xF0 0x1C > ps2.nibbles
python test/jtag_program.py --idcode 0x1A2B3C4D > jtag.nibbles
python test/onewire_program.py --sensor --temperature-raw 400 > ds18b20.nibbles
python test/dht_program.py --model dht22 --humidity-tenths 658 --temperature-tenths -123 > dht22.nibbles
python test/usb_ls_buffered_control_program.py > usb_control.nibbles
python test/ethernet_program.py --receive 64 --local-mac 02:13:57:9b:df:24 > ethernet_mac.nibbles
python test/can_program.py --receive --active --bitrate 1000000 > can_active_rx.nibbles
```

In Windows PowerShell, replace `> FILE` with `| Set-Content -Encoding ascii FILE`. The PS/2 example runs at 20 MHz. The JTAG, DS18B20, DHT, CAN, USB and Ethernet examples run at 60 MHz. USB and Ethernet responders use all 256 instruction slots, with 60 and 64 data bytes respectively. [Board demo catalog](docs/bench.md#generate-an-upload-file) · [Buffered USB control responder](docs/usb.md#reusable-endpoint-zero-control-responder)

## Verification status

| Check | Status |
| --- | --- |
| V1.0 H6 RTL and tools | **141/141** RTL tests passed per memory variant on the combined four-bank build, including all 114 V0.5 cases. **9/9** assembler and host tests and **16/16** study and trace decoder tests passed. [H6 verification](test/README.md#v10-h6-verification) · [Dual-recorder area](docs/v1-area-budget.md#h6-mapped-dual-recorder-candidate) |
| V1.0 H7 layout candidates | The [75-buffer baseline](docs/v1-area-budget.md#h7-75-buffer-candidate) and [right-edge recorder placement](docs/v1-area-budget.md#h7-right-edge-layout) share the same RTL. Right-edge needs one 60 MHz diagnostic and a buffer review before full GDS. [Run both candidates](test/README.md#h7-candidate-runs) |
| V1.0 H7 73-buffer build | GDS, 10/10 prechecks and 141/141 gate-level tests passed at 60 MHz. Setup, hold and slew pass at all corners. Two capacitance violations remain per corner. [H7 results](docs/v1-area-budget.md#h7-73-buffer-signoff-run-at-60-mhz) |
| V1.0 H6 physical feasibility | Four SRAMs, 38.53% legal-row occupancy, typical setup/hold +5.105/+0.261 ns, zero routing overflow. The initial 17 SRAM slew violations cleared in the H7 73-buffer build. [H6 diagnostic](docs/v1-area-budget.md#h6-physical-feasibility-at-60-mhz) |
| V0.5 RTL freeze | Commit `9b23dc76` generated GDS and passed Tiny Tapeout precheck at 60 MHz. Setup, hold, and maximum slew passed at all three corners. [Corner results, remaining warnings and source hashes](test/README.md#framed-buffered-rtl-freeze-at-60-mhz) |
| Gate-level simulation | All 87 tests at `16634b5` passed on the frozen SRAM netlist. The 27 newer JTAG, CAN, 1-Wire and DHT tests have local RTL results. [GitHub gate-level job](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50525945731/job/155907425882) |
| Datasheet and layout viewer | GitHub Actions builds the PDF and deploys the layout viewer from a full `main` build. [Workflow details](test/README.md#layout-and-gate-level-checks) |
| Physical bench | Pending. The protocol results above come from digital simulation. |

[Frozen 60 MHz SRAM build](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50093231071) · [Datasheet source](docs/info.md) · [Verification details](test/README.md)

## Repository map

| Path | Contents |
| --- | --- |
| [`src/`](src/) | Verilog wrapper, loader, instruction engine, and buffered transfer datapath, with the CMOS5L build configuration. |
| [`test/`](test/) | Python assembler, program generators, pin-level tests, and RTL freeze manifests. |
| [`examples/`](examples/) | Demo-board loader, TMP117 fan scenario, and Arduino sketch. |
| [`docs/`](docs/) | Datasheet, instruction reference, USB, Ethernet and CAN simulation guides, and bench guide. |
| [`tools/`](tools/) | V1.0 area calculator, event timing model, CSV and VCD exporters, and study tests. |

## Project notes

Vicarius is an entry for the Jane Street and Tiny Tapeout Protocol Emulator competition. OpenAI Codex assisted with RTL and firmware implementation, test development, debugging, and documentation. [Competition brief](https://blog.janestreet.com/protocol-emulator-asic-competition/) · [Apache 2.0 license](LICENSE)
