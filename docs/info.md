## How it works

Vicarius is a programmable digital I/O engine for Tiny Tapeout. The V1.0 development branch has two independent engines, each with 256 uploaded 24-bit instructions, eight event bits per word and 64 writable packet bytes. A shared nibble loader supports legacy images and two-image launch. Two programmable timing windows measure marked operations across the engines and deliver registered feedback. The event-only H4 build records merged markers in a 256-word SRAM with cycle timestamps and full/lost/range flags. The independent waveform-only H5 build uses a third SRAM for triggered digital samples, programmable decimation and pre/post history. The H6 dual-trace build combines both recorders on one timeline with four SRAMs. The host stops and reads either capture using the shared loader handshake and exports correlated CSV and VCD. Programs can sample or update allocated pins, wait for edges, and run buffered transfers. V1.0 physical qualification is pending. The frozen V0.5 RTL passed the 60 MHz SRAM build and precheck.

| Interface | Pins | Purpose |
| --- | --- | --- |
| Loader data | `ui_in[3:0]` | One nibble per request |
| Loader handshake | `ui_in[4]`, `uo_out[0]` | Request and acknowledgment |
| Event observation and readback | `ui_in[6:5]`, `uo_out[4:1]` | Live marker selection or returned event-capture nibble in read mode |
| Rule observation | `ui_in[6]`, `uo_out[7:5]` | Select rule, read overlap and two-bit verdict |
| Protocol pins | `uio[7:0]` | Programmable inputs, outputs, and open-drain signals |

Legacy images own all eight protocol pins. Dual images select 6+2 or 4+4 ownership at upload, with both engines starting on the final RUN delimiter. The H2 simulation demonstrates a 2.5 MHz SPI exchange on pins 0–4 while a DHT22 responder drives pin 6.

Hold request low during reset. Set the nibble, toggle request, and hold the data until acknowledgment matches request. Upload the instruction count and words, then the optional packet data. The final run nibble starts execution. Reset releases the pins and prepares the loader for the next program.

[Architecture, upload format, and instruction encodings](https://github.com/anonno-02/tt-protocol-emulator/blob/main/docs/isa.md)

## How to test

Run the repository's cocotb suite with Icarus Verilog. The testbench uploads programs using the documented handshake and checks the pin-level transfers.

| Demo | Expected result |
| --- | --- |
| UART | 115200 baud, 8N1 transmit and echo. A low stop bit raises the framing-error output. |
| TMP117 | ID `0x0117`, soft reset, and `Data_Ready` at 100 and 400 kHz. The fan scenario steps through 25, 80, and 25 °C. |
| DS18B20 1-Wire | At 60 MHz, a 253-word upload handles five ROM commands, six sensor function commands, timed conversions, writable scratchpad and CRC-8 readback. Alarm eligibility is upload-configured. |
| DHT11/DHT22 | At 60 MHz, a 161-word upload responds to model-specific host starts with a configurable 40-bit measurement and calculated checksum. Repeated reads and recovery from interrupted turnaround are verified. |
| SPI | Up to ten bytes under one chip select in modes 0–3. The match output reports whether the entire reply matched. |
| SWD | At a 60 MHz core clock and 1 MHz SWCLK, checks request parity and returns the 32-bit IDCODE with even parity. |
| JTAG | With a 60 MHz core and 2.5 MHz TCK, five TMS-high clocks select IDCODE. A data scan returns the uploaded identifier LSB first. Instruction `0xF` selects one-bit BYPASS. |
| Classic CAN TX/RX | At 60 MHz, generates standard frames, validates CRC and stuffing live, acknowledges valid data frames, and monitors arbitration and transmit errors at 500 kbit/s or 1 Mbit/s. |
| PS/2 | Keyboard-to-host scan-code frames with odd parity and checked setup and hold timing. |
| Low-speed USB | At 60 MHz, one buffered upload supports SET_ADDRESS, both 18-byte descriptors, configuration and interface requests, GET_STATUS, tested retransmissions and idle bus reset. |
| Ethernet Manchester TX/RX | At 60 MHz, a reusable 256-word responder on `uio[0]` handles complete 64-byte frames at 10 Mbit/s, filters an uploaded local MAC, accepts arbitrary source MACs, validates the received FCS, exchanges addresses and generates a fresh reply FCS. |

For a board demonstration, generate a program, connect the analyzer or controller, and upload the frame with the MicroPython loader. The board procedure awaits physical bench verification.

[Verification and reproduction commands](https://github.com/anonno-02/tt-protocol-emulator/tree/main/test) · [Demo-board wiring and upload steps](https://github.com/anonno-02/tt-protocol-emulator/blob/main/docs/bench.md) · [USB simulation guide](https://github.com/anonno-02/tt-protocol-emulator/blob/main/docs/usb.md) · [Ethernet simulation guide](https://github.com/anonno-02/tt-protocol-emulator/blob/main/docs/ethernet.md) · [CAN simulation guide](https://github.com/anonno-02/tt-protocol-emulator/blob/main/docs/can.md)
