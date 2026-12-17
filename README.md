# Vicarius

**A programmable serial protocol engine for Tiny Tapeout.** Upload a program to control eight bidirectional pins with up to 256 instructions and 64 writable data bytes. The framed buffered RTL passed the 60 MHz SRAM build, post-route setup, hold and slew checks, and Tiny Tapeout precheck. The test suite uses 20 MHz for legacy uploads and 60 MHz for the newer transfer demos.

[Architecture and ISA](docs/isa.md) · [RTL roadmap](docs/rtl-roadmap.md) · [Demo and bench guide](docs/bench.md) · [USB simulation guide](docs/usb.md) · [Verification](test/README.md) · [Tiny Tapeout datasheet](docs/info.md)

## Demonstrated protocols

| Protocol | Mode and speed | What the demo does |
| --- | --- | --- |
| UART | 115200 baud, 8N1 | Transmits a byte or receives and echoes one. Reports a low stop bit as a framing error. |
| I²C | 100 and 400 kHz | Emulates TMP117 startup and a scripted 25 → 80 → 25 °C temperature cycle. |
| SPI | Modes 0–3 | The software controller runs at 100 kHz. The generated-clock hardware burst sustained 2.5 MHz in RTL simulation at a 60 MHz core clock. The external-clock burst also exchanges buffered bytes in all four modes in simulation. |
| SWD | IDCODE read, 1 MHz SWCLK | A 20-word upload checks request parity and returns ACK OK, the IDCODE, and even data parity with turnaround in both directions. |
| PS/2 | Keyboard-to-host | Sends up to 32 scan-code bytes with odd parity and checks for host inhibit before each frame. |
| Low-speed USB | 1.5 Mbit/s | The 60 MHz buffered demo handles SET_ADDRESS and both full 18-byte descriptors in one upload. The 20 MHz software-driven demo extends the sequence through configuration 1 selection and readback, interface 0 selection and readback, and GET_STATUS for the device, interface 0, and endpoint 0. |

All demos have been verified in digital simulation. The capacity revision accepts the legacy uploads used for PS/2 and USB. The framed buffered RTL is frozen at the [60 MHz SRAM checkpoint](test/README.md#framed-buffered-rtl-freeze-at-60-mhz). The [original RTL source hashes](test/rtl-freeze.sha256) record the earlier freeze.

## Quick start

Use Python 3.11 or later and put Icarus Verilog (`iverilog` and `vvp`) on your PATH. Run from the repository root.

```sh
python -m pip install -r test/requirements.txt
python -m pytest -q test/test_assembler.py
python test/run_rtl.py
```

Generate a PS/2 A-key press and release program. The generator reports **92 of 128 instruction slots** on stderr and writes the upload frame on stdout.

```sh
python test/ps2_program.py 0x1C 0xF0 0x1C > ps2.nibbles
```

In Windows PowerShell, use `| Set-Content -Encoding ascii ps2.nibbles` in place of redirection. The 60 MHz SET_ADDRESS and both-descriptor upload uses **254 of 256 instruction slots** and **62 of 64 buffer bytes**. [Board demo catalog](docs/bench.md#generate-an-upload-file) · [Buffered USB demo](docs/usb.md#framed-set_address-and-both-descriptors)

## Verification status

| Check | Status |
| --- | --- |
| RTL and assembler tests | All 65 RTL tests passed with both SRAM and flip-flop instruction memory. All 3 assembler tests passed. This includes the 20 MHz compatibility tests and targeted 60 MHz transfer tests. |
| Framed buffered RTL freeze | Commit `9b23dc76` generated GDS and passed Tiny Tapeout precheck at 60 MHz. Setup, hold, and maximum slew passed at all three corners. [Corner results and source hashes](test/README.md#framed-buffered-rtl-freeze-at-60-mhz) |
| Gate-level simulation | The earlier generated-clock SRAM netlist at `2d98401` passed 36 GitHub gate-level tests. The 65-test result above is for RTL simulation. [Gate-level history](test/README.md#recorded-results) |
| Datasheet and layout viewer | GitHub Actions builds the PDF and deploys the layout viewer from a full `main` build. [Workflow details](test/README.md#layout-and-gate-level-checks) |
| Physical bench | Pending. The protocol results above come from digital simulation. |

[Frozen 60 MHz SRAM build](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/50093231071) · [Datasheet source](docs/info.md) · [Verification details](test/README.md)

## Repository map

| Path | Contents |
| --- | --- |
| [`src/`](src/) | Verilog wrapper, loader, instruction engine, and buffered transfer datapath, with the CMOS5L build configuration. |
| [`test/`](test/) | Python assembler, program generators, pin-level tests, and RTL freeze manifests. |
| [`examples/`](examples/) | Demo-board loader, TMP117 fan scenario, and Arduino sketch. |
| [`docs/`](docs/) | Datasheet, instruction reference, and bench guide. |

## Project notes

Vicarius is an entry for the Jane Street and Tiny Tapeout Protocol Emulator competition. OpenAI Codex assisted with RTL and firmware implementation, test development, debugging, and documentation. [Competition brief](https://blog.janestreet.com/protocol-emulator-asic-competition/) · [Apache 2.0 license](LICENSE)
