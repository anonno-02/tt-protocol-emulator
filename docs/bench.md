# Demos and bench guide

[Project overview](../README.md) · [Instruction reference](isa.md) · [Verification](../test/README.md) · [USB simulation guide](usb.md) · [Ethernet simulation guide](ethernet.md)

The demos below have been verified in digital simulation. Physical board and Arduino bench checks are pending. The included MicroPython loader sets the project clock to 20 MHz. The 60 MHz SWD, hardware-burst SPI, buffered USB and Ethernet results use a separate simulation clock.

## Generate an upload file

Run the generators from the repository root with Python 3.11 or later. Stdout contains only the hex nibbles for the loader. The instruction count and available slots appear on stderr.

```sh
python test/uart_program.py 0x55 > uart.nibbles
python test/uart_program.py --echo > uart_echo.nibbles
python test/i2c_program.py 0x48 > i2c_ack.nibbles
python test/i2c_program.py --tmp117-id > tmp117_id.nibbles
python test/tmp117_program.py > tmp117_startup.nibbles
python test/tmp117_program.py --scenario examples/fan_cycle.toml > fan.nibbles
python test/spi_program.py 0x96 0x35 > spi.nibbles
python test/spi_program.py 0x96,0xA7 0x35,0xC2 --mode 3 > spi_packet.nibbles
python test/spi_program.py 0x96,0x00,0xA7 0x35,0xFF,0xC2 --mode 3 --core-mhz 60 --hardware-burst > spi_burst.nibbles
python test/swd_program.py > swd_idcode.nibbles
python test/ps2_program.py 0x1C 0xF0 0x1C > ps2.nibbles
python test/usb_ls_buffered_control_program.py > usb_control.nibbles
python test/ethernet_program.py --receive 64 --local-mac 02:13:57:9b:df:24 > ethernet_mac.nibbles
```

In Windows PowerShell, specify ASCII output so the MicroPython loader can read the file.

```powershell
py -3 test/tmp117_program.py --scenario examples/fan_cycle.toml | Set-Content -Encoding ascii fan.nibbles
```

| Program | Used of 128 slots | Free slots |
| --- | ---: | ---: |
| UART transmit | 12 | 116 |
| UART receive and echo | 64 | 64 |
| I²C address ACK | 16 | 112 |
| TMP117 ID read | 40 | 88 |
| TMP117 startup | 94 | 34 |
| TMP117 fan cycle | 104 | 24 |
| SPI single-byte mode 0 | 49 | 79 |
| SPI buffered modes 0 and 2 | 91 | 37 |
| SPI buffered modes 1 and 3 | 99 | 29 |
| PS/2 keyboard transmitter | 92 | 36 |
| [Buffered transmit example](isa.md#assemble-a-program) | 6 | 122 |

| Extended upload at 60 MHz | Instruction words | Buffer bytes |
| --- | ---: | ---: |
| SWD IDCODE responder | 20 | 37 |
| [USB control responder](usb.md#reusable-endpoint-zero-control-responder) | 256 | 60 |
| [Ethernet configurable MAC responder](ethernet.md#ethernet-configurable-mac-responder) | 256 | 64 |

The USB and Ethernet programs require suitable electrical interfaces and a 60 MHz core clock for physical evaluation. Their current simulation procedures and digital pin assignments are in the linked guides.

## Wire the demo

Use a USB-connected Tiny Tapeout ETR demo board with Vicarius (`tt_um_top_ggly_frvr`) on the installed shuttle and the Tiny Tapeout MicroPython firmware. Leave the input DIP switches off and the `ui` pins free so the on-board RP2 can drive the loader. Connect a common ground and use 3.3 V logic at the board headers. [Tiny Tapeout ETR guide](https://www.tinytapeout.com/guides/get-started-demoboard-etr/)

| Demo | Pin connections |
| --- | --- |
| UART | Adapter RX or logic analyzer to `uio[0]`. For echo, adapter TX to `uio[1]`. Optional framing-error monitor on `uio[2]`. |
| TMP117 | Controller SDA to `uio[0]` and SCL to `uio[1]`, with pull-ups to 3.3 V. Use a level shifter with a 5 V controller. |
| SPI | MOSI, MISO, SCK, and active-low CS on `uio[0]` through `uio[3]`, respectively. Pull CS up to 3.3 V. Optional match monitor on `uio[4]`. |
| SWD IDCODE | Host SWCLK on `uio[0]` and bidirectional SWDIO on `uio[1]`. |
| PS/2 | DATA on `uio[0]` and CLOCK on `uio[1]`. Pull both lines up and use a voltage-compatible receiver or level shifter. |

## Load and run

1. Arm the analyzer or have the receiving peripheral ready before loading. Keep an external I²C controller idle until the upload finishes.
2. Install `mpremote` and copy the loader and the selected frame to the board. The example uses the fan image.

   ```sh
   python -m pip install mpremote
   mpremote connect auto cp examples/demoboard_loader.py :demoboard_loader.py
   mpremote connect auto cp fan.nibbles :fan.nibbles
   mpremote connect auto repl
   ```

3. At the MicroPython prompt, run the loader. It validates the file, selects the project, applies reset, starts a 20 MHz clock, and waits for acknowledgment on every nibble. The last nibble starts the program.

   ```python
   from demoboard_loader import load_vicarius
   print(load_vicarius("fan.nibbles"))
   ```

   Call the function again with a different file to reset and reload.

## Expected behavior

### UART

The transmitter sends `0x55` at approximately 115200 baud, 8N1. The echo image samples incoming bytes and echoes each valid frame. A low stop bit raises the framing-error output until the next valid frame. Send one byte at a time and wait for its echo before sending another.

### I²C and TMP117

The address-only image acknowledges one read or write address transaction. The ID-only image responds to a pointer write of `0x0F` to address `0x48` and a repeated-START read, returning `0x0117`. Reset and reload either image before another demonstration transaction.

The startup and fan images keep serving requests across STOP conditions. They accept the stock driver's probe, ID read, and configuration write for soft reset. A conversion takes 125 ms by default. During conversion, configuration reads return `0x0220` and temperature reads return `0x8000`. After conversion, bit 13 indicates `Data_Ready`; reading config or temperature clears that reading's ready flag. The controller supplies SCL. Both images are tested at 100 and 400 kHz.

After loading the fan image, run or reset the [Arduino sketch](../examples/tmp117_fan/tmp117_fan.ino). It uses the Adafruit TMP117 library for startup, then requests 400 kHz from Wire for polling. The built-in LED represents the fan. The script reports 25 °C, then 80 °C at three seconds, then 25 °C at six seconds, measured from the first completed reading. At the sketch's 50 °C threshold, the LED goes off → on → off. Open the serial monitor at 115200 baud to see the readings.

### SPI

The hardware-burst example requires the revised transfer datapath and a 60 MHz core clock. It uses 23 instruction slots for three bytes and runs at 100 kHz with the command above. The pin mapping and chip-select wiring match the software exchange. The program compares the captured reply after it releases chip select.

The software SPI program sends bytes MSB-first at 100 kHz within each byte. It accepts equal-length transmit and expected-reply lists of up to ten bytes, holds chip select through the exchange, and keeps SCK at the mode's idle level during inter-byte bookkeeping. After deselect, the match output is high when every reply byte matched. Each buffer record contains the transmit byte, expected reply, and captured reply, in that order.

| Mode | Idle clock | Sampling edge |
| --- | --- | --- |
| 0 | Low | Rising |
| 1 | Low | Falling |
| 2 | High | Falling |
| 3 | High | Rising |

### SWD IDCODE

The upload replies to a DP address-zero read with ACK OK, the 32-bit IDCODE LSB first, and even data parity. The default fixture ID is `0x2BA01477`. Use `--idcode` to select a different fixture. The program checks the full request byte, including request parity. An invalid request leaves SWDIO released and halts the program.

Cocotb exercises raw SWD read transactions after upload with a 60 MHz core and a 1 MHz host clock. It checks the one-clock turnaround in each direction, consecutive reads, and response parity for IDs with both even and odd numbers of set bits. The fixture starts in SWD mode and serves only IDCODE reads. [Arm Debug Interface Architecture Specification, SWD](https://documentation-service.arm.com/static/622222b2e6f58973271ebc21#page=114)

### PS/2

The generator example sends the set-2 make and break sequence for A. The device transmits each byte LSB-first in an 11-bit frame with a low start bit, odd parity, and a high stop bit. The receiver samples DATA on each falling CLOCK edge. Clock low lasts 30 µs at 20 MHz. The program waits for both lines to be high for at least 50 µs before each frame. The example covers device-to-host bytes and host inhibit before transmission. [PS/2 framing and timing](https://digilent.com/reference/_media/pmod%3Apmod%3ApmodPS2_rm.pdf#page=2)
