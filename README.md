# Vicarius

**A programmable serial protocol engine for Tiny Tapeout.** Upload a program to configure what the same eight pins do. The capacity revision supports 256 instruction slots and 64 writable data bytes. The local regression runs at 20 MHz.

[Architecture and ISA](docs/isa.md) · [RTL roadmap](docs/rtl-roadmap.md) · [Demo and bench guide](docs/bench.md) · [USB simulation guide](docs/usb.md) · [Verification](test/README.md) · [Tiny Tapeout datasheet](docs/info.md)

## Demonstrated protocols

| Protocol | Mode and speed | What the demo does |
| --- | --- | --- |
| UART | 115200 baud, 8N1 | Transmits a byte or receives and echoes one. Reports a low stop bit as a framing error. |
| I²C | 100 and 400 kHz | Emulates TMP117 startup and a scripted 25 → 80 → 25 °C temperature cycle. |
| SPI | Modes 0–3, 100 kHz | Exchanges up to 10 bytes under one chip select and reports whether the full reply matched. |
| PS/2 | Keyboard-to-host | Sends up to 32 scan-code bytes with odd parity and checks for host inhibit before each frame. |
| Low-speed USB | 1.5 Mbit/s | Sends and receives packets. One upload handles SET_ADDRESS and an 18-byte device descriptor read at the assigned address. |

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
| RTL and assembler tests | 36 RTL and 3 assembler tests passed locally at 20 MHz. The recorded GitHub run passed 33 RTL and 3 assembler tests. |
| GDS and Tiny Tapeout precheck | Passed for commit `e240fa5`. |
| Gate-level simulation | All 33 tests in commit `e240fa5` passed on the generated netlist. |
| Datasheet and layout viewer | Passed for commit `e240fa5`. |
| Physical bench | Pending. The protocol results above come from digital simulation. |

GitHub results are from commit `e240fa5`. [Tests and waveforms](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48721581043) · [GDS and precheck](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48721581420) · [Datasheet PDF](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48721581186) · [Verification details](test/README.md)

## Repository map

| Path | Contents |
| --- | --- |
| [`src/`](src/) | Verilog wrapper, loader, and instruction engine, with the CMOS5L build configuration. |
| [`test/`](test/) | Python assembler, program generators, pin-level tests, and the RTL freeze manifest. |
| [`examples/`](examples/) | Demo-board loader, TMP117 fan scenario, and Arduino sketch. |
| [`docs/`](docs/) | Datasheet, instruction reference, and bench guide. |

## Project notes

Vicarius is an entry for the Jane Street and Tiny Tapeout Protocol Emulator competition. OpenAI Codex assisted with RTL and firmware implementation, test development, debugging, and documentation. [Competition brief](https://blog.janestreet.com/protocol-emulator-asic-competition/) · [Apache 2.0 license](LICENSE)
