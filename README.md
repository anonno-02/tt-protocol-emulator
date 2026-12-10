# Vicarius

**A programmable serial protocol engine for Tiny Tapeout.** Upload a program to configure what the same eight pins do. Vicarius runs at 20 MHz, with 128 instruction slots and a 32-byte writable data buffer.

[Architecture and ISA](docs/isa.md) · [Demo and bench guide](docs/bench.md) · [Verification](test/README.md) · [Tiny Tapeout datasheet](docs/info.md)

## Demonstrated protocols

| Protocol | Mode and speed | What the demo does |
| --- | --- | --- |
| UART | 115200 baud, 8N1 | Transmits a byte or receives and echoes one. Reports a low stop bit as a framing error. |
| I²C | 100 and 400 kHz | Emulates TMP117 startup and a scripted 25 → 80 → 25 °C temperature cycle. |
| SPI | Modes 0–3, 100 kHz | Exchanges up to 10 bytes under one chip select and reports whether the full reply matched. |
| PS/2 | Keyboard-to-host | Sends up to 32 scan-code bytes with odd parity and checks for host inhibit before each frame. |

The PS/2 transmitter was added after the Verilog source was frozen. Its cocotb test checks the [RTL source hashes](test/rtl-freeze.sha256) before uploading the program and decoding the pin waveform.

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

In Windows PowerShell, use `| Set-Content -Encoding ascii ps2.nibbles` in place of redirection. The [demo catalog](docs/bench.md#generate-an-upload-file) lists every generator and its slot count.

## Verification status

| Check | Status |
| --- | --- |
| Local RTL and assembler tests | 23 cocotb tests and 3 assembler tests passed. |
| GDS, Tiny Tapeout precheck, and gate-level simulation | Passed for the UART/TMP117 baseline at `77e1064`. The current frozen RTL awaits a matching workflow run. |
| Physical bench | Pending. The protocol results above come from digital simulation. |

[Baseline workflow and artifacts](https://github.com/anonno-02/tt-protocol-emulator/actions/runs/48376101677) · [Current project workflows](.github/workflows) · [Verification details](test/README.md)

## Repository map

| Path | Contents |
| --- | --- |
| [`src/`](src/) | Verilog wrapper, loader, and instruction engine, with the CMOS5L build configuration. |
| [`test/`](test/) | Python assembler, program generators, pin-level tests, and the RTL freeze manifest. |
| [`examples/`](examples/) | Demo-board loader, TMP117 fan scenario, and Arduino sketch. |
| [`docs/`](docs/) | Datasheet, instruction reference, and bench guide. |

## Project notes

Vicarius is an entry for the Jane Street and Tiny Tapeout Protocol Emulator competition. OpenAI Codex assisted with RTL and firmware implementation, test development, debugging, and documentation. [Competition brief](https://blog.janestreet.com/protocol-emulator-asic-competition/) · [Apache 2.0 license](LICENSE)
