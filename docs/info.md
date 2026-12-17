## How it works

Vicarius is a programmable digital I/O engine for Tiny Tapeout. It executes up to **256 uploaded 24-bit instructions** and stores up to **64 bytes of packet data**. Programs can sample or update the eight bidirectional pins, wait for edges, or run buffered transfers. The frozen buffered RTL passed the 60 MHz SRAM build, post-route setup, hold and slew checks, and Tiny Tapeout precheck.

| Interface | Pins | Purpose |
| --- | --- | --- |
| Loader data | `ui_in[3:0]` | One nibble per request |
| Loader handshake | `ui_in[4]`, `uo_out[0]` | Request and acknowledgment |
| Protocol pins | `uio[7:0]` | Programmable inputs, outputs, and open-drain signals |

Hold request low during reset. Set the nibble, toggle request, and hold the data until acknowledgment matches request. Upload the instruction count and words, then the optional packet data. The final run nibble starts execution. Reset releases the pins and prepares the loader for the next program.

[Architecture, upload format, and instruction encodings](https://github.com/anonno-02/tt-protocol-emulator/blob/main/docs/isa.md)

## How to test

Run the repository's cocotb suite with Icarus Verilog. The testbench uploads programs using the documented handshake and checks the pin-level transfers.

| Demo | Expected result |
| --- | --- |
| UART | 115200 baud, 8N1 transmit and echo. A low stop bit raises the framing-error output. |
| TMP117 | ID `0x0117`, soft reset, and `Data_Ready` at 100 and 400 kHz. The fan scenario steps through 25, 80, and 25 °C. |
| SPI | Up to ten bytes under one chip select in modes 0–3. The match output reports whether the entire reply matched. |
| SWD | At a 60 MHz core clock and 1 MHz SWCLK, checks request parity and returns the 32-bit IDCODE with even parity. |
| PS/2 | Keyboard-to-host scan-code frames with odd parity and checked setup and hold timing. |
| Low-speed USB | At 60 MHz, the buffered upload performs SET_ADDRESS and reads both 18-byte descriptors at the assigned address. The 20 MHz scripted demo also covers configuration, interface, and GET_STATUS requests. |

For a board demonstration, generate a program, connect the analyzer or controller, and upload the frame with the MicroPython loader. The board procedure awaits physical bench verification.

[Verification and reproduction commands](https://github.com/anonno-02/tt-protocol-emulator/tree/main/test) · [Demo-board wiring and upload steps](https://github.com/anonno-02/tt-protocol-emulator/blob/main/docs/bench.md) · [USB simulation guide](https://github.com/anonno-02/tt-protocol-emulator/blob/main/docs/usb.md)
