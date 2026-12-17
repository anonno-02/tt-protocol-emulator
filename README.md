# Vicarius

**A programmable serial protocol engine for Tiny Tapeout.** Upload a program to configure what the same eight pins do. The engine supports 256 instruction slots and 64 writable data bytes. The generated-clock SRAM build passed Tiny Tapeout precheck at 60 MHz. The compatibility suite runs at 20 MHz, with targeted transfer tests at 60 MHz.

[Architecture and ISA](docs/isa.md) · [RTL roadmap](docs/rtl-roadmap.md) · [Demo and bench guide](docs/bench.md) · [USB simulation guide](docs/usb.md) · [Verification](test/README.md) · [Tiny Tapeout datasheet](docs/info.md)

## Demonstrated protocols

| Protocol | Mode and speed | What the demo does |
| --- | --- | --- |
| UART | 115200 baud, 8N1 | Transmits a byte or receives and echoes one. Reports a low stop bit as a framing error. |
| I²C | 100 and 400 kHz | Emulates TMP117 startup and a scripted 25 → 80 → 25 °C temperature cycle. |
| SPI | Modes 0–3 | The software controller runs at 100 kHz. The generated-clock hardware burst sustained 2.5 MHz in RTL simulation at a 60 MHz core clock. The external-clock burst also exchanges buffered bytes in all four modes in simulation. |
| PS/2 | Keyboard-to-host | Sends up to 32 scan-code bytes with odd parity and checks for host inhibit before each frame. |
| Low-speed USB | 1.5 Mbit/s | Sends and receives packets. One extended upload handles SET_ADDRESS, both full 18-byte descriptors, configuration 1 selection and readback, interface 0 selection and readback, and GET_STATUS for the device, interface 0, and endpoint 0. |

All demos have been verified in digital simulation. The capacity revision accepts the legacy uploads used for PS/2 and USB. The original [RTL source hashes](test/rtl-freeze.sha256) record the earlier frozen design.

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

In Windows PowerShell, use `| Set-Content -Encoding ascii ps2.nibbles` in place of redirection. Find the remaining generators and slot counts in the [board demo catalog](docs/bench.md#generate-an-upload-file) and the [USB demo catalog](docs/usb.md#generate-an-upload-file).

## Verification status

| Check | Status |
| --- | --- |
| RTL and assembler tests | All 49 RTL tests passed with both SRAM and flip-flop instruction memory. All 3 assembler tests passed. This includes the 20 MHz compatibility tests and targeted 60 MHz transfer tests. |
| IHP CMOS5L hardening | Commit `2d98401` passed GDS, power-grid connectivity, LVS, and Tiny Tapeout precheck at 60 MHz. Worst setup and hold slack were +2.3782 ns and +0.1355 ns. All three corners passed the post-route slew checks. |
| Gate-level simulation | The revised 60 MHz SRAM netlist passed all 36 GitHub gate-level tests at 20 MHz. The eight newer USB tests passed locally on the earlier SRAM netlist. External-clock burst verification is at RTL level. |
| Datasheet and layout viewer | The published PDF and viewer are from the earlier build at `e240fa5`. |
| Physical bench | Pending. The protocol results above come from digital simulation. |

[Revised 60 MHz SRAM build](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/49768728288) · [Datasheet PDF](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48721581186) · [Verification details](test/README.md)

## Repository map

| Path | Contents |
| --- | --- |
| [`src/`](src/) | Verilog wrapper, loader, instruction engine, and buffered transfer datapath, with the CMOS5L build configuration. |
| [`test/`](test/) | Python assembler, program generators, pin-level tests, and the RTL freeze manifest. |
| [`examples/`](examples/) | Demo-board loader, TMP117 fan scenario, and Arduino sketch. |
| [`docs/`](docs/) | Datasheet, instruction reference, and bench guide. |

## Project notes

Vicarius is an entry for the Jane Street and Tiny Tapeout Protocol Emulator competition. OpenAI Codex assisted with RTL and firmware implementation, test development, debugging, and documentation. [Competition brief](https://blog.janestreet.com/protocol-emulator-asic-competition/) · [Apache 2.0 license](LICENSE)
