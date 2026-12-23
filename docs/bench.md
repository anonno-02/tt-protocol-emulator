# Demos and bench guide

[Project overview](../README.md) · [Instruction reference](isa.md) · [Verification](../test/README.md) · [USB simulation guide](usb.md) · [Ethernet simulation guide](ethernet.md) · [CAN simulation guide](can.md)

These individual demos run on Vicarius V0.5 and have been verified in digital simulation. Physical board and Arduino bench checks are pending. The included MicroPython loader defaults older uploads to 20 MHz and V1.0 version 3–7 images to 60 MHz, with an explicit clock selection available. The 60 MHz JTAG, SWD, CAN, 1-Wire, DHT, hardware-burst SPI, buffered USB and Ethernet results use a separate simulation clock.

### V1.0 H2 concurrent SPI and DHT22

Generate the same dual-image fixture used in the H2 simulation:

```powershell
python test/dual_program.py | Set-Content -Encoding ascii dual.nibbles
```

The version-3 image selects the 6+2 pin mode. At 60 MHz engine A waits 51,240 clocks (854 µs), then sends `96 00 A7` at 2.5 MHz and checks for `35 FF C2`. Engine B waits for an 800 µs host start pulse and reports 65.8% RH and −12.3 °C. The simulation starts the DHT host pulse approximately 20 µs after launch, placing the SPI exchange inside the 80 µs DHT low preamble. The expected sensor frame is `02 92 80 7B 8F`.

| Physical pin | Function |
| --- | --- |
| UIO 0 | SPI MOSI |
| UIO 1 | SPI MISO |
| UIO 2 | SPI SCK |
| UIO 3 | SPI CS_N |
| UIO 4 | SPI reply match |
| UIO 6 | Open-drain DHT22 data |

Use a voltage-compatible SPI responder and DHT host with a pull-up on the sensor bus when hardware is available. The H2 fixture is simulation-verified on the V1.0 development branch. A fabricated V0.5 device accepts single-engine images only. [Dual-image format](isa.md#v10-dual-images-h2)

### V1.0 H3 timing-dependent sensor response

```powershell
python test/dual_program.py --reactive | Set-Content -Encoding ascii reactive.nibbles
```

Version 4 uses the same pins and payloads as the H2 fixture. SPI starts immediately at launch. A successful reply marks the start of rule 1. DHT qualification after the host releases its 800 µs start pulse marks the stop. A gap of 1–2 ms passes, and B sends the 40-bit response. Early, late or unmatched SPI transactions suppress the response. Rule 2 measures the 29–31 µs interval from qualification to sensor preamble, so suppressed responses produce a timeout. The fixture handles one qualified request per upload. [Rule semantics](isa.md#v10-programmable-timing-rules-h3)

### V1.0 H4 recorded timing-dependent response

Generate the version-5 signature experiment.

```powershell
python test/dual_program.py --reactive --record-events | Set-Content -Encoding ascii reactive_events.nibbles
```

The protocol wiring and timing rules match the H3 fixture. The chip records both engine tag bytes in a private 256-word bank. After the response or timeout, the host sends STOP and reads the frozen bank over the existing loader pins.

On a compatible future V1.0 demo board, copy `examples/demoboard_loader.py` and the upload onto the board. The MicroPython commands are:

```python
from demoboard_loader import load_vicarius, read_event_capture
load_vicarius("reactive_events.nibbles")
# Perform the SPI exchange and DHT host request before the next command.
count = read_event_capture("events.hex")
print(count)
```

Copy the hexadecimal capture file back to the computer, then export the event timestamps and replay both windows.

```powershell
python tools/event_capture.py events.hex --csv events.csv --rule 0x1 0x100 60000 120000 --rule 0x100 0x200 1740 1860
```

The decoder reports full, lost and timestamp-range flags. A lost record bounds replay to the retained prefix. The board routine awaits physical verification. The cocotb fixture verifies the same nibble readback, passing and early-request cases, including the suppressed preamble timeout. See the [event capture format](isa.md#v10-event-capture-h4).

### V1.0 H5 triggered waveform

Generate the waveform-only version of the reactive SPI/DHT22 demonstration.

```powershell
python test/dual_program.py --reactive --record-waveform | Set-Content -Encoding ascii reactive_waveform.nibbles
```

This version-6 upload triggers on the DHT qualification marker and selects a divider of 60 with 64 pre-trigger samples. At 60 MHz it records one digital sample per microsecond. The retained window contains up to 64 µs before the scheduled trigger sample and 191 µs after it. The SPI transaction and DHT host wiring match H3.

On a compatible future waveform-only V1.0 board, copy the upload and `examples/demoboard_loader.py` to the board. Load the program, perform the SPI exchange and host request, then read the stored waveform.

```python
from demoboard_loader import load_vicarius, read_waveform_capture
load_vicarius("reactive_waveform.nibbles")
# Perform the SPI exchange and DHT request.
read_waveform_capture("waveform.hex")
```

For a custom upload with manual trigger enabled, the board helper `trigger_waveform()` sends command F. A capture read freezes the recorder if it is still active.

Copy `waveform.hex` to the computer, then generate a VCD.

```powershell
python tools/waveform_capture.py waveform.hex --vcd waveform.vcd
```

Open the VCD in GTKWave or another VCD viewer. Inputs, output latches, enables, both rule verdicts, the actual trigger and the sampled trigger flag are separate signals. A low DHT output-enable bit indicates a released pin. The early-request capture shows a silent sensor and rule 2 timeout. The accepted capture contains the low and released portions of the sensor preamble. Both examples are simulation-verified. Board use awaits physical validation.

### V1.0 H6 correlated event and waveform capture

Generate a single version-7 upload for the two independent recorders.

```powershell
python test/dual_program.py --reactive --record-both | Set-Content -Encoding ascii reactive_dual.nibbles
```

The event log records the SPI reply match, DHT qualification and sensor preamble. The waveform triggers at DHT qualification and uses divider 60 and history 64. At 60 MHz both traces refer to the same source-cycle epoch.

On a compatible future dual-recorder demo board:

```python
from demoboard_loader import load_vicarius, read_event_capture, read_waveform_capture
load_vicarius("reactive_dual.nibbles")
# Perform the SPI exchange and DHT host request.
read_waveform_capture("waveform.hex")
read_event_capture("events.hex")
```

The board helper selects the appropriate bank automatically. Read the waveform after its trigger window ends. The event bank may continue recording during waveform readback. The event read command freezes that bank. Copy both files to the computer to export the correlated timelines.

```powershell
python tools/event_capture.py events.hex --csv events.csv --rule 0x1 0x100 60000 120000 --rule 0x100 0x200 1740 1860
python tools/waveform_capture.py waveform.hex --vcd waveform.vcd
```

Cycle numbers and rounded picosecond timestamps align across the event CSV and waveform VCD. The host routines and independent pin behavior have been verified in simulation. Physical bench validation remains pending.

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
python test/jtag_program.py --idcode 0x1A2B3C4D > jtag.nibbles
python test/can_program.py 0x123 0x55 0xAA --bitrate 500000 > can.nibbles
python test/can_program.py --receive --bitrate 500000 > can_rx.nibbles
python test/onewire_program.py --sensor --serial 0123456789ab --temperature-raw 400 > ds18b20_sensor.nibbles
python test/dht_program.py --model dht22 --humidity-tenths 658 --temperature-tenths -123 > dht22.nibbles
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
| [JTAG TAP](#jtag-tap) | 105 | 32 preloaded, 64 at runtime |
| [DS18B20 combined sensor](#ds18b20-function-commands) | 253 | 36 |
| [DS18B20 1-Wire ROM only](#1-wire-ds18b20) | 106 | 8 |
| [DHT11/DHT22](#dht11-and-dht22) | 161 | 52 |
| [Classic CAN transmitter](can.md#classic-can-transmit) | 6 | Up to 17 |
| [Classic CAN receiver](can.md#classic-can-receive) | 64 | 17 captured, zero preloaded |
| [CAN on-chip transmitter](can.md#classic-can-on-chip-framing) | 176 | 33 |
| [CAN on-chip checked receiver](can.md#classic-can-on-chip-framing) | 252 | 48 |
| [CAN active transmitter](can.md#classic-can-active-transactions) | Varies with frame | 0 |
| [CAN active receiver](can.md#classic-can-active-transactions) | 238 | 62 |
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
| JTAG TAP | Host drives TCK, TMS and TDI on `uio[0]`, `uio[1]` and `uio[2]`. Read TDO on `uio[3]`. |
| DS18B20 1-Wire | DQ on `uio[0]` with a pull-up, optional selection status on `uio[1]`. The sensor upload uses `uio[5:6]` for locally driven CRC feedback. Leave both externally undriven. |
| DHT11/DHT22 | DATA on `uio[0]` with a pull-up. The host and target both release the line for logic high. |
| Classic CAN | TXD on `uio[0]`, RXD on `uio[1]`, DONE on `uio[2]`, RX READY on `uio[3]`, readback on `uio[4]`. |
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

### 1-Wire DS18B20

The [1-Wire generator](../test/onewire_program.py) creates a DS18B20 ROM with family code `0x28`, a configurable six-byte serial number and a Dallas CRC-8. The combined sensor upload supports discovery and function commands on the same target. Use a 60 MHz core, an externally pulled-up DQ line on `uio[0]` and a common ground. DQ is open drain and the firmware releases it for logic one. The smaller ROM-only upload remains available for discovery-only tests.

```sh
python test/onewire_program.py --sensor --serial 0123456789ab > ds18b20_sensor.nibbles
python test/onewire_program.py --sensor --serial 0123456789ab --alarm > ds18b20_alarm.nibbles
python test/onewire_program.py --serial 0123456789ab > ds18b20_rom.nibbles
```

With the default serial, Read ROM returns `28 01 23 45 67 89 AB 33` in wire byte order.

| Bus operation | Nominal timing |
| --- | ---: |
| Master reset low | 480 µs minimum |
| Device reset qualification | ROM-only: 112 timer ticks (about 477.87 µs). Combined: software counter, qualified within 480 µs. |
| Presence delay after release | 30 µs |
| Presence low pulse | 120 µs |
| Master-write sampling point | 30 µs after slot start |
| Device read-zero low pulse | 45 µs |

The reset qualifiers distinguish a reset from standard data slots. The combined firmware preserves the elapsed timer for an active conversion while it checks low-pulse duration. A qualified reset during a ROM or function transaction releases the device from that transaction and starts a new presence sequence.

| ROM opcode | Behavior |
| --- | --- |
| `0x33` Read ROM | Sends the complete 64-bit ROM LSB first. |
| `0x55` Match ROM | Compares all eight bytes and selects the addressed device. |
| `0xCC` Skip ROM | Selects the device directly. |
| `0xF0` Search ROM | Sends each ROM bit and its complement, then samples the master's branch choice. A mismatch withdraws the device until reset. |
| `0xEC` Alarm Search | Same search sequence if the image was generated with `--alarm`; otherwise releases DQ until reset. |

The optional `uio[1]` SELECTED output indicates that Read ROM, Match ROM or Skip ROM has completed successfully. After a search, reset the bus and select the discovered address with Match ROM before sending a function command. [DS18B20 datasheet](https://www.analog.com/media/en/technical-documentation/data-sheets/DS18B20.pdf)

#### DS18B20 function commands

Generate the externally powered, single-device sensor image at 60 MHz. Temperature is specified as a signed integer in units of 1/16 °C (e.g. `400` is 25 °C, `-161` is −10.0625 °C).

```sh
python test/onewire_program.py --sensor --temperature-raw 400 > ds18b20_sensor.nibbles
```

This image supports all five ROM commands and all six function commands in 253 words and 36 data bytes. Paired scratch-register initialization and a shared eight-byte bit-count table reduce instruction usage. Its software reset qualifier leaves the hardware elapsed timer available for conversions. The CRC calculation samples its own constant low/high outputs on `uio[5]` and `uio[6]`. Leave these pins externally undriven. DQ remains open drain.

| Function opcode | Behavior |
| --- | --- |
| `0x44` Convert T | Start the conversion timer and return busy (0) until ready (1) on read slots. |
| `0xBE` Read Scratchpad | Return nine bytes, including the calculated Dallas CRC-8. |
| `0x4E` Write Scratchpad | Write TH, TL and configuration, preserving the prescribed reserved configuration bits. |
| `0x48` Copy Scratchpad | Save TH, TL and configuration to the writable shadow buffer. |
| `0xB8` Recall E² | Restore the three saved bytes and report ready on read slots. |
| `0xB4` Read Power Supply | Return 1, indicating externally powered operation. |

The initial scratchpad contains `50 05 4B 46 7F FF 0C 10` (85 °C power-up value) followed by the calculated CRC-8. Busy polling or reset recovery commits the configured temperature after the conversion interval expires, with unused fractional bits cleared according to the selected resolution. The default nominal conversion delays are 93.75, 187.5, 375 and 750 ms at 9, 10, 11 and 12 bits, rounded to 256-core-clock timer ticks. `--conversion-us` scales the 12-bit interval for accelerated simulation. Scratchpad CRC is recalculated during reset recovery before the next ROM command. The host should complete conversion polling or wait the full conversion interval before starting the reset for Read Scratchpad.

Copy and Recall use a volatile RAM shadow and complete immediately. Their values persist across 1-Wire bus resets. A new upload or ASIC reset restores the original image. Alarm Search eligibility is configured at upload with `--alarm`; temperature-dependent alarm evaluation is outside the demonstrated command behavior. The emulator represents a programmed sensor reading, supports external power only, and requires a fresh bus reset before the next function command. Physical parasite-power and multidrop bench testing remain pending.

### DHT11 and DHT22

The [DHT generator](../test/dht_program.py) builds a sensor responder using 161 instruction words and 52 buffer bytes on the frozen 60 MHz RTL. Use an external pull-up on `uio[0]` and a common ground. The target only pulls the data line low or releases it. The host initiates each reading by pulling the line low and then releasing it. The firmware ignores short starts and abandons a response when the host reasserts low during the turnaround interval. It rearms after completing a frame or detecting an interrupted start.

```sh
python test/dht_program.py --model dht11 --humidity-tenths 552 --temperature-tenths 247 > dht11.nibbles
python test/dht_program.py --model dht22 --humidity-tenths 658 --temperature-tenths -123 > dht22.nibbles
```

The examples represent 55.2% RH at 24.7 °C and 65.8% RH at −12.3 °C. The first four bytes define the reading. The fifth byte is calculated on-chip as their sum modulo 256, using two nibble registers and indexed lookup tables. The payload is sent most significant bit first.

| Operation | Nominal timing |
| --- | ---: |
| DHT11 host start low | 18 ms minimum |
| DHT22 host start low | 0.8 ms minimum |
| Sensor response delay | 30 µs |
| Sensor preamble low / released | 80 / 80 µs |
| Each data bit low | 50 µs |
| Zero / one data high | 26 / 70 µs |
| Trailing low | 50 µs |

The start qualifier uses the 256-clock timer granularity (about 4.27 µs at 60 MHz). The five tests passed on both instruction-memory variants, covering repeated reads with the same upload, host start widths and phase variations, interrupted turnaround, encoding boundaries and checksum overflow. The uploaded reading is fixed, so the emulator does not model physical sensor conversion or enforce a sensor sampling interval. [DHT11 product manual](https://media.digikey.com/pdf/Data%20Sheets/Adafruit%20PDFs/DHT11_ProdManual.pdf) · [AM2302/DHT22 product manual](https://www.makerhero.com/img/files/download/DHT22-AM2302-Datasheet.pdf) · [Verification and waveform results](../test/README.md#dht11-and-dht22-verification)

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

### JTAG TAP

The [uploaded TAP](../test/jtag_program.py) uses a four-bit instruction register. The default IDCODE is the synthetic value `0x1A2B3C4D`. Use `--idcode` to select a 32-bit value with bit 0 set.

For a **60 MHz core**, start with a **2.5 MHz TCK** at 50% duty (200 ns low, 200 ns high). A host with independent pulse controls can also use **3.333 MHz** (100 ns low, 200 ns high). These are digital simulation targets. The supplied board loader defaults to 20 MHz. [Clock sweep and timing margins](../test/README.md#jtag-clock-limits)

Change TMS and TDI on falling edges, hold them through the high phase and sample TDO on rising edges. The target drives TDO after the synchronized falling edge in Shift-IR and Shift-DR and releases it on the first falling edge after exit.

1. Hold TMS high for five rising edges, then low for one to enter Run-Test/Idle. Reset selects IDCODE.
2. From Idle, send TMS `100` to enter Shift-DR. Read 32 bits LSB first. Set TMS high on the last bit, then send `10` to update and return to Idle.
3. Send TMS `1100` to enter Shift-IR. Shift in `0xF` LSB first for BYPASS, using the same exit sequence. The captured instruction reads `0x1`.
4. Repeat the DR scan. The first output is zero and each subsequent output is the previous TDI bit. Select instruction `0x1` or reset the TAP to restore IDCODE. Other instruction codes also select BYPASS.

The lower 32 buffer bytes hold the IDCODE bits. The upper 32 retain incoming bits for scans longer than 32 clocks. The demo covers the two scan instructions above. [TAP state transitions](https://onlinedocs.microchip.com/oxy/GUID-74F8229E-4C43-4FA0-BE7D-1AA303C6F8A4-en-US-6/GUID-4A877CE6-1E9A-4679-BE1B-11E7C5C25C31.html) · [BYPASS behavior](https://onlinedocs.microchip.com/oxy/GUID-74F8229E-4C43-4FA0-BE7D-1AA303C6F8A4-en-US-6/GUID-897A63B1-2807-4F4E-9A78-09FDE273192F.html)

### Classic CAN

The six CAN firmware images cover timed TX/RX, on-chip CRC-15 and stuffing, live ACK, arbitration and error flags at 500 kbit/s and 1 Mbit/s. The [CAN simulation guide](can.md) has the upload commands, pin assignments, result formats and scope.

### PS/2

The generator example sends the set-2 make and break sequence for A. The device transmits each byte LSB-first in an 11-bit frame with a low start bit, odd parity, and a high stop bit. The receiver samples DATA on each falling CLOCK edge. Clock low lasts 30 µs at 20 MHz. The program waits for both lines to be high for at least 50 µs before each frame. The example covers device-to-host bytes and host inhibit before transmission. [PS/2 framing and timing](https://digilent.com/reference/_media/pmod%3Apmod%3ApmodPS2_rm.pdf#page=2)
