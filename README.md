# Vicarius

**A programmable serial protocol engine for Tiny Tapeout.** Upload a program to control eight bidirectional pins with up to 256 instructions and 64 writable data bytes. The framed buffered RTL passed the 60 MHz SRAM build, post-route setup, hold and slew checks, and Tiny Tapeout precheck. The test suite uses 20 MHz for legacy uploads and 60 MHz for the newer transfer demos.

[Architecture and ISA](docs/isa.md) · [RTL roadmap](docs/rtl-roadmap.md) · [Demo and bench guide](docs/bench.md) · [USB simulation guide](docs/usb.md) · [Ethernet simulation guide](docs/ethernet.md) · [Verification](test/README.md) · [Tiny Tapeout datasheet](docs/info.md)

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

The demos have been verified in digital simulation. Ethernet uses a single digital Manchester pin and currently handles minimum-size frames. Physical Ethernet and USB interfaces await bench testing. The capacity revision accepts the legacy uploads used for PS/2 and USB. The framed buffered RTL is frozen at the [60 MHz SRAM checkpoint](test/README.md#framed-buffered-rtl-freeze-at-60-mhz). The [original RTL source hashes](test/rtl-freeze.sha256) record the earlier freeze.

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
python test/usb_ls_buffered_control_program.py > usb_control.nibbles
python test/ethernet_program.py --receive 64 --local-mac 02:13:57:9b:df:24 > ethernet_mac.nibbles
```

In Windows PowerShell, replace `> FILE` with `| Set-Content -Encoding ascii FILE`. The PS/2 example runs at 20 MHz. USB and Ethernet responders run at 60 MHz and use all 256 instruction slots, with 60 and 64 data bytes respectively. [Board demo catalog](docs/bench.md#generate-an-upload-file) · [Buffered USB control responder](docs/usb.md#reusable-endpoint-zero-control-responder)

## Verification status

| Check | Status |
| --- | --- |
| RTL and assembler tests | **87/87** passed with each instruction-memory variant. **3/3** assembler tests passed. Includes all 12 USB and 10 Ethernet checkpoints. |
| Framed buffered RTL freeze | Commit `9b23dc76` generated GDS and passed Tiny Tapeout precheck at 60 MHz. Setup, hold, and maximum slew passed at all three corners. [Corner results and source hashes](test/README.md#framed-buffered-rtl-freeze-at-60-mhz) |
| Gate-level simulation | All 65 tests at `67b8492` passed on the frozen SRAM netlist. The expanded 87-test suite has passed locally in RTL simulation. [GitHub gate-level job](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50103194721/job/154493006173) |
| Datasheet and layout viewer | GitHub Actions builds the PDF and deploys the layout viewer from a full `main` build. [Workflow details](test/README.md#layout-and-gate-level-checks) |
| Physical bench | Pending. The protocol results above come from digital simulation. |

[Frozen 60 MHz SRAM build](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50093231071) · [Datasheet source](docs/info.md) · [Verification details](test/README.md)

## Repository map

| Path | Contents |
| --- | --- |
| [`src/`](src/) | Verilog wrapper, loader, instruction engine, and buffered transfer datapath, with the CMOS5L build configuration. |
| [`test/`](test/) | Python assembler, program generators, pin-level tests, and RTL freeze manifests. |
| [`examples/`](examples/) | Demo-board loader, TMP117 fan scenario, and Arduino sketch. |
| [`docs/`](docs/) | Datasheet, instruction reference, USB and Ethernet simulation guides, and bench guide. |

## Project notes

Vicarius is an entry for the Jane Street and Tiny Tapeout Protocol Emulator competition. OpenAI Codex assisted with RTL and firmware implementation, test development, debugging, and documentation. [Competition brief](https://blog.janestreet.com/protocol-emulator-asic-competition/) · [Apache 2.0 license](LICENSE)
